"""Foreground desktop host. Start only on a computer you own or may operate."""
import argparse
import getpass
import asyncio
import json
import math
import platform
import queue
import re
import sys
import threading
import time
from urllib.parse import urlsplit
from fractions import Fraction
from concurrent.futures import ThreadPoolExecutor
from collections import deque

import aiohttp
import av
import mss
import numpy as np
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from aiortc.mediastreams import MediaStreamError
from pynput import keyboard, mouse
from signaling import receive_messages
from browser_video import BrowserVideo
from raw_video import RawVideoSession, validate_frame
from system_audio import SystemAudioTrack, supported as audio_supported

STUN = 'stun:stun.l.google.com:19302'
PROFILES = {'smooth': (1280, 720, 30), 'fluid': (1280, 720, 60),
            'balanced': (1920, 1080, 30), 'highfluid': (1920, 1080, 60),
            'detail': (1920, 1080, 20), 'native': (3840, 2160, 30)}
KEYS = {'Enter': 'enter', 'Backspace': 'backspace', 'Tab': 'tab', 'Escape': 'esc',
        'ArrowUp': 'up', 'ArrowDown': 'down', 'ArrowLeft': 'left', 'ArrowRight': 'right',
        'Delete': 'delete', 'Home': 'home', 'End': 'end', 'PageUp': 'page_up', 'PageDown': 'page_down', ' ': 'space'}
MODIFIERS = {'Ctrl': 'ctrl', 'Alt': 'alt', 'Shift': 'shift', 'Meta': 'cmd'}
EXTRA_KEYS = {'Insert':'insert','PrintScreen':'print_screen','Pause':'pause','CapsLock':'caps_lock',
              'NumLock':'num_lock','ScrollLock':'scroll_lock','ContextMenu':'menu'}

def url_for(raw):
    p = urlsplit(raw.strip())
    if p.username or p.password or p.query or p.fragment or p.path not in ('', '/') or not p.hostname:
        raise ValueError('サイトのトップURLを入力してください。')
    if p.scheme == 'https':
        return 'wss://' + p.netloc + '/ws'
    if p.scheme == 'http' and p.hostname in ('localhost', '127.0.0.1', '::1'):
        return 'ws://' + p.netloc + '/ws'
    raise ValueError('HTTPSのサイトURLが必要です。HTTPはローカル検証のみ。')

def committed_text(controller, text):
    """Insert confirmed text, not roman-letter keystrokes into a second IME."""
    if platform.system() != 'Windows':
        controller.type(text)
        return
    # Use the same Win32 INPUT structures used by pynput, but explicitly ask
    # Windows for Unicode insertion even for ASCII. No clipboard mutation.
    import ctypes
    from pynput._util.win32 import INPUT, INPUT_union, KEYBDINPUT, SendInput
    events = []
    for char in text:
        if char in '\n\t':
            vk = 0x0D if char == '\n' else 0x09
            events.extend((KEYBDINPUT(wVk=vk), KEYBDINPUT(wVk=vk,dwFlags=KEYBDINPUT.KEYUP)))
        else:
            data = char.encode('utf-16-le')
            for i in range(0, len(data), 2):
                unit = int.from_bytes(data[i:i+2], 'little')
                events.extend((KEYBDINPUT(wScan=unit,dwFlags=KEYBDINPUT.UNICODE),
                               KEYBDINPUT(wScan=unit,dwFlags=KEYBDINPUT.UNICODE|KEYBDINPUT.KEYUP)))
    inputs = (INPUT * len(events))(*(INPUT(type=INPUT.KEYBOARD,value=INPUT_union(ki=e)) for e in events))
    # Partial injection is not retried because some text may already be inserted.
    if SendInput(len(inputs), inputs, ctypes.sizeof(INPUT)) != len(inputs):
        raise OSError('confirmed text injection failed')

def enable_windows_ime():
    """Send the dedicated Japanese IME-on key to the focused Windows app."""
    import ctypes
    from pynput._util.win32 import INPUT, INPUT_union, KEYBDINPUT, SendInput
    key = 0x16  # VK_IME_ON: enter Hiragana mode, unlike a toggle shortcut.
    events = (KEYBDINPUT(wVk=key), KEYBDINPUT(wVk=key, dwFlags=KEYBDINPUT.KEYUP))
    inputs = (INPUT * 2)(*(INPUT(type=INPUT.KEYBOARD, value=INPUT_union(ki=e)) for e in events))
    if SendInput(2, inputs, ctypes.sizeof(INPUT)) != 2:
        raise OSError('IME-on key injection failed')

def configure_video_encoder():
    from video_encoder import configure
    configure()

def normalized(v):
    if type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1:
        raise ValueError('invalid coordinate')
    return v

def frame_size(width, height, max_width, max_height):
    ratio = min(1, max_width / width, max_height / height)
    return max(2, int(width * ratio) // 2 * 2), max(2, int(height * ratio) // 2 * 2)

def profile_frame_size(width, height, profile):
    max_width, max_height, _ = PROFILES[profile]
    if profile == 'native' and height > width:
        max_width, max_height = max_height, max_width
    return frame_size(width, height, max_width, max_height)


def capture_fps(profile, override=None):
    # Preserve the selected frame-rate target for every compressed video profile.
    return min(60, override or PROFILES[profile][2])


class DesktopTrack(VideoStreamTrack):
    """Bounded one-frame lookahead overlaps desktop capture and RTP encoding."""
    def __init__(self, on_error=None):
        super().__init__()
        self.capture = None
        self.reformatter = None
        self.monitor = None
        self.single_monitor = False
        self.capture_gate = asyncio.Event()
        self.capture_gate.set()
        self.on_error = on_error
        self.capture_closed = False
        self.profile = 'balanced'
        self.fps_limit = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pc-link-capture')
        self.started = time.monotonic()
        self.next_frame = self.started
        self.last_pts = -1
        self.capture_revision = 0
        self.capture_failed_revision = None
        self.prefetch = None
        self.capture_ms = None

    def _open(self):
        self.capture = mss.mss()
        if len(self.capture.monitors) < 2:
            raise RuntimeError('操作できるディスプレイがありません [DISPLAY]')
        self.single_monitor = len(self.capture.monitors) == 2
        return dict(self.capture.monitors[1])

    async def prepare(self):
        if self.capture_closed:
            raise MediaStreamError
        self.monitor = await asyncio.get_running_loop().run_in_executor(self.executor, self._open)

    def set_profile(self, profile):
        if profile not in PROFILES:
            return False
        if profile != self.profile:
            self.profile = profile
            self.capture_revision += 1
            self.next_frame = time.monotonic()
        return True

    def set_fps(self, value):
        if value == 'auto':
            limit = None
        elif type(value) is int and 10 <= value <= 60 and value % 5 == 0:
            limit = value
        else:
            return False
        if self.fps_limit != limit:
            self.fps_limit = limit
            self.capture_revision += 1
            self.next_frame = time.monotonic()
        return True

    def set_paused(self, paused):
        # Keep the existing RTP sender and track alive. Stop pulling screen frames
        # while browser capture is active; resume without SDP renegotiation.
        if self.capture_gate.is_set() == (not paused):
            return
        self.capture_revision += 1
        if paused:
            self.capture_gate.clear()
        else:
            self.next_frame = time.monotonic()
            self.capture_gate.set()

    def _capture_raw_frame(self):
        shot = self.capture.grab(self.monitor)
        return shot.width, shot.height, validate_frame(shot.width, shot.height, shot.rgb)

    async def capture_raw(self):
        if self.capture_closed or self.monitor is None:
            raise MediaStreamError
        return await asyncio.get_running_loop().run_in_executor(self.executor, self._capture_raw_frame)

    def _capture_frame(self, profile):
        # mss must be opened, used and closed on the same worker thread.
        shot = self.capture.grab(self.monitor)
        frame = av.VideoFrame.from_ndarray(np.asarray(shot), format='bgra')
        w, h = profile_frame_size(frame.width, frame.height, profile)
        # Reuse the scaler on the capture thread rather than creating a context for every frame.
        if self.reformatter is None:
            self.reformatter = av.video.reformatter.VideoReformatter()
        return self.reformatter.reformat(frame, width=w, height=h, format='yuv420p')

    def _queue_capture(self):
        # At most one capture task, even if the encoder is slow.
        if self.prefetch is None:
            revision = self.capture_revision
            self.prefetch = asyncio.create_task(self._prefetch_frame(revision))

    async def _prefetch_frame(self, revision):
        await asyncio.sleep(max(0, self.next_frame - time.monotonic()))
        if (self.readyState != 'live' or not self.capture_gate.is_set() or
                revision != self.capture_revision):
            return None
        started = time.monotonic()
        self.next_frame = started + 1 / capture_fps(self.profile, self.fps_limit)
        try:
            frame = await asyncio.get_running_loop().run_in_executor(
                self.executor, self._capture_frame, self.profile)
            self.capture_ms = round((time.monotonic() - started) * 1000, 1)
            return revision, started, time.monotonic(), frame
        except asyncio.CancelledError:
            raise
        except Exception:
            # Do not leave an unobserved background task exception.
            self.capture_failed_revision = revision
            if self.readyState == 'live' and revision == self.capture_revision and self.on_error:
                self.on_error()
            return None

    async def recv(self):
        if self.monitor is None:
            raise MediaStreamError
        while self.readyState == 'live':
            await self.capture_gate.wait()
            if self.readyState != 'live':
                break
            self._queue_capture()
            task = self.prefetch
            result = await asyncio.shield(task)
            if self.prefetch is task:
                self.prefetch = None
            if self.readyState != 'live':
                break
            if result is None:
                if self.capture_gate.is_set():
                    # A changed revision discards an old job; an actual capture
                    # failure is signalled to the session via on_error.
                    if task.cancelled():
                        break
                    if self.capture_failed_revision == self.capture_revision:
                        self.stop()
                        break
                continue
            revision, started, completed, frame = result
            if revision != self.capture_revision or not self.capture_gate.is_set():
                continue
            # If encoding/network delivery stalled, do not send a stale cached frame.
            if time.monotonic() - completed > max(.10, 2 / capture_fps(self.profile, self.fps_limit)):
                continue
            pts = max(self.last_pts + 1, round((started - self.started) * 90000))
            self.last_pts = pts
            frame.pts, frame.time_base = pts, Fraction(1, 90000)
            # The next capture runs while aiortc encodes this frame.
            self._queue_capture()
            return frame
        raise MediaStreamError

    def _close_capture(self):
        if self.capture is not None:
            try:
                self.capture.close()
            finally:
                self.capture = None

    def stop(self):
        super().stop()
        self.capture_gate.set()
        task, self.prefetch = self.prefetch, None
        if task is not None and not task.done():
            task.cancel()
        if not self.capture_closed:
            self.capture_closed = True
            self.executor.submit(self._close_capture)
            self.executor.shutdown(wait=False)


class Control:
    def __init__(self, bounds):
        self.bounds = bounds
        self.mouse = mouse.Controller()
        self.keyboard = keyboard.Controller()
        self.held = False
        self.held_button = mouse.Button.left
        self.last_drag = 0.0
        self.times = deque()
        self.motion_times = deque()
        self.last_pointer_seq = -1
        self.closed = False
    def release(self):
        if self.held:
            try:
                self.mouse.release(self.held_button)
            except Exception:
                # Keep the held flag so the watchdog or a fresh gesture can retry.
                return False
            self.held = False
        return True
    def stop(self):
        self.closed = True
        self.release()
    def check_drag(self):
        if self.held and time.monotonic() - self.last_drag > 8:
            self.release()
    def cursor_snapshot(self):
        """Report cursor position on the shared display, if available."""
        try:
            x, y = self.mouse.position
            b = self.bounds
            return {'x': max(0.0, min(1.0, (x-b['left']) / max(1,b['width']-1))),
                    'y': max(0.0, min(1.0, (y-b['top']) / max(1,b['height']-1)))}
        except Exception:
            return None

    def position(self, data):
        b = self.bounds
        x, y = normalized(data.get('x')), normalized(data.get('y'))
        self.mouse.position = (b['left'] + round(x*(b['width']-1)), b['top'] + round(y*(b['height']-1)))
    def handle(self, message, *, motion=False):
        """Report dispatch results, not a claim that the target OS accepted the input."""
        if self.closed:
            return 'closed'
        if not isinstance(message, str) or len(message) > 8192:
            return 'invalid'
        try:
            d = json.loads(message)
            if not isinstance(d, dict):
                return 'invalid'
            kind = d.get('type')
            seq = d.get('seq')
            if motion and (kind != 'move' or self.held or type(seq) is not int or not 0 <= seq < 2**53):
                return 'ignored'
            # A delayed reliable move can also arrive after a newer lossy move
            # or click. Never let an old coordinate rewind the pointer.
            if kind == 'move' and type(seq) is int and 0 <= seq < 2**53 and seq <= self.last_pointer_seq:
                return 'ignored'
            if kind == 'release':
                return 'ok' if self.release() else 'os-error'
            now = time.monotonic()
            if kind == 'hold':
                if not self.held:
                    return 'ignored'
                self.last_drag = now
                return 'ok'
            budget = self.motion_times if kind == 'move' else self.times
            while budget and now - budget[0] >= 1:
                budget.popleft()
            if kind != 'up':
                if len(budget) >= (120 if kind == 'move' else 100):
                    return 'busy'
                budget.append(now)
            if kind in ('move', 'click', 'down', 'up'):
                # Never move to an invalid coordinate or dispatch a malformed click.
                if kind == 'click' and (d.get('button') not in ('left', 'right') or type(d.get('count',1)) is not int or d.get('count',1) not in (1,2)):
                    return 'invalid'
                if kind == 'down' and d.get('button','left') not in ('left','right'):
                    return 'invalid'
                if type(seq) is int and 0 <= seq < 2**53:
                    self.last_pointer_seq = max(self.last_pointer_seq, seq)
                if kind == 'up':
                    try:
                        self.position(d)
                    finally:
                        released = self.release()
                    return 'ok' if released else 'os-error'
                if kind in ('click','down') and self.held:
                    return 'held'
                self.position(d)
                if kind == 'click':
                    self.mouse.click(mouse.Button.right if d['button'] == 'right' else mouse.Button.left, d.get('count',1))
                elif kind == 'down':
                    # If a platform press raises after partially succeeding, cleanup still runs.
                    self.held = True
                    self.held_button = mouse.Button.right if d.get('button') == 'right' else mouse.Button.left
                    self.last_drag = now
                    self.mouse.press(self.held_button)
                elif kind == 'move' and self.held:
                    self.last_drag = now
                return 'ok'
            if kind == 'scroll':
                n, horizontal = d.get('dy'), d.get('dx',0)
                if type(n) is not int or type(horizontal) is not int or not -5 <= n <= 5 or not -5 <= horizontal <= 5:
                    return 'invalid'
                self.mouse.scroll(horizontal, n)
                return 'ok'
            if kind == 'text':
                value = d.get('text')
                if not isinstance(value, str) or not 0 < len(value) <= 500 or not all(c.isprintable() or c in '\n\t' for c in value):
                    return 'invalid'
                committed=d.get('committed',False)
                if type(committed) is not bool:
                    return 'invalid'
                if committed:
                    committed_text(self.keyboard,value)
                else:
                    self.keyboard.type(value)
                return 'ok'
            if kind == 'ime':
                if d.get('mode') != 'kana' or platform.system() != 'Windows':
                    return 'invalid'
                enable_windows_ime()
                return 'ok'
            if kind == 'key':
                k, mods = d.get('key'), d.get('mods',[])
                if not isinstance(k,str) or not isinstance(mods,list) or len(mods)>4 or any(not isinstance(m,str) or m not in MODIFIERS for m in mods):
                    return 'invalid'
                if k in KEYS:
                    key = getattr(keyboard.Key, KEYS[k])
                elif k in EXTRA_KEYS:
                    key = getattr(keyboard.Key, EXTRA_KEYS[k], None)
                elif k in MODIFIERS and not mods:
                    key = getattr(keyboard.Key, MODIFIERS[k], None)
                elif re.fullmatch(r'F(?:[1-9]|1[0-9]|2[0-4])', k):
                    key = getattr(keyboard.Key,k.lower(),None)
                elif re.fullmatch(r'[\x21-\x7e]',k):
                    key = k.lower() if k.isalpha() else k
                else:
                    return 'invalid'
                if key is None:
                    return 'invalid'
                pressed=[]
                cleanup_ok=True
                try:
                    for m in dict.fromkeys(mods):
                        mk=getattr(keyboard.Key,MODIFIERS[m])
                        pressed.append(mk)
                        self.keyboard.press(mk)
                    pressed.append(key)
                    self.keyboard.press(key)
                finally:
                    for mk in reversed(pressed):
                        try:
                            self.keyboard.release(mk)
                        except Exception:
                            cleanup_ok=False
                return 'ok' if cleanup_ok else 'os-error'
            return 'invalid'
        except (ValueError, TypeError, AttributeError):
            self.release()
            return 'invalid'
        except Exception:
            self.release()
            return 'os-error'


class InputDispatcher:
    """One bounded, serial OS-input worker; WebRTC never waits inside an input callback."""
    LIMIT = 32

    def __init__(self, control):
        self.control = control
        self.loop = asyncio.get_running_loop()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pc-link-input')
        self.pending = deque()
        self.wake = asyncio.Event()
        self.closed = False
        self.task = self.loop.create_task(self._run())

    @staticmethod
    def _notify(callback, result):
        if callback is not None:
            try:
                callback(result)
            except Exception:
                pass

    def _discard(self, result):
        while self.pending:
            kind, value, motion, seq, callback = self.pending.popleft()
            if kind == 'input':
                self._notify(callback, result)
            elif kind == 'cursor':
                self._notify(callback, None)

    def handle(self, value, *, motion=False, done=None):
        if self.closed:
            self._notify(done, 'closed')
            return
        try:
            data = json.loads(value) if isinstance(value, str) and len(value) <= 8192 else None
        except (ValueError, TypeError):
            data = None
        if not isinstance(data, dict):
            self._notify(done, 'invalid')
            return
        kind = data.get('type')
        seq = data.get('seq')
        if motion:
            if kind != 'move' or type(seq) is not int or not 0 <= seq < 2**53:
                self._notify(done, 'ignored')
                return
            # Coalesce only consecutive lossy moves, never over a click/drag/key.
            if self.pending and self.pending[-1][0] == 'input' and self.pending[-1][2]:
                if seq <= self.pending[-1][3]:
                    self._notify(done, 'ignored')
                    return
                old = self.pending.pop()
                self._notify(old[4], 'ignored')
        if len(self.pending) >= self.LIMIT:
            if not motion and kind in ('up', 'release'):
                # Emergency release outranks queued work; rejected commands are
                # acknowledged as busy, never replayed after a delayed release.
                self._discard('busy')
            else:
                self._notify(done, 'busy')
                return
        self.pending.append(('input', value, motion, seq, done))
        self.wake.set()

    def cursor_snapshot(self, done):
        if self.closed or len(self.pending) >= self.LIMIT:
            self._notify(done, None)
            return
        self.pending.append(('cursor', None, False, None, done))
        self.wake.set()

    def check_drag(self):
        if not self.closed and not self.pending:
            self.pending.append(('check', None, False, None, None))
            self.wake.set()

    def stop(self):
        if not self.closed:
            self.closed = True
            self._discard('closed')
            self.wake.set()

    async def close(self):
        self.stop()
        await asyncio.shield(self.task)

    async def _run(self):
        try:
            while not self.closed:
                if not self.pending:
                    self.wake.clear()
                    await self.wake.wait()
                    continue
                kind, value, motion, seq, callback = self.pending.popleft()
                try:
                    if kind == 'input':
                        result = await self.loop.run_in_executor(
                            self.executor, lambda: self.control.handle(value, motion=True) if motion else self.control.handle(value))
                    elif kind == 'cursor':
                        result = await self.loop.run_in_executor(self.executor, self.control.cursor_snapshot)
                    else:
                        result = await self.loop.run_in_executor(self.executor, self.control.check_drag)
                except Exception:
                    result = None if kind != 'input' else 'os-error'
                self._notify(callback, result)
        finally:
            # Finish the currently running operation, then release any held button
            # on the same worker before another authenticated session starts.
            try:
                await self.loop.run_in_executor(self.executor, self.control.stop)
            finally:
                self.executor.shutdown(wait=False)


class HostAuthError(RuntimeError):
    def __init__(self, message, code='AUTH_REQUIRED'):
        super().__init__(message)
        self.code = code

def console_event(kind, value):
    print(value, flush=True)

async def run(url, password, *, notify=console_event):
    configure_video_encoder()
    pc = None
    track = None
    audio_track = None
    browser_video = None
    browser_video_task = None
    raw_video = None
    control = None
    approved = False
    stop = asyncio.Event()
    terminal_reason = None
    def capture_failed():
        nonlocal terminal_reason
        terminal_reason = '画面の取得に失敗しました。PCの画面収録権限とディスプレイを確認してください [CAPTURE]'
        if control:
            control.stop()
        stop.set()
    try:
        target = url_for(url)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=30)) as session:
            notify('status', 'HTTPS接続を確認中…（初回はサーバーの起動を待ちます）')
            try:
                async with session.get(url.strip().rstrip('/') + '/health', allow_redirects=False, timeout=aiohttp.ClientTimeout(total=95, connect=30)) as response:
                    if response.status != 200:
                        raise RuntimeError(f'HTTPS接続に失敗しました [HTTP {response.status}]')
                    if (await response.json()).get('ok') is not True:
                        raise RuntimeError('接続サーバーの応答を確認できません [HTTP-PROTOCOL]')
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                raise RuntimeError(f'HTTPS接続に失敗しました [HTTP] {type(exc).__name__}: {exc}') from exc
            notify('status', 'HTTPS成功 · WebSocketに接続しています…')
            async with session.ws_connect(target, heartbeat=15, max_msg_size=131072, timeout=aiohttp.ClientWSTimeout(ws_receive=None, ws_close=5)) as ws:
                await ws.send_json({'type': 'host', 'password': password})
                first = await ws.receive(timeout=20)
                if first.type != aiohttp.WSMsgType.TEXT:
                    raise RuntimeError('待機を開始できません [WS-REGISTER]')
                registration = json.loads(first.data)
                if not isinstance(registration, dict):
                    raise RuntimeError('不正なサーバー応答です [WS-PROTOCOL]')
                if registration.get('type') != 'registered':
                    message = registration.get('message', '待機を開始できません [WS-REGISTER]')
                    if registration.get('code') in ('AUTH_REQUIRED', 'NOT_CONFIGURED', 'RATE_LIMIT', 'UPDATE_REQUIRED'):
                        raise HostAuthError(message, registration['code'])
                    raise RuntimeError(message)
                notify('waiting', '自動接続の待機中 · 画面はまだ共有されていません')
                messages = asyncio.Queue(maxsize=16)
                async def incoming():
                    nonlocal pc, track, audio_track, browser_video, browser_video_task, raw_video, control, approved, terminal_reason
                    while True:
                        d = await messages.get()
                        kind = d.get('type')
                        if kind == 'approved' and not approved:
                            approved = True
                            notify('sharing', '本人認証済みの端末が接続しました。画面を共有しています。')
                        elif kind == 'offer' and approved and pc is None:
                            sdp = d.get('sdp')
                            if not isinstance(sdp, str) or not 0 < len(sdp) <= 100000:
                                raise RuntimeError('不正な接続情報です [RTC-SDP]')
                            pc = RTCPeerConnection(RTCConfiguration(iceServers=[RTCIceServer(urls=STUN)]))
                            try:
                                track = DesktopTrack(on_error=capture_failed)
                                await track.prepare()
                                control = InputDispatcher(Control(track.monitor))
                            except Exception as exc:
                                raise RuntimeError(f'画面収録または操作権限を確認してください [CAPTURE-INIT]: {type(exc).__name__}') from exc
                            channels = {}
                            async def start_optional_video(hello):
                                nonlocal browser_video
                                # No loopback listener, browser capture or extra negotiation
                                # until the authenticated viewer has working video and controls.
                                def send_screenroom(data):
                                    ch = channels.get('control')
                                    if ch is None or ch.readyState != 'open' or stop.is_set():
                                        return False
                                    ch.send(json.dumps(data))
                                    return True
                                candidate = BrowserVideo(send_screenroom, track.set_paused, notify)
                                try:
                                    await asyncio.wait_for(candidate.start(), timeout=5)
                                    if stop.is_set() or not send_screenroom({'type': 'screenroom-available'}):
                                        await candidate.close()
                                        return
                                    browser_video = candidate
                                    candidate.viewer_message(hello)
                                except asyncio.CancelledError:
                                    await candidate.close()
                                    raise
                                except Exception:
                                    await candidate.close()
                                    send_screenroom({'type': 'screenroom-unavailable'})
                            @pc.on('datachannel')
                            def channel(ch):
                                nonlocal raw_video
                                if ch.label == 'raw-video':
                                    if (stop.is_set() or channels.get('control') is None or
                                            channels['control'].readyState != 'open' or
                                            not callable(getattr(track, 'capture_raw', None)) or
                                            (raw_video is not None and not raw_video.closed)):
                                        ch.close()
                                        return
                                    if browser_video is not None and browser_video.active_id is not None:
                                        browser_video.reset()
                                    raw_video = session_raw = RawVideoSession(ch, track.capture_raw, track.set_paused)
                                    @ch.on('message')
                                    def raw_message(value):
                                        session_raw.message(value)
                                    @ch.on('close')
                                    def raw_closed():
                                        session_raw.close()
                                    return
                                if ch.label not in ('control', 'motion') or ch.label in channels or stop.is_set():
                                    ch.close()
                                    return
                                channels[ch.label] = ch
                                if ch.label == 'motion':
                                    @ch.on('message')
                                    def move(value):
                                        if channels.get('control') is not None and channels['control'].readyState == 'open':
                                            control.handle(value, motion=True)
                                    return
                                def capabilities():
                                    def report(cursor):
                                        if stop.is_set() or ch.readyState != 'open':
                                            return
                                        try:
                                            ch.send(json.dumps({'type': 'capabilities', 'quality': list(PROFILES), 'fpsControl': True, 'motion': True, 'cursorSync': True, 'inputAck': True, 'keyboardExtended': True, 'platform': platform.system(), 'cursor': cursor, 'qualityAck': True, 'nativeMaxFps': 60, 'audio': audio_track is not None, 'screenroomVideo': getattr(track, 'single_monitor', False) is True and callable(getattr(track, 'set_paused', None)), 'rawVideo': callable(getattr(track, 'capture_raw', None)) and callable(getattr(track, 'set_paused', None))}))
                                        except Exception:
                                            pass
                                    control.cursor_snapshot(report)
                                @ch.on('open')
                                def opened():
                                    capabilities()
                                if ch.readyState == 'open':
                                    capabilities()
                                @ch.on('message')
                                def message(value):
                                    nonlocal browser_video_task
                                    if isinstance(value, str) and len(value) <= 64000 and '"screenroom-' in value:
                                        try:
                                            signal_data = json.loads(value)
                                        except (ValueError, TypeError):
                                            signal_data = None
                                        if isinstance(signal_data, dict):
                                            kind = signal_data.get('type')
                                            if kind == 'screenroom-hello':
                                                if (getattr(track, 'single_monitor', False) is True and
                                                    callable(getattr(track, 'set_paused', None)) and
                                                    not stop.is_set() and browser_video is None and
                                                    (browser_video_task is None or browser_video_task.done())):
                                                    browser_video_task = asyncio.create_task(start_optional_video(signal_data))
                                                return
                                            if kind in ('screenroom-answer', 'screenroom-ice', 'screenroom-ready', 'screenroom-stop'):
                                                if browser_video is not None:
                                                    try:
                                                        browser_video.viewer_message(signal_data)
                                                    except Exception:
                                                        browser_video.reset()
                                                return
                                    if isinstance(value, str) and len(value) <= 256:
                                        try:
                                            data = json.loads(value)
                                        except (ValueError, TypeError):
                                            data = None
                                        if isinstance(data, dict) and data.get('type') == 'capabilities-request':
                                            capabilities()
                                            return
                                        if isinstance(data, dict) and data.get('type') == 'audio':
                                            enabled = data.get('enabled')
                                            if audio_track is not None and type(enabled) is bool:
                                                audio_track.set_enabled(enabled)
                                            return
                                        if isinstance(data, dict) and data.get('type') == 'cursor':
                                            request_id = data.get('request')
                                            if type(request_id) is int and 0 <= request_id < 2**53:
                                                def report(cursor):
                                                    if not stop.is_set() and ch.readyState == 'open':
                                                        try:
                                                            ch.send(json.dumps({'type': 'cursor', 'request': request_id, 'cursor': cursor}))
                                                        except Exception:
                                                            pass
                                                control.cursor_snapshot(report)
                                            return
                                        if isinstance(data, dict) and data.get('type') == 'quality':
                                            profile = data.get('profile')
                                            accepted = False
                                            if isinstance(profile, str):
                                                try:
                                                    accepted = track.set_profile(profile) is True
                                                except Exception:
                                                    pass
                                            request_id = data.get('request')
                                            if type(request_id) is int and 0 <= request_id < 2**53:
                                                try:
                                                    ch.send(json.dumps({'type':'quality-ack','request':request_id,'profile':profile,'accepted':accepted}))
                                                except Exception:
                                                    pass
                                            return
                                        if isinstance(data, dict) and data.get('type') == 'fps':
                                            track.set_fps(data.get('value'))
                                            return
                                    # Acknowledge only after the serial OS worker actually dispatches.
                                    try:
                                        envelope = json.loads(value) if isinstance(value,str) and len(value)<=8192 else None
                                    except (ValueError, TypeError):
                                        envelope = None
                                    ack = envelope.get('ack') if isinstance(envelope,dict) else None
                                    def report(result):
                                        if not stop.is_set() and ch.readyState == 'open' and type(ack) is int and 0 <= ack < 2**53:
                                            try:
                                                ch.send(json.dumps({'type':'input-ack','ack':ack,'result':result if result in ('ok','closed','invalid','busy','held','os-error','ignored') else 'invalid'}))
                                            except Exception:
                                                pass
                                    control.handle(value, done=report)
                                @ch.on('close')
                                def closed():
                                    control.stop()
                                    stop.set()
                            @pc.on('connectionstatechange')
                            async def state():
                                notify('status', 'WebRTC: ' + pc.connectionState)
                                if pc.connectionState in ('failed', 'closed', 'disconnected'):
                                    control.stop()
                                    stop.set()
                            await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type='offer'))
                            pc.addTrack(track)
                            # Never add an unoffered audio transceiver (older viewers).
                            if audio_supported() and any(t.kind == 'audio' for t in pc.getTransceivers()):
                                def audio_state(state):
                                    ch=channels.get('control')
                                    if ch is not None and ch.readyState=='open':
                                        try:
                                            ch.send(json.dumps({'type':'audio-state','state':state}))
                                        except Exception:
                                            pass
                                audio_track=SystemAudioTrack(on_state=audio_state)
                                pc.addTrack(audio_track)
                            answer = await pc.createAnswer()
                            await asyncio.wait_for(pc.setLocalDescription(answer), timeout=25)
                            await ws.send_json({'type': 'answer', 'sdp': pc.localDescription.sdp})
                        else:
                            raise RuntimeError('接続の手順が正しくありません [WS-PROTOCOL]')
                async def watch_drag():
                    while not stop.is_set():
                        if control:
                            control.check_drag()
                        await asyncio.sleep(.25)
                reader = asyncio.create_task(receive_messages(ws, messages))
                processor = asyncio.create_task(incoming())
                stopper = asyncio.create_task(stop.wait())
                watchdog = asyncio.create_task(watch_drag())
                tasks = (reader, processor, stopper, watchdog)
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    if reader in done:
                        terminal_reason = reader.result()
                    if processor in done:
                        processor.result()
                    if watchdog in done:
                        watchdog.result()
                    if not done:
                        terminal_reason = '接続期限が切れました。'
                finally:
                    if control:
                        control.stop()
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
    except aiohttp.WSServerHandshakeError as exc:
        raise RuntimeError(f'WebSocket接続に失敗しました [WS-HTTP-{exc.status}] {exc.message}') from exc
    except asyncio.TimeoutError as exc:
        raise RuntimeError('接続サーバーの応答がありません [WS-TIMEOUT]') from exc
    except aiohttp.ClientError as exc:
        raise RuntimeError(f'WebSocket通信に失敗しました [WS] {type(exc).__name__}: {exc}') from exc
    finally:
        if control:
            control.stop()
        if raw_video is not None:
            raw_video.close()
        if browser_video_task is not None and not browser_video_task.done():
            browser_video_task.cancel()
            await asyncio.gather(browser_video_task, return_exceptions=True)
        if browser_video:
            try:
                await browser_video.close()
            except Exception:
                pass
        if audio_track:
            audio_track.stop()
        if track:
            track.stop()
        if control:
            await control.close()
        try:
            if pc:
                await asyncio.wait_for(pc.close(), timeout=5)
        except Exception:
            pass
        finally:
            notify('stopped', terminal_reason or '今回の共有を停止しました。')

async def wait_continuously(url, password, notify=console_event):
    """Stay available only while the owner keeps the visible application open."""
    delay = 2
    while True:
        registered = False
        def event(kind, value):
            nonlocal registered
            if kind == 'waiting':
                registered = True
            notify(kind, value)
        try:
            await run(url, password, notify=event)
        except HostAuthError as exc:
            if exc.code != 'RATE_LIMIT':
                raise
            notify('status', str(exc))
            await asyncio.sleep(65)
            continue
        except Exception as exc:
            notify('status', f'通信エラー: {type(exc).__name__}: {exc}')
        if registered:
            delay = 1
        notify('status', f'接続待機に戻ります（{delay}秒後）…')
        await asyncio.sleep(delay)
        delay = min(delay*2, 30)

def configure_platform():
    if platform.system() not in ('Windows', 'Darwin'):
        raise RuntimeError('この試作版の対象はWindowsとmacOSです。')
    if platform.system() == 'Windows':
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
def main():
    configure_platform()
    print('PC-LINK / HOST PREVIEW\n本人のPC、または明示的な許可があるPCのみで利用してください。\n接続中はこのウィンドウを閉じないでください。Ctrl+Cで停止します。')
    p = argparse.ArgumentParser()
    p.add_argument('--server')
    args = p.parse_args()
    try:
        url = args.server or input('公開サイトURL (https://...): ')
        password = getpass.getpass('本人用パスワード: ')
        if not (20 <= len(password) <= 128 and password.isascii()):
            raise ValueError('20文字以上128文字以下の半角パスワードを入力してください。')
        asyncio.run(wait_continuously(url, password))
    except KeyboardInterrupt:
        print('\n終了しました。')
    except Exception as exc:
        print(f'接続エラー: {type(exc).__name__}: {exc}', file=sys.stderr)
        sys.exit(1)

if __name__ == '__main__':
    main()
