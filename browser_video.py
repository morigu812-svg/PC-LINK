"""Opt-in browser-native video for an existing authenticated PC-LINK session.

Only the owner can open the per-session loopback page and grant screen capture.
The established control channel carries SDP, never video or local credentials.
"""
import asyncio
import json
import re
import secrets
from aiohttp import web

MAX_SDP = 32000
ID = re.compile(r"[0-9a-f-]{36}\Z")

HTML = """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PC-LINK · Screenroom映像</title>
<style>body{font:16px system-ui;background:#151a22;color:#f5f7fa;max-width:580px;margin:60px auto;padding:24px}button{font:inherit;padding:12px 18px;margin-right:8px}p{line-height:1.7}</style>
<h1>Screenroom映像</h1><p>接続済みのPC-LINK端末へ、このPCの画面を直接共有します。ブラウザの画面選択で「画面全体」を選んでください。タブやウィンドウの共有は遠隔操作位置が合わないため利用できません。</p>
<button id="start" disabled>画面共有を開始</button><button id="stop" disabled>停止</button><p id="status" role="status">PCアプリに接続中…</p><script src="app.js" defer></script></html>"""

SCRIPT = r"""'use strict';
const start=document.getElementById('start'),stop=document.getElementById('stop'),status=document.getElementById('status');
const socket=new WebSocket(new URL('ws',location.href).href.replace(/^http/,'ws'));
let local=null,pc=null,id=null,attempt=0;
function send(type,fields={}){
  if(socket.readyState!==WebSocket.OPEN)return false;
  try{socket.send(JSON.stringify({type,...fields}));return true;}catch{return false;}
}
function end(notify=true,message='画面共有を停止しました。'){
  attempt++;
  const oldId=id,oldPc=pc,oldStream=local;
  id=pc=local=null;
  if(notify&&oldId)send('stop',{id:oldId});
  if(oldPc)oldPc.close();
  if(oldStream)oldStream.getTracks().forEach(t=>t.stop());
  start.disabled=socket.readyState!==WebSocket.OPEN;
  stop.disabled=true;status.textContent=message;
}
function gather(peer){
  if(peer.iceGatheringState==='complete')return Promise.resolve();
  return new Promise((resolve,reject)=>{
    const cleanup=()=>{clearTimeout(timer);peer.removeEventListener('icegatheringstatechange',check);};
    const check=()=>{if(peer.iceGatheringState==='complete'){cleanup();resolve();}};
    const timer=setTimeout(()=>{cleanup();reject(Error('接続候補の取得がタイムアウトしました。'));},15000);
    peer.addEventListener('icegatheringstatechange',check);check();
  });
}
socket.onopen=()=>{start.disabled=false;status.textContent='画面共有を開始できます。';};
socket.onclose=()=>end(false,'PC-LINKの接続が終了しました。');
socket.onerror=()=>end(false,'PCアプリとの接続に失敗しました。');
socket.onmessage=async event=>{
  try{
    const data=JSON.parse(event.data);
    if(data.id!==id||!pc)return;
    if(data.type==='stop'){end(false,'映像接続が終了しました。従来の画質に戻ります。');return;}
    if(data.type==='answer'&&typeof data.sdp==='string'){
      const peer=pc;
      await peer.setRemoteDescription({type:'answer',sdp:data.sdp});
    }
  }catch{end(true,'映像接続に失敗しました。従来の画質に戻ります。');}
};
start.onclick=async()=>{
  const run=++attempt;start.disabled=true;stop.disabled=false;
  try{
    // Same capture constraints as Screenroom, with full-screen selection required for input mapping.
    const stream=await navigator.mediaDevices.getDisplayMedia({video:{frameRate:{ideal:15,max:30},displaySurface:'monitor'},audio:false});
    if(run!==attempt||socket.readyState!==WebSocket.OPEN){stream.getTracks().forEach(t=>t.stop());return;}
    local=stream;
    const track=stream.getVideoTracks()[0];
    if(!track||track.getSettings().displaySurface!=='monitor')throw Error('ChromeまたはEdgeで「画面全体」を選んでください。');
    id=crypto.randomUUID();
    const peer=new RTCPeerConnection({iceServers:[{urls:'stun:stun.l.google.com:19302'}]});pc=peer;
    // Same native browser media-track path as Screenroom.
    for(const t of local.getTracks())peer.addTrack(t,local);
    track.addEventListener('ended',()=>{if(pc===peer)end();},{once:true});
    peer.onconnectionstatechange=()=>{
      if(pc!==peer)return;
      if(peer.connectionState==='connected')status.textContent='画面をWebRTCで直接配信しています。';
      if(['failed','closed'].includes(peer.connectionState))end(true,'映像接続に失敗しました。');
    };
    await peer.setLocalDescription(await peer.createOffer());
    await gather(peer);
    if(run!==attempt||pc!==peer)return;
    if(!send('offer',{id,sdp:peer.localDescription.sdp}))throw Error('PCアプリに接続できません。');
    status.textContent='視聴端末に映像を接続中…';
  }catch(error){if(run===attempt)end(true,error.message||'画面共有を開始できませんでした。');}
};
stop.onclick=()=>end();
window.addEventListener('pagehide',()=>{end();socket.close();});
"""


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def valid_sdp(value):
    return isinstance(value, str) and 0 < len(value) <= MAX_SDP and value.startswith('v=0')


class BrowserVideo:
    def __init__(self, send_viewer, pause_native, notify):
        self.send_viewer = send_viewer
        self.pause_native = pause_native
        self.notify = notify
        self.token = secrets.token_urlsafe(32)
        self.runner = self.socket = self.origin = self.url = self.active_id = None
        self.enabled = False
        self.paused = False
        self.tasks = set()

    async def start(self):
        app = web.Application(client_max_size=65536)
        prefix = '/' + self.token + '/'
        app.router.add_get(prefix, self.page)
        app.router.add_get(prefix + 'app.js', self.script)
        app.router.add_get(prefix + 'ws', self.connect)
        self.runner = web.AppRunner(app, access_log=None, shutdown_timeout=2)
        try:
            await self.runner.setup()
            await web.TCPSite(self.runner, '127.0.0.1', 0).start()
            self.origin = 'http://127.0.0.1:' + str(self.runner.addresses[0][1])
            self.url = self.origin + prefix
        except BaseException:
            await self.close()
            raise

    def allowed(self, request):
        return self.enabled and self.origin and request.host == self.origin[7:]

    def response(self, request, body, content_type):
        if not self.allowed(request):
            raise web.HTTPForbidden()
        return web.Response(text=body, content_type=content_type, headers={
            'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer',
            'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
            'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src ws://" + self.origin[7:] + "; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        })

    async def page(self, request):
        return self.response(request, HTML, 'text/html')

    async def script(self, request):
        return self.response(request, SCRIPT, 'application/javascript')

    def _send(self, data):
        try:
            return self.send_viewer(data) is True
        except Exception:
            return False

    def _to_browser(self, data):
        socket = self.socket
        if socket is None or socket.closed:
            return
        async def deliver():
            try:
                await socket.send_json(data)
            except Exception:
                pass
        task = asyncio.create_task(deliver())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def _resume(self):
        if self.paused:
            self.paused = False
            self.pause_native(False)

    def reset(self, *, tell_viewer=True, tell_browser=True):
        current, self.active_id = self.active_id, None
        try:
            self._resume()
        except Exception:
            pass
        if current and tell_viewer:
            self._send({'type': 'screenroom-stop', 'id': current})
        if current and tell_browser:
            self._to_browser({'type': 'stop', 'id': current})

    def viewer_message(self, data):
        kind = data.get('type')
        if kind == 'screenroom-hello':
            if self.url and not self.enabled:
                self.enabled = True
                self.notify('screenroom_url', self.url)
            return
        if not self.enabled or not valid_id(data.get('id')) or data['id'] != self.active_id:
            return
        if kind == 'screenroom-answer' and valid_sdp(data.get('sdp')):
            self._to_browser({'type': 'answer', 'id': self.active_id, 'sdp': data['sdp']})
        elif kind == 'screenroom-ready' and not self.paused:
            self.pause_native(True)
            self.paused = True
        elif kind == 'screenroom-stop':
            self.reset(tell_viewer=False)

    async def connect(self, request):
        if not self.allowed(request) or request.headers.get('Origin') != self.origin:
            raise web.HTTPForbidden()
        if self.socket is not None:
            raise web.HTTPConflict()
        socket = web.WebSocketResponse(max_msg_size=65536, heartbeat=15)
        self.socket = socket
        try:
            await socket.prepare(request)
            async for message in socket:
                if message.type != web.WSMsgType.TEXT or len(message.data) > 64000:
                    continue
                try:
                    data = json.loads(message.data)
                except (ValueError, TypeError):
                    continue
                if not isinstance(data, dict) or not valid_id(data.get('id')):
                    continue
                if data.get('type') == 'offer' and valid_sdp(data.get('sdp')) and self.active_id is None:
                    self.active_id = data['id']
                    if not self._send({'type': 'screenroom-offer', 'id': self.active_id, 'sdp': data['sdp']}):
                        self.reset()
                elif data.get('type') == 'stop' and data['id'] == self.active_id:
                    self.reset(tell_browser=False)
        finally:
            if self.socket is socket:
                self.socket = None
                self.reset(tell_browser=False)
        return socket

    async def close(self):
        self.enabled = False
        self.notify('screenroom_url', '')
        self.reset(tell_viewer=False, tell_browser=False)
        if self.socket is not None:
            await self.socket.close()
        for task in tuple(self.tasks):
            task.cancel()
        if self.tasks:
            await asyncio.gather(*tuple(self.tasks), return_exceptions=True)
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
