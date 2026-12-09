"""Authenticated single-owner remote desktop signaling; no media relay."""
import asyncio
import collections
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from pathlib import Path
from aiohttp import web, WSMsgType

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger('pc_link')
VERSION = '0.6.6'
COOKIE = 'pc_link_session'
COOKIE_TTL = 30 * 86400
SESSION_TTL = 1800
NEGOTIATION_TTL = 65
POLL_WAIT = 10
POLL_LEASE = 30
MAX_POLL_PEERS = 8
STUN = 'stun:stun.l.google.com:19302'

class State:
    def __init__(self, password):
        self.password = password
        self.configured = isinstance(password, str) and 20 <= len(password) <= 128 and password.isascii()
        self.room = None
        self.clients = 0
        self.tasks = set()
        self.attempts = {'host': collections.deque(), 'viewer': collections.deque()}
        self.revoked = {}
        self.pollers = {}
        self.closing = False

    def authenticate(self, role, value):
        if not self.configured:
            return 'NOT_CONFIGURED'
        now = time.monotonic()
        attempts = self.attempts[role]
        while attempts and now - attempts[0] >= 60:
            attempts.popleft()
        if len(attempts) >= 8:
            return 'RATE_LIMIT'
        if not isinstance(value, str) or len(value) > 128 or not value.isascii() or not hmac.compare_digest(value, self.password):
            attempts.append(now)
            return 'AUTH_REQUIRED'
        return None

    def sign(self, payload):
        return hmac.new(self.password.encode(), ('pc-link-viewer:' + payload).encode('ascii'), hashlib.sha256).hexdigest()

    def issue(self):
        payload = f'{int(time.time()) + COOKIE_TTL}.{secrets.token_hex(24)}'
        return payload + '.' + self.sign(payload)

    def valid(self, token):
        if not self.configured or not isinstance(token, str) or len(token) > 160 or token in self.revoked:
            return False
        try:
            expiry, nonce, sig = token.split('.')
            return int(expiry) > time.time() and len(nonce) == 48 and len(sig) == 64 and hmac.compare_digest(self.sign(expiry+'.'+nonce), sig)
        except (ValueError, UnicodeError, TypeError):
            return False

    def background(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

class Room:
    def __init__(self, host):
        self.host = host
        self.viewer = None
        self.token = None
        self.phase = 'registering'
        self.started = None
        self.ended = False

class PollPeer:
    """Authenticated HTTP signaling endpoint; no video or control traffic."""
    def __init__(self, token):
        self.id = secrets.token_urlsafe(32)
        self.token = token
        self.room = None
        self.closed = False
        self.changed = asyncio.Event()
        self.messages = []
        self.seq = 0
        self.ack = 0
        self.delivered = 0
        self.reading = False
        self.last_seen = time.monotonic()

    async def send_json(self, data):
        if self.closed or len(self.messages) >= 8:
            raise ConnectionError('Polling peer unavailable')
        self.seq += 1
        self.messages.append({'seq': self.seq, 'message': data})
        self.changed.set()

    async def close(self):
        self.closed = True
        self.changed.set()


def origin_ok(request, required=False):
    origin = request.headers.get('Origin')
    if not origin:
        return not required
    allowed = {f'https://{request.host}', f'http://{request.host}'}
    external = os.getenv('RENDER_EXTERNAL_URL', '').rstrip('/')
    if external.startswith('https://'):
        allowed.add(external)
    return origin in allowed

def error(code, message, status=400):
    return web.json_response({'ok': False, 'code': code, 'message': message}, status=status)

async def auth_status(request):
    s = request.app['state']
    authenticated = s.valid(request.cookies.get(COOKIE))
    return web.json_response({'version': VERSION, 'configured': s.configured, 'authenticated': authenticated,
        'hostWaiting': bool(authenticated and s.room and s.room.phase == 'waiting')})

async def login(request):
    if not origin_ok(request, True):
        return error('ORIGIN', '接続元が無効です。', 403)
    try:
        data = await request.json()
    except (ValueError, TypeError):
        return error('BAD_REQUEST', '入力を確認してください。')
    if not isinstance(data, dict):
        return error('BAD_REQUEST', '入力を確認してください。')
    s = request.app['state']
    failure = s.authenticate('viewer', data.get('password'))
    if failure:
        return error(failure, {'AUTH_REQUIRED':'パスワードが違います。','RATE_LIMIT':'1分後に再試行してください。','NOT_CONFIGURED':'初回設定が必要です。'}[failure],
            {'AUTH_REQUIRED':401,'RATE_LIMIT':429,'NOT_CONFIGURED':503}[failure])
    response = web.json_response({'ok': True})
    local = request.host.split(':')[0] in ('localhost','127.0.0.1') and not os.getenv('RENDER_EXTERNAL_URL')
    response.set_cookie(COOKIE, s.issue(), httponly=True, secure=not local, samesite='Strict', max_age=COOKIE_TTL, path='/')
    return response

async def logout(request):
    if not origin_ok(request, True):
        return error('ORIGIN','接続元が無効です。',403)
    s = request.app['state']
    token = request.cookies.get(COOKIE)
    if s.valid(token):
        s.revoked[token] = int(token.split('.')[0])
        if s.room and s.room.token == token:
            retire(s,s.room,'ログアウトしました。')
    response = web.json_response({'ok':True})
    response.del_cookie(COOKIE,path='/')
    return response

async def send(ws, **data):
    if ws is not None and not ws.closed:
        try:
            await asyncio.wait_for(ws.send_json(data),3)
            return True
        except (ConnectionError,RuntimeError,asyncio.TimeoutError):
            pass
    return False

async def close_peer(ws,reason):
    if ws is not None and not ws.closed:
        await send(ws,type='ended',reason=reason)
        try:
            await asyncio.wait_for(ws.close(),3)
        except (ConnectionError,RuntimeError,asyncio.TimeoutError):
            pass

def retire(s,room,reason,exclude=None):
    if room.ended:
        return
    room.ended=True
    LOG.info('Session ended: phase=%s', room.phase)
    if s.room is room:
        s.room=None
    peers=[p for p in (room.host,room.viewer) if p is not None and p is not exclude]
    async def cleanup():
        await asyncio.gather(*(close_peer(p,reason) for p in peers),return_exceptions=True)
    s.background(cleanup())

def expired(room):
    if room.started is None:
        return False
    limit=NEGOTIATION_TTL if room.phase in ('approved','offered') else SESSION_TTL
    return time.monotonic()-room.started>=limit

async def lifecycle(app):
    s=app['state']
    async def janitor():
        while True:
            await asyncio.sleep(1)
            now=time.time()
            for t,e in list(s.revoked.items()):
                if e<=now:
                    s.revoked.pop(t,None)
            for key, peer in list(s.pollers.items()):
                if time.monotonic() - peer.last_seen >= POLL_LEASE or not s.valid(peer.token):
                    if peer.room and not peer.room.ended:
                        retire(s, peer.room, 'HTTPS接続の期限が切れました。', exclude=peer)
                    await peer.close()
                    s.pollers.pop(key, None)
            if s.room and (expired(s.room) or (s.room.token and not s.valid(s.room.token))):
                retire(s,s.room,'接続期限が切れました。')
    task=asyncio.create_task(janitor())
    yield
    task.cancel()
    await asyncio.gather(task,return_exceptions=True)

async def shutdown(app):
    s=app['state']
    s.closing=True
    if s.room:
        retire(s,s.room,'サーバーが停止しました。')
    await asyncio.gather(*list(s.tasks),return_exceptions=True)

async def websocket(request):
    s=request.app['state']
    if s.closing or s.clients>=64:
        raise web.HTTPServiceUnavailable()
    if not origin_ok(request):
        raise web.HTTPForbidden()
    ws=web.WebSocketResponse(heartbeat=15,max_msg_size=131072)
    if not ws.can_prepare(request).ok:
        return error('WEBSOCKET_UPGRADE_REQUIRED','WebSocket接続が必要です。',426)
    await ws.prepare(request)
    s.clients+=1
    room=None
    role=None
    try:
        first=await ws.receive(timeout=15)
        if first.type!=WSMsgType.TEXT:
            return ws
        data=json.loads(first.data)
        if not isinstance(data,dict):
            return ws
        kind=data.get('type')
        if kind=='probe':
            await send(ws,type='ready')
            return ws
        if not s.configured:
            await send(ws,type='error',code='NOT_CONFIGURED',message='本人用パスワードを設定してください。')
            return ws
        if kind=='host':
            if 'password' not in data:
                await send(ws,type='error',code='UPDATE_REQUIRED',message='古いPCアプリです。Preview 0.3以降を取得してください。')
                return ws
            failure=s.authenticate('host',data.get('password'))
            if failure:
                await send(ws,type='error',code=failure,message={
                    'AUTH_REQUIRED':'PCアプリのパスワードが違います。',
                    'RATE_LIMIT':'認証回数の上限に達しました。1分後に再試行します。',
                    'NOT_CONFIGURED':'Renderで本人用パスワードを設定してください。'}[failure])
                return ws
            if s.room is not None:
                await send(ws,type='error',code='HOST_BUSY',message='別のPCアプリが待機中です。')
                return ws
            room=Room(ws)
            role='host'
            s.room=room
            if not await send(ws,type='registered'):
                return ws
            if room.ended or s.room is not room:
                return ws
            room.phase='waiting'
            LOG.info('Authenticated host waiting')
        elif kind=='join':
            token=request.cookies.get(COOKIE)
            if not origin_ok(request,True) or not s.valid(token):
                LOG.info('Viewer join rejected: AUTH_REQUIRED')
                await send(ws,type='error',code='AUTH_REQUIRED',message='本人認証が必要です。')
                return ws
            candidate=s.room
            if candidate is None:
                LOG.info('Viewer join rejected: HOST_OFFLINE')
                await send(ws,type='error',code='HOST_OFFLINE',message='PCアプリの待機を待っています。')
                return ws
            if candidate.phase!='waiting' or candidate.ended or candidate.host.closed:
                LOG.info('Viewer join rejected: HOST_BUSY')
                await send(ws,type='error',code='HOST_BUSY',message='PCは接続処理中です。')
                return ws
            room=candidate
            role='viewer'
            room.viewer=ws
            room.token=token
            room.phase='approved'
            room.started=time.monotonic()
            if not await send(room.host,type='approved') or room.ended:
                return ws
            if not await send(ws,type='approved'):
                return ws
            LOG.info('Viewer approved: websocket')
        else:
            return ws
        async for msg in ws:
            if msg.type!=WSMsgType.TEXT:
                break
            data=json.loads(msg.data)
            if not isinstance(data,dict) or room.ended or s.room is not room or expired(room):
                break
            kind=data.get('type')
            if kind=='leave':
                break
            if role=='viewer' and not s.valid(room.token):
                break
            if kind=='offer' and role=='viewer' and room.phase=='approved':
                sdp=data.get('sdp')
                if not isinstance(sdp,str) or not 0<len(sdp)<=100000:
                    break
                room.phase='offered'
                if not await send(room.host,type='offer',sdp=sdp):
                    break
                LOG.info('WebRTC offer forwarded')
            elif kind=='answer' and role=='host' and room.phase=='offered':
                sdp=data.get('sdp')
                if not isinstance(sdp,str) or not 0<len(sdp)<=100000:
                    break
                room.phase='connected'
                if not await send(room.viewer,type='answer',sdp=sdp):
                    break
                LOG.info('WebRTC answer forwarded')
            else:
                break
    except (asyncio.TimeoutError,ValueError,TypeError,ConnectionError,RuntimeError) as exc:
        LOG.info('Signaling ended: %s',type(exc).__name__)
    finally:
        if room is not None and role:
            retire(s,room,'相手が切断しました。',exclude=ws)
        s.clients-=1
        if ws.prepared and not ws.closed:
            await ws.close()
    return ws

async def poll_request(request):
    """All polling requests require the existing same-origin viewer session."""
    s = request.app['state']
    if not origin_ok(request, True):
        raise web.HTTPForbidden()
    if not s.configured or s.closing:
        return s, None, None, error('NOT_CONFIGURED','接続サーバーを利用できません。',503)
    token = request.cookies.get(COOKIE)
    if not s.valid(token):
        return s, None, None, error('AUTH_REQUIRED','本人認証が必要です。',401)
    try:
        data = await request.json()
    except (ValueError, TypeError):
        data = None
    if not isinstance(data, dict):
        return s, token, None, error('BAD_REQUEST','通信データが無効です。')
    return s, token, data, None

def find_poll_peer(s, token, data):
    key = data.get('id')
    if not isinstance(key, str) or len(key) > 64:
        return None
    peer = s.pollers.get(key)
    if peer is None or peer.token != token:
        return None
    if time.monotonic() - peer.last_seen >= POLL_LEASE:
        if peer.room and not peer.room.ended:
            retire(s, peer.room, 'HTTPS接続の期限が切れました。', exclude=peer)
        s.background(peer.close())
        s.pollers.pop(key, None)
        return None
    return peer

async def poll_join(request):
    s, token, data, failure = await poll_request(request)
    if failure is not None:
        return failure
    room = s.room
    if room is None:
        return error('HOST_OFFLINE','PCアプリの起動を待っています。',409)
    if room.phase != 'waiting' or room.ended or room.host.closed:
        return error('HOST_BUSY','PCは接続処理中です。',409)
    if len(s.pollers) >= MAX_POLL_PEERS:
        return error('POLL_BUSY','接続処理が混雑しています。再試行してください。',503)
    peer = PollPeer(token)
    peer.room = room
    s.pollers[peer.id] = peer
    room.viewer = peer
    room.token = token
    room.phase = 'approved'
    room.started = time.monotonic()
    if not await send(room.host,type='approved') or room.ended:
        retire(s,room,'PCとの接続が終了しました。',exclude=peer)
        await peer.close()
        s.pollers.pop(peer.id,None)
        return error('HOST_OFFLINE','PCとの接続が終了しました。',409)
    await peer.send_json({'type':'approved'})
    LOG.info('Viewer approved: https')
    return web.json_response({'ok':True,'id':peer.id})

async def poll_read(request):
    s, token, data, failure = await poll_request(request)
    if failure is not None:
        return failure
    peer = find_poll_peer(s,token,data)
    if peer is None:
        return error('SESSION_ENDED','HTTPS接続は終了しています。',410)
    ack = data.get('ack')
    if type(ack) is not int or not peer.ack <= ack <= peer.delivered:
        return error('BAD_ACK','受信確認が無効です。')
    if peer.reading:
        return error('POLL_BUSY','受信処理中です。',409)
    peer.reading = True
    peer.last_seen = time.monotonic()
    try:
        peer.ack = ack
        peer.messages = [m for m in peer.messages if m['seq'] > ack]
        if not peer.messages and not peer.closed:
            peer.changed.clear()
            try:
                await asyncio.wait_for(peer.changed.wait(),POLL_WAIT)
            except asyncio.TimeoutError:
                pass
        if not s.valid(token):
            return error('AUTH_REQUIRED','本人認証が必要です。',401)
        if peer.messages:
            peer.delivered = max(peer.delivered,peer.messages[-1]['seq'])
        elif peer.closed:
            s.pollers.pop(peer.id,None)
            return error('SESSION_ENDED','HTTPS接続は終了しています。',410)
        return web.json_response({'ok':True,'messages':list(peer.messages),'closed':peer.closed})
    finally:
        peer.reading = False

async def poll_send(request):
    s, token, data, failure = await poll_request(request)
    if failure is not None:
        return failure
    peer = find_poll_peer(s,token,data)
    room = peer.room if peer else None
    if not peer or peer.closed or not room or room.ended or room is not s.room or expired(room):
        return error('SESSION_ENDED','HTTPS接続は終了しています。',410)
    sdp = data.get('sdp')
    if data.get('type') != 'offer' or room.phase != 'approved' or not isinstance(sdp,str) or not 0 < len(sdp) <= 100000:
        return error('BAD_SIGNAL','接続情報が無効です。')
    peer.last_seen = time.monotonic()
    room.phase = 'offered'
    if not await send(room.host,type='offer',sdp=sdp) or room.ended:
        retire(s,room,'PCとの通信が切断されました。')
        return error('SESSION_ENDED','PCとの通信が切断されました。',410)
    LOG.info('WebRTC offer forwarded: https')
    return web.json_response({'ok':True})

async def poll_leave(request):
    s, token, data, failure = await poll_request(request)
    if failure is not None:
        return failure
    peer = find_poll_peer(s,token,data)
    if peer:
        if peer.room and not peer.room.ended:
            retire(s,peer.room,'相手が切断しました。',exclude=peer)
        await peer.close()
        s.pollers.pop(peer.id,None)
    return web.json_response({'ok':True})

async def page(request):
    return web.FileResponse(ROOT/'web'/'index.html')
async def javascript(request):
    return web.FileResponse(ROOT/'web'/'app.js')
async def touchpad(request):
    return web.FileResponse(ROOT/'web'/'touchpad.js')
async def keyboard_script(request):
    return web.FileResponse(ROOT/'web'/'keyboard.js')
async def stylesheet(request):
    return web.FileResponse(ROOT/'web'/'style.css')
async def apple_touch_icon(request):
    return web.FileResponse(ROOT/'web'/'apple-touch-icon.png')
async def health(request):
    return web.json_response({'ok':True})
async def config(request):
    if not request.app['state'].valid(request.cookies.get(COOKIE)):
        return error('AUTH_REQUIRED','本人認証が必要です。',401)
    return web.json_response({'iceServers':[{'urls':STUN}]})

@web.middleware
async def headers(request,handler):
    response=await handler(request)
    if not isinstance(response,web.WebSocketResponse):
        response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
            'Referrer-Policy':'no-referrer','X-Frame-Options':'DENY',
            'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' wss: ws:; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"})
    return response

def make_app(password=None):
    app=web.Application(middlewares=[headers],client_max_size=131072)
    app['state']=State(os.getenv('PC_LINK_PASSWORD','') if password is None else password)
    if password is None:
        LOG.info('PC-LINK %s: owner authentication configured=%s',VERSION,app['state'].configured)
    app.cleanup_ctx.append(lifecycle)
    app.on_shutdown.append(shutdown)
    for path,handler in [('/',page),('/apple-touch-icon.png',apple_touch_icon),('/assets/app.js',javascript),('/assets/touchpad.js',touchpad),('/assets/keyboard.js',keyboard_script),('/assets/style.css',stylesheet),('/health',health),('/config',config),('/auth/status',auth_status),('/ws',websocket)]:
        app.router.add_get(path,handler)
    app.router.add_post('/auth/login',login)
    app.router.add_post('/auth/logout',logout)
    app.router.add_post('/signal/poll/join',poll_join)
    app.router.add_post('/signal/poll/read',poll_read)
    app.router.add_post('/signal/poll/send',poll_send)
    app.router.add_post('/signal/poll/leave',poll_leave)
    return app

if __name__=='__main__':
    logging.basicConfig(level=logging.INFO,format='%(levelname)s %(name)s: %(message)s')
    web.run_app(make_app(),host=os.getenv('HOST','127.0.0.1'),port=int(os.getenv('PORT','8080')),access_log=None)

