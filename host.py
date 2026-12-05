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

import aiohttp
import av
import mss
import numpy as np
from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription, VideoStreamTrack
from pynput import keyboard, mouse
from signaling import receive_messages

STUN = 'stun:stun.l.google.com:19302'
KEYS = {'Enter': 'enter', 'Backspace': 'backspace', 'Tab': 'tab', 'Escape': 'esc',
        'ArrowUp': 'up', 'ArrowDown': 'down', 'ArrowLeft': 'left', 'ArrowRight': 'right',
        'Delete': 'delete', 'Home': 'home', 'End': 'end', 'PageUp': 'page_up', 'PageDown': 'page_down', ' ': 'space'}
MODIFIERS = {'Ctrl': 'ctrl', 'Alt': 'alt', 'Shift': 'shift', 'Meta': 'cmd'}

def url_for(raw):
    p = urlsplit(raw.strip())
    if p.username or p.password or p.query or p.fragment or p.path not in ('', '/') or not p.hostname:
        raise ValueError('サイトのトップURLを入力してください。')
    if p.scheme == 'https':
        return 'wss://' + p.netloc + '/ws'
    if p.scheme == 'http' and p.hostname in ('localhost', '127.0.0.1', '::1'):
        return 'ws://' + p.netloc + '/ws'
    raise ValueError('HTTPSのサイトURLが必要です。HTTPはローカル検証のみ。')

def normalized(v):
    if type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1:
        raise ValueError('invalid coordinate')
    return v

class DesktopTrack(VideoStreamTrack):
    def __init__(self, fps=15, on_error=None):
        super().__init__()
        self.capture = mss.mss()
        self.on_error = on_error
        self.capture_closed = False
        try:
            if len(self.capture.monitors) < 2:
                raise RuntimeError('操作できるディスプレイがありません [DISPLAY]')
            self.monitor = dict(self.capture.monitors[1])
        except Exception:
            self.stop()
            raise
        self.interval = 1 / fps
        self.next_frame = time.monotonic()
        self.started = self.next_frame
    async def recv(self):
        await asyncio.sleep(max(0, self.next_frame-time.monotonic()))
        self.next_frame = max(self.next_frame + self.interval, time.monotonic())
        pts, base = round((time.monotonic()-self.started)*90000), Fraction(1, 90000)
        try:
            if self.readyState != 'live':
                raise RuntimeError('capture stopped')
            frame = av.VideoFrame.from_ndarray(np.asarray(self.capture.grab(self.monitor)), format='bgra')
            ratio = min(1, 1280 / frame.width, 720 / frame.height)
            frame = frame.reformat(width=max(2, int(frame.width*ratio)//2*2), height=max(2, int(frame.height*ratio)//2*2), format='yuv420p')
            frame.pts, frame.time_base = pts, base
            return frame
        except Exception:
            if self.readyState == 'live' and self.on_error:
                self.on_error()
            self.stop()
            raise
    def stop(self):
        super().stop()
        if not self.capture_closed:
            self.capture_closed = True
            try:
                self.capture.close()
            except Exception:
                pass

class Control:
    def __init__(self, bounds):
        self.bounds = bounds
        self.mouse = mouse.Controller()
        self.keyboard = keyboard.Controller()
        self.held = False
        self.last_drag = 0.0
        self.times = []
        self.closed = False
    def release(self):
        if self.held:
            try:
                self.mouse.release(mouse.Button.left)
            except Exception:
                pass
            self.held = False
    def stop(self):
        self.closed = True
        self.release()
    def check_drag(self):
        if self.held and time.monotonic() - self.last_drag > 8:
            self.release()
    def position(self, data):
        b = self.bounds
        x, y = normalized(data.get('x')), normalized(data.get('y'))
        self.mouse.position = (b['left'] + round(x*(b['width']-1)), b['top'] + round(y*(b['height']-1)))
    def handle(self, message):
        if self.closed or not isinstance(message, str) or len(message) > 8192:
            return
        try:
            d = json.loads(message)
            if not isinstance(d, dict):
                return
            kind = d.get('type')
            if kind == 'release':
                self.release()
                return
            now = time.monotonic()
            self.times = [t for t in self.times if now-t < 1]
            if kind != 'up':
                if len(self.times) >= 100:
                    return
                self.times.append(now)
            if kind in ('move', 'click', 'down', 'up'):
                if kind == 'up':
                    try:
                        self.position(d)
                    finally:
                        self.release()
                    return
                self.position(d)
                if kind == 'click' and not self.held:
                    if d.get('button') not in ('left', 'right'):
                        return
                    count = d.get('count', 1)
                    if type(count) is not int or count not in (1, 2):
                        return
                    self.mouse.click(mouse.Button.right if d.get('button') == 'right' else mouse.Button.left, count)
                elif kind == 'down' and not self.held:
                    self.mouse.press(mouse.Button.left)
                    self.held = True
                    self.last_drag = now
                elif kind == 'move' and self.held:
                    self.last_drag = now
            elif kind == 'scroll':
                n = d.get('dy')
                if type(n) is int and -5 <= n <= 5:
                    self.mouse.scroll(0, n)
            elif kind == 'text':
                text = d.get('text')
                if isinstance(text, str) and 0 < len(text) <= 500 and all(c.isprintable() or c in '\n\t' for c in text):
                    self.keyboard.type(text)
            elif kind == 'key':
                k = d.get('key')
                mods = d.get('mods', [])
                if not isinstance(k, str) or not isinstance(mods, list) or len(mods) > 4 or any(not isinstance(m,str) or m not in MODIFIERS for m in mods):
                    return
                if k in KEYS:
                    key = getattr(keyboard.Key, KEYS[k])
                elif re.fullmatch(r'F(?:[1-9]|1[0-2])', k):
                    key = getattr(keyboard.Key, k.lower())
                elif re.fullmatch(r'[a-zA-Z0-9]', k):
                    key = k.lower()
                else:
                    return
                pressed = []
                try:
                    for m in dict.fromkeys(mods):
                        mk = getattr(keyboard.Key, MODIFIERS[m])
                        self.keyboard.press(mk)
                        pressed.append(mk)
                    self.keyboard.press(key)
                    self.keyboard.release(key)
                finally:
                    for mk in reversed(pressed):
                        try:
                            self.keyboard.release(mk)
                        except Exception:
                            pass
        except Exception:
            # Malformed input or denied OS permission must not leave a button held.
            self.release()

class HostAuthError(RuntimeError):
    def __init__(self, message, code='AUTH_REQUIRED'):
        super().__init__(message)
        self.code = code

def console_event(kind, value):
    print(value, flush=True)

async def run(url, password, *, notify=console_event):
    pc = None
    track = None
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
                    nonlocal pc, track, control, approved, terminal_reason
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
                                control = Control(track.monitor)
                            except Exception as exc:
                                raise RuntimeError(f'画面収録または操作権限を確認してください [CAPTURE-INIT]: {type(exc).__name__}') from exc
                            channel_accepted = False
                            @pc.on('datachannel')
                            def channel(ch):
                                nonlocal channel_accepted
                                if ch.label != 'control' or channel_accepted or stop.is_set():
                                    ch.close()
                                    return
                                channel_accepted = True
                                @ch.on('message')
                                def message(value):
                                    control.handle(value)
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
        if track:
            track.stop()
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
            delay = 2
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
