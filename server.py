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
VERSION = '0.3.1'
COOKIE = 'pc_link_session'
COOKIE_TTL = 30 * 86400
SESSION_TTL = 1800
NEGOTIATION_TTL = 65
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
                await send(ws,type='error',code='AUTH_REQUIRED',message='本人認証が必要です。')
                return ws
            candidate=s.room
            if candidate is None:
                await send(ws,type='error',code='HOST_OFFLINE',message='PCアプリの待機を待っています。')
                return ws
            if candidate.phase!='waiting' or candidate.ended or candidate.host.closed:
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
            elif kind=='answer' and role=='host' and room.phase=='offered':
                sdp=data.get('sdp')
                if not isinstance(sdp,str) or not 0<len(sdp)<=100000:
                    break
                room.phase='connected'
                if not await send(room.viewer,type='answer',sdp=sdp):
                    break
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

async def page(request):
    return web.FileResponse(ROOT/'web'/'index.html')
async def javascript(request):
    return web.FileResponse(ROOT/'web'/'app.js')
async def stylesheet(request):
    return web.FileResponse(ROOT/'web'/'style.css')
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
    for path,handler in [('/',page),('/assets/app.js',javascript),('/assets/style.css',stylesheet),('/health',health),('/config',config),('/auth/status',auth_status),('/ws',websocket)]:
        app.router.add_get(path,handler)
    app.router.add_post('/auth/login',login)
    app.router.add_post('/auth/logout',logout)
    return app

if __name__=='__main__':
    logging.basicConfig(level=logging.INFO,format='%(levelname)s %(name)s: %(message)s')
    web.run_app(make_app(),host=os.getenv('HOST','127.0.0.1'),port=int(os.getenv('PORT','8080')),access_log=None)
