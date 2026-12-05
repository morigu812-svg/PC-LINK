"""Single-process signaling server; no media or input relay."""
import asyncio
import json
import logging
import os
import secrets
import time
from pathlib import Path
from aiohttp import web, WSMsgType

ROOT = Path(__file__).resolve().parent
PAIR_TTL = 300
APPROVAL_TTL = 45
SESSION_TTL = 1800
NEGOTIATION_TTL = 65
MAX_ROOMS = 100
MAX_CLIENTS = 300
STUN = 'stun:stun.l.google.com:19302'
LOG = logging.getLogger('pc_link.signaling')

class Room:
    def __init__(self, host):
        self.host = host
        self.viewer = None
        self.created = time.monotonic()
        self.requested = None
        self.approved = None
        self.challenge = None
        self.phase = 'waiting'
        self.lock = asyncio.Lock()

async def send(ws, **data):
    if ws and not ws.closed:
        try:
            await ws.send_json(data)
        except (ConnectionError, RuntimeError):
            pass

async def end_room(app, code, reason):
    room = app['rooms'].pop(code, None)
    if room:
        await asyncio.gather(*(send(w, type='ended', reason=reason) for w in (room.host, room.viewer)))
        await asyncio.gather(*(w.close() for w in (room.host, room.viewer) if w and not w.closed), return_exceptions=True)

def expired(room, now=None):
    now = time.monotonic() if now is None else now
    if room.phase == 'waiting':
        return now - room.created >= PAIR_TTL
    if room.phase == 'pending':
        return now - room.requested >= APPROVAL_TTL
    if room.approved is not None:
        limit = NEGOTIATION_TTL if room.phase in ('approved','offered') else SESSION_TTL
        return now - room.approved >= limit
    return True

async def janitor(app):
    while True:
        await asyncio.sleep(2)
        now = time.monotonic()
        for code, room in list(app['rooms'].items()):
            if expired(room, now):
                await end_room(app, code, '接続期限が切れました。')

async def lifecycle(app):
    task = asyncio.create_task(janitor(app))
    yield
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    for code in list(app['rooms']):
        await end_room(app, code, 'サーバーが停止しました。')

async def websocket(request):
    app = request.app
    if app['clients'] >= MAX_CLIENTS:
        raise web.HTTPServiceUnavailable()
    origin = request.headers.get('Origin')
    allowed_origins = {f'https://{request.host}', f'http://{request.host}'}
    public_url = os.getenv('RENDER_EXTERNAL_URL', '').rstrip('/')
    if public_url.startswith('https://'):
        allowed_origins.add(public_url)
    if origin and origin not in allowed_origins:
        LOG.warning('WebSocket rejected: origin mismatch')
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(heartbeat=15, max_msg_size=131072)
    if not ws.can_prepare(request).ok:
        LOG.warning('WebSocket upgrade missing or invalid; upgrade=%s connection=%s',
                    request.headers.get('Upgrade', '').lower() == 'websocket',
                    'upgrade' in request.headers.get('Connection', '').lower())
        return web.json_response({'ok': False, 'error': 'WEBSOCKET_UPGRADE_REQUIRED'}, status=426)
    app['clients'] += 1
    code = None
    role = None
    try:
        await ws.prepare(request)
        first = await ws.receive(timeout=15)
        if first.type != WSMsgType.TEXT:
            return ws
        data = json.loads(first.data)
        if not isinstance(data, dict):
            return ws
        if data.get('type') == 'probe':
            await send(ws, type='ready')
            return ws
        if data.get('type') == 'host':
            if len(app['rooms']) >= MAX_ROOMS:
                await send(ws, type='error', message='サーバーが混雑しています。')
                return ws
            code = secrets.token_hex(6).upper()
            while code in app['rooms']:
                code = secrets.token_hex(6).upper()
            app['rooms'][code] = Room(ws)
            role = 'host'
            LOG.info('Host registered via WebSocket')
            await send(ws, type='registered', code=code, expires=PAIR_TTL)
        elif data.get('type') == 'join':
            val = data.get('code')
            candidate = val.replace('-', '').strip().upper() if isinstance(val, str) else ''
            room = app['rooms'].get(candidate)
            if not room or room.phase != 'waiting' or expired(room):
                await send(ws, type='error', message='コードが無効、使用済み、または期限切れです。')
                return ws
            code = candidate
            role = 'viewer'
            LOG.info('Viewer requested host approval')
            room.viewer = ws
            room.challenge = f'{secrets.randbelow(1000000):06d}'
            room.requested = time.monotonic()
            room.phase = 'pending'
            await send(ws, type='pending', challenge=room.challenge)
            await send(room.host, type='request', challenge=room.challenge)
        else:
            return ws
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                break
            data = json.loads(msg.data)
            if not isinstance(data, dict):
                break
            room = app['rooms'].get(code)
            if not room:
                break
            kind = data.get('type')
            if kind == 'leave':
                break
            async with room.lock:
                if app['rooms'].get(code) is not room or expired(room):
                    break
                if kind == 'approve' and role == 'host' and room.phase == 'pending':
                    if time.monotonic()-room.requested > APPROVAL_TTL or data.get('challenge') != room.challenge:
                        break
                    room.approved = time.monotonic()
                    room.phase = 'approved'
                    await send(room.viewer, type='approved')
                    await send(room.host, type='approved')
                elif kind == 'decline' and role == 'host' and room.phase == 'pending':
                    await end_room(app, code, 'PC側で接続が拒否されました。')
                    break
                elif kind == 'offer' and role == 'viewer' and room.phase == 'approved':
                    sdp = data.get('sdp')
                    if not isinstance(sdp, str) or not 0 < len(sdp) <= 100000:
                        break
                    room.phase = 'offered'
                    await send(room.host, type='offer', sdp=sdp)
                elif kind == 'answer' and role == 'host' and room.phase == 'offered':
                    sdp = data.get('sdp')
                    if not isinstance(sdp, str) or not 0 < len(sdp) <= 100000:
                        break
                    room.phase = 'connected'
                    await send(room.viewer, type='answer', sdp=sdp)
                else:
                    break
    except (asyncio.TimeoutError, ValueError, TypeError, ConnectionError, RuntimeError):
        pass
    finally:
        try:
            if code and role:
                await end_room(app, code, '相手が切断しました。')
            if ws.prepared and not ws.closed:
                await ws.close()
        finally:
            app['clients'] -= 1
    return ws

async def page(request):
    return web.FileResponse(ROOT/'web'/'index.html')

async def javascript(request):
    return web.FileResponse(ROOT/'web'/'app.js')

async def stylesheet(request):
    return web.FileResponse(ROOT/'web'/'style.css')

async def health(request):
    return web.json_response({'ok': True})

async def config(request):
    return web.json_response({'iceServers': [{'urls': STUN}]})

@web.middleware
async def headers(request, handler):
    response = await handler(request)
    if not isinstance(response, web.WebSocketResponse):
        response.headers.update({'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
            'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY',
            'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' wss: ws:; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"})
    return response

def make_app():
    app = web.Application(middlewares=[headers], client_max_size=131072)
    app['rooms'] = {}
    app['clients'] = 0
    app.cleanup_ctx.append(lifecycle)
    app.router.add_get('/', page)
    app.router.add_get('/health', health)
    app.router.add_get('/config', config)
    app.router.add_get('/ws', websocket)
    app.router.add_get('/assets/app.js', javascript)
    app.router.add_get('/assets/style.css', stylesheet)
    return app

if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')
    web.run_app(make_app(), host=os.getenv('HOST', '127.0.0.1'), port=int(os.getenv('PORT', '8080')), access_log=None)
