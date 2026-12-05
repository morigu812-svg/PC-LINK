"""Foreground desktop host. Start only on a computer you own or may operate."""
import argparse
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
    def __init__(self, fps=15):
        super().__init__()
        self.capture = mss.mss()
        self.monitor = dict(self.capture.monitors[1])
        self.interval = 1 / fps
        self.next_frame = time.monotonic()
        self.started = self.next_frame
    async def recv(self):
        await asyncio.sleep(max(0, self.next_frame-time.monotonic()))
        self.next_frame = max(self.next_frame + self.interval, time.monotonic())
        pts, base = round((time.monotonic()-self.started)*90000), Fraction(1, 90000)
        frame = av.VideoFrame.from_ndarray(np.asarray(self.capture.grab(self.monitor)), format='bgra')
        ratio = min(1, 1280 / frame.width, 720 / frame.height)
        frame = frame.reformat(width=max(2, int(frame.width*ratio)//2*2), height=max(2, int(frame.height*ratio)//2*2), format='yuv420p')
        frame.pts, frame.time_base = pts, base
        return frame
    def stop(self):
        super().stop()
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
            if len(self.times) >= 100 and kind != 'up':
                return
            self.times.append(now)
            if kind in ('move', 'click', 'down', 'up'):
                self.position(d)
                if kind == 'click' and not self.held:
                    self.mouse.click(mouse.Button.right if d.get('button') == 'right' else mouse.Button.left, 1)
                elif kind == 'down' and not self.held:
                    self.mouse.press(mouse.Button.left)
                    self.held = True
                elif kind == 'up':
                    self.release()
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
                        self.keyboard.release(mk)
        except (ValueError, TypeError, AttributeError, OSError) as exc:
            self.release()
            print(f'操作できない入力を無視しました: {type(exc).__name__}', flush=True)

async def local_approval(challenge):
    result = queue.Queue()
    def read():
        try:
            result.put(input('iPadに表示された6桁の番号を入力して許可（それ以外は拒否）: ').strip())
        except (EOFError, KeyboardInterrupt):
            result.put('')
    threading.Thread(target=read, daemon=True).start()
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        try:
            return result.get_nowait() == challenge
        except queue.Empty:
            await asyncio.sleep(.1)
    return False

def console_event(kind, value):
    if kind == 'code':
        print('\n接続コード: ' + value, flush=True)
        print('5分間有効・1回限り。iPadでサイトを開き、このコードを入力してください。', flush=True)
    else:
        print(value, flush=True)

async def run(url, *, approve=local_approval, notify=console_event):
    pc = None
    track = None
    control = None
    approved = False
    stop = asyncio.Event()
    try:
        target = url_for(url)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=95, connect=30)) as session:
            notify('status', 'HTTPS接続を確認中…（初回はサーバーの起動を待ちます）')
            try:
                async with session.get(url.rstrip('/') + '/health', allow_redirects=False) as response:
                    if response.status != 200:
                        raise RuntimeError(f'HTTPS接続に失敗しました [HTTP {response.status}]')
                    if (await response.json()).get('ok') is not True:
                        raise RuntimeError('接続サーバーの応答を確認できません [HTTP-PROTOCOL]')
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                raise RuntimeError(f'HTTPS接続に失敗しました [HTTP] {type(exc).__name__}: {exc}') from exc
            notify('status', 'HTTPS成功 · WebSocketに接続しています…')
            async with session.ws_connect(target, heartbeat=15, max_msg_size=131072) as ws:
                await ws.send_json({'type': 'host'})
                first = await ws.receive(timeout=20)
                if first.type != aiohttp.WSMsgType.TEXT:
                    raise RuntimeError('接続コードを取得できません [WS-REGISTER]')
                registration = json.loads(first.data)
                if registration.get('type') != 'registered':
                    raise RuntimeError(registration.get('message', '接続コードを取得できません [WS-REGISTER]'))
                code = registration['code']
                notify('code', '-'.join(code[i:i+4] for i in range(0, 12, 4)))
                async def incoming():
                    nonlocal pc, track, control, approved
                    async for msg in ws:
                        if msg.type != aiohttp.WSMsgType.TEXT:
                            break
                        d = json.loads(msg.data)
                        kind = d.get('type')
                        if kind == 'request' and not approved:
                            notify('status', '接続リクエスト：自分のiPadの確認番号を入力してください。')
                            if not await approve(d['challenge']):
                                await ws.send_json({'type': 'decline'})
                                break
                            approved = True
                            await ws.send_json({'type': 'approve', 'challenge': d['challenge']})
                            notify('sharing', '画面・操作の共有を許可しました。いつでも停止できます。')
                        elif kind == 'approved':
                            pass
                        elif kind == 'offer' and approved and pc is None:
                            pc = RTCPeerConnection(RTCConfiguration(iceServers=[RTCIceServer(urls=STUN)]))
                            track = DesktopTrack()
                            control = Control(track.monitor)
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
                            await pc.setRemoteDescription(RTCSessionDescription(sdp=d['sdp'], type='offer'))
                            pc.addTrack(track)
                            answer = await pc.createAnswer()
                            await asyncio.wait_for(pc.setLocalDescription(answer), timeout=25)
                            await ws.send_json({'type': 'answer', 'sdp': pc.localDescription.sdp})
                        elif kind in ('ended', 'error'):
                            notify('status', d.get('reason', d.get('message', '接続終了')))
                            break
                receiver = asyncio.create_task(incoming())
                stopper = asyncio.create_task(stop.wait())
                try:
                    done, _ = await asyncio.wait((receiver, stopper), timeout=2100, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    if control:
                        control.stop()
                    receiver.cancel()
                    stopper.cancel()
                    await asyncio.gather(receiver, stopper, return_exceptions=True)
    except aiohttp.WSServerHandshakeError as exc:
        raise RuntimeError(f'WebSocket接続に失敗しました [WS-HTTP-{exc.status}] {exc.message}') from exc
    except asyncio.TimeoutError as exc:
        raise RuntimeError('接続サーバーの応答がありません [WS-TIMEOUT]') from exc
    except aiohttp.ClientError as exc:
        raise RuntimeError(f'WebSocket通信に失敗しました [WS] {type(exc).__name__}: {exc}') from exc
    finally:
        if control:
            control.stop()
        if pc:
            await pc.close()
        if track:
            track.stop()
        notify('stopped', '共有を停止しました。再接続には新しいコードが必要です。')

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
        asyncio.run(run(args.server or input('公開サイトURL (https://...): ')))
    except KeyboardInterrupt:
        print('\n終了しました。')
    except Exception as exc:
        print(f'接続エラー: {type(exc).__name__}: {exc}', file=sys.stderr)
        sys.exit(1)

if __name__ == '__main__':
    main()
