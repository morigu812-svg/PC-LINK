"""Opt-in browser-native video for an existing authenticated PC-LINK session.

Only the owner can open the per-session loopback page and grant screen capture.
The established control channel carries SDP and ICE, never video or local credentials.
"""
import asyncio
import json
import re
import secrets
from aiohttp import web

MAX_SDP = 32000
MAX_ICE = 128
ID = re.compile(r"[0-9a-f-]{36}\Z")

HTML = """<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>PC-LINK · Screenroom映像</title>
<style>body{font:16px system-ui;background:#151a22;color:#f5f7fa;max-width:580px;margin:60px auto;padding:24px}button{font:inherit;padding:12px 18px;margin-right:8px}p{line-height:1.7}</style>
<h1>Screenroom映像</h1><p>PC-LINKの優先映像方式です。接続済みのPC-LINK端末へ、このPCの画面を直接共有します。ブラウザの画面選択で「画面全体」を選んでください。タブやウィンドウの共有は遠隔操作位置が合わないため利用できません。</p>
<button id="start" disabled>画面共有を開始</button><button id="stop" disabled>停止</button><p id="status" role="status">PCアプリに接続中…</p><script src="app.js" defer></script></html>"""

SCRIPT = r"""'use strict';
const start=document.getElementById('start'),stop=document.getElementById('stop'),status=document.getElementById('status');
const socket=new WebSocket(new URL('ws',location.href).href.replace(/^http/,'ws'));
const trickleEnabled=false; // replaced by the authenticated session capability
let local=null,pc=null,id=null,attempt=0,iceState=null;
let closing=false,connectedOnce=false;
function send(type,fields={}){
  if(socket.readyState!==WebSocket.OPEN)return false;
  try{socket.send(JSON.stringify({type,...fields}));return true;}catch{return false;}
}
function end(notify=true,message='画面共有を停止しました。'){
  attempt++;
  const oldId=id,oldPc=pc,oldStream=local;
  id=pc=local=iceState=null;
  if(notify&&oldId)send('stop',{id:oldId});
  if(oldPc)oldPc.close();
  if(oldStream)oldStream.getTracks().forEach(t=>t.stop());
  start.disabled=closing||socket.readyState!==WebSocket.OPEN;
  stop.disabled=true;status.textContent=message;
}
function closeSharingPage(notify=true,message='画面共有を停止しました。'){
  if(closing)return;
  closing=true;
  // Release capture and notify the existing PC-LINK session before closing.
  end(notify,message);
  try{socket.close();}catch{}
  // Only this dedicated local sharing document requests its own closure.
  // If the browser disallows script closure, sharing is already stopped.
  status.textContent=message+' 自動で閉じない場合は、この共有タブを手動で閉じてください。';
  try{window.close();}catch{}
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
socket.onopen=()=>{if(closing)return;connectedOnce=true;start.disabled=false;status.textContent='画面共有を開始できます。';};
socket.onclose=()=>{
  if(closing)return;
  if(connectedOnce)closeSharingPage(false,'PC-LINKの接続が終了しました。');
  else end(false,'PCアプリとの接続に失敗しました。');
};
socket.onerror=()=>{
  if(closing)return;
  if(connectedOnce)closeSharingPage(false,'PCアプリとの接続が終了しました。');
  else end(false,'PCアプリとの接続に失敗しました。');
};
// Screenroom's candidate queues: send SDP first, then forward ICE as it arrives.
function makeIceState(peer,link){
  const state={peer,link,sent:false,out:[],in:[],remote:false,chain:Promise.resolve(),sentCount:0,receivedCount:0};
  const valid=()=>pc===peer&&id===link&&iceState===state;
  state.valid=valid;
  if(trickleEnabled)peer.onicecandidate=({candidate})=>{
    if(!candidate||!valid()||state.sentCount>=128)return;
    state.sentCount++;
    const data=candidate.toJSON();
    if(state.sent)send('ice',{id:link,candidate:data});
    else state.out.push(data);
  };
  return state;
}
function addRemoteIce(state,candidate){
  if(!state||!state.valid()||!trickleEnabled||!candidate||state.receivedCount>=128)return;
  state.receivedCount++;
  if(!state.remote){state.in.push(candidate);return;}
  state.chain=state.chain.then(()=>state.valid()?state.peer.addIceCandidate(candidate):undefined).catch(()=>{});
}
async function acceptAnswer(state,sdp){
  if(!state||!state.valid()||state.remote)return;
  await state.peer.setRemoteDescription({type:'answer',sdp});
  if(!state.valid())return;
  state.remote=true;
  for(const candidate of state.in.splice(0)){
    state.chain=state.chain.then(()=>state.valid()?state.peer.addIceCandidate(candidate):undefined).catch(()=>{});
  }
}
socket.onmessage=async event=>{
  const state=iceState;
  try{
    const data=JSON.parse(event.data);
    if(data.id!==id||!pc||!state)return;
    if(data.type==='stop'){closeSharingPage(false,'映像接続が終了しました。');return;}
    if(data.type==='answer'&&typeof data.sdp==='string')await acceptAnswer(state,data.sdp);
    else if(data.type==='ice')addRemoteIce(state,data.candidate);
  }catch{if(state&&state.valid())closeSharingPage(true,'映像接続に失敗しました。');}
};
start.onclick=async()=>{
  if(closing||socket.readyState!==WebSocket.OPEN)return;
  const run=++attempt;start.disabled=true;stop.disabled=false;
  try{
    // Screenroom's native capture path; retain PC-LINK's requested 60fps target and full-screen selection.
    const stream=await navigator.mediaDevices.getDisplayMedia({video:{frameRate:{ideal:60,max:60},displaySurface:'monitor'},audio:false});
    if(run!==attempt||socket.readyState!==WebSocket.OPEN){stream.getTracks().forEach(t=>t.stop());return;}
    local=stream;
    const track=stream.getVideoTracks()[0];
    if(!track||track.getSettings().displaySurface!=='monitor')throw Error('ChromeまたはEdgeで「画面全体」を選んでください。');
    id=crypto.randomUUID();
    const peer=new RTCPeerConnection({iceServers:[{urls:'stun:stun.l.google.com:19302'}]});pc=peer;
    const state=iceState=makeIceState(peer,id);
    // Same native browser media-track path as Screenroom.
    for(const t of local.getTracks())peer.addTrack(t,local);
    track.addEventListener('ended',()=>{if(pc===peer)closeSharingPage();},{once:true});
    peer.onconnectionstatechange=()=>{
      if(pc!==peer)return;
      if(peer.connectionState==='connected')status.textContent='画面をWebRTCで直接配信しています。';
      if(['failed','closed'].includes(peer.connectionState))closeSharingPage(true,'映像接続に失敗しました。');
    };
    const offer=await peer.createOffer();
    await peer.setLocalDescription(offer);
    if(!trickleEnabled)await gather(peer);
    if(run!==attempt||!state.valid())return;
    if(!send('offer',{id,sdp:peer.localDescription.sdp,...(trickleEnabled?{trickle:true}:{})}))throw Error('PCアプリに接続できません。');
    state.sent=true;
    for(const candidate of state.out.splice(0))send('ice',{id,candidate});
    status.textContent='視聴端末に映像を接続中…';
  }catch(error){
    if(run!==attempt||closing)return;
    const message=error.message||'画面共有を開始できませんでした。';
    // A canceled permission prompt should allow another attempt.
    end(true,message);
  }
};
stop.onclick=()=>closeSharingPage();
window.addEventListener('pagehide',()=>{
  // Manual navigation/closing also cleans up, without trying to close a new page.
  if(closing)return;
  closing=true;end();try{socket.close();}catch{}
});
"""


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def valid_sdp(value):
    return isinstance(value, str) and 0 < len(value) <= MAX_SDP and value.startswith('v=0')


def valid_candidate(value):
    if not isinstance(value, dict):
        return False
    candidate = value.get('candidate')
    mid = value.get('sdpMid')
    index = value.get('sdpMLineIndex')
    ufrag = value.get('usernameFragment')
    return (isinstance(candidate, str) and candidate.startswith('candidate:') and
            0 < len(candidate) <= 2048 and candidate.isprintable() and
            (mid is None or isinstance(mid, str) and len(mid) <= 128) and
            (index is None or type(index) is int and 0 <= index <= 32) and
            (mid is not None or index is not None) and
            (ufrag is None or isinstance(ufrag, str) and len(ufrag) <= 256) and
            set(value) <= {'candidate', 'sdpMid', 'sdpMLineIndex', 'usernameFragment'})


class BrowserVideo:
    def __init__(self, send_viewer, pause_native, notify):
        self.send_viewer = send_viewer
        self.pause_native = pause_native
        self.notify = notify
        self.token = secrets.token_urlsafe(32)
        self.runner = self.socket = self.origin = self.url = self.active_id = None
        self.enabled = False
        self.trickle = False
        self.active_trickle = False
        self.ice_to_browser = self.ice_to_viewer = 0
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
        script = SCRIPT.replace('const trickleEnabled=false;', 'const trickleEnabled=true;') if self.trickle else SCRIPT
        return self.response(request, script, 'application/javascript')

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
        self.active_trickle = False
        self.ice_to_browser = self.ice_to_viewer = 0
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
                self.trickle = data.get('trickle') is True
                self.enabled = True
                self.notify('screenroom_url', self.url)
            return
        if not self.enabled or not valid_id(data.get('id')) or data['id'] != self.active_id:
            return
        if kind == 'screenroom-answer' and valid_sdp(data.get('sdp')):
            self._to_browser({'type': 'answer', 'id': self.active_id, 'sdp': data['sdp']})
        elif (kind == 'screenroom-ice' and self.active_trickle and
              self.ice_to_browser < MAX_ICE and valid_candidate(data.get('candidate'))):
            self.ice_to_browser += 1
            self._to_browser({'type': 'ice', 'id': self.active_id, 'candidate': data['candidate']})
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
                    self.active_trickle = self.trickle and data.get('trickle') is True
                    self.ice_to_browser = self.ice_to_viewer = 0
                    offer = {'type': 'screenroom-offer', 'id': self.active_id, 'sdp': data['sdp']}
                    if self.active_trickle:
                        offer['trickle'] = True
                    if not self._send(offer):
                        self.reset()
                elif (data.get('type') == 'ice' and data['id'] == self.active_id and
                      self.active_trickle and self.ice_to_viewer < MAX_ICE and valid_candidate(data.get('candidate'))):
                    self.ice_to_viewer += 1
                    self._send({'type': 'screenroom-ice', 'id': self.active_id, 'candidate': data['candidate']})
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
