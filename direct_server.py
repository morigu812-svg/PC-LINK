"""Optional direct HTTPS transport. No relay, STUN, external requests or router changes."""
import asyncio
import ipaddress
import json
import platform
import re
import secrets
import ssl
import time
from datetime import datetime, timezone
from pathlib import Path
from aiohttp import web
from cryptography import x509
from cryptography.x509.oid import ExtensionOID

ROOT=Path(__file__).resolve().parent
VERSION='0.6.3'
COOKIE='pc_link_direct'
LEASE=15
SESSION_MAX=1800

def domain_name(value):
    if not isinstance(value,str):
        raise ValueError('ドメイン名を指定してください。')
    value=value.strip().lower()
    if value.startswith('https://'):
        value=value[8:]
    value=value.rstrip('/')
    try:
        ipaddress.ip_address(value)
    except ValueError:
        pass
    else:
        raise ValueError('IPアドレスのURLは使用できません。')
    if len(value)>253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}',value):
        raise ValueError('公開ドメイン名のみ指定してください（ポート・パス不可）。')
    if value.endswith(('.local','.localhost','.internal','.invalid','.test','.example')):
        raise ValueError('外部から到達できる、管理権限のあるドメインが必要です。')
    return value

def tls_context(domain, cert_path, key_path):
    domain=domain_name(domain)
    cert=x509.load_pem_x509_certificate(Path(cert_path).read_bytes())
    try:
        names=cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_ALTERNATIVE_NAME).value.get_values_for_type(x509.DNSName)
    except x509.ExtensionNotFound:
        names=[]
    def matches(name):
        name=name.lower()
        return name==domain or (name.startswith('*.') and domain.count('.')==name.count('.') and domain.endswith(name[1:]))
    if not any(matches(name) for name in names):
        raise ValueError('証明書に指定ドメインが含まれていません。')
    now=datetime.now(timezone.utc)
    if not cert.not_valid_before_utc<=now<cert.not_valid_after_utc:
        raise ValueError('HTTPS証明書の有効期限を確認してください。')
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert_path,key_path)
    return context

def error(code,status=400):
    return web.json_response({'ok':False,'code':code},status=status)

class Session:
    def __init__(self,token,capture,control):
        self.token=token
        self.id=secrets.token_urlsafe(32)
        self.capture=capture
        self.control=control
        self.last=time.monotonic()
        self.created=self.last
        self.seq=0
        self.frame_busy=False
        self.audio_busy=False
        self.audio=None
        self.audio_state='off'
        self.closed=False
    def valid(self):
        now=time.monotonic()
        return not self.closed and now-self.last<LEASE and now-self.created<SESSION_MAX
    def stop(self):
        if self.closed:return
        self.closed=True
        self.control.stop()
        self.capture.stop()
        if self.audio is not None:self.audio.stop()
        self.audio=None

class DirectState:
    def __init__(self,password,capture_factory,control_factory,audio_factory,notify):
        if not isinstance(password,str) or not 24<=len(password)<=128 or not password.isascii() or not password.isprintable():
            raise ValueError('24文字以上の強い半角パスワードが必要です。')
        self.password=password
        self.capture_factory=capture_factory
        self.control_factory=control_factory
        self.audio_factory=audio_factory
        self.notify=notify
        self.tokens={}
        self.failures=[]
        self.session=None
        self.lock=asyncio.Lock()
        self.closing=False
    def auth(self,request):
        token=request.cookies.get(COOKIE,'')
        if self.tokens.get(token,0)>time.monotonic():
            return token
        return None
    def finish(self):
        current,self.session=self.session,None
        if current is not None:
            current.stop()
            if not self.closing:self.notify('waiting','直接HTTPS接続を待機中')
    def active(self,request):
        current=self.session
        if current is None:return None
        if not current.valid() or self.tokens.get(current.token,0)<=time.monotonic():
            self.finish()
            return None
        if self.auth(request)!=current.token or request.headers.get('X-PC-Link-Session')!=current.id:return None
        return current

def make_direct_app(domain,password,*,capture_factory,control_factory,audio_factory=None,notify=lambda *args:None,testing=False):
    domain=domain_name(domain)
    state=DirectState(password,capture_factory,control_factory,audio_factory,notify)
    @web.middleware
    async def security(request,handler):
        if not testing and (not request.secure or request.host.lower() not in (domain,domain+':443')):
            return error('HTTPS_HOST_REQUIRED',403)
        if request.method=='POST' and (request.headers.get('Origin')!='https://'+domain or request.headers.get('X-PC-Link')!='1'):
            return error('ORIGIN',403)
        response=await handler(request)
        response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
          'Referrer-Policy':'no-referrer','X-Frame-Options':'DENY','Strict-Transport-Security':'max-age=31536000',
          'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; media-src 'self' blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"})
        return response
    app=web.Application(middlewares=[security],client_max_size=16384)
    async def status(request):
        return web.json_response({'authenticated':bool(state.auth(request)),'version':VERSION,'direct':True,'audio':audio_factory is not None})
    async def login(request):
        now=time.monotonic()
        state.failures=[t for t in state.failures if now-t<60]
        if len(state.failures)>=8:return error('RATE_LIMIT',429)
        try:data=await request.json()
        except (ValueError,TypeError):return error('BAD_JSON')
        pw=data.get('password') if isinstance(data,dict) else None
        if not isinstance(pw,str) or len(pw)>128 or not pw.isascii() or not secrets.compare_digest(pw,password):
            state.failures.append(now)
            return error('AUTH_REQUIRED',401)
        state.tokens={t:v for t,v in state.tokens.items() if v>now}
        if len(state.tokens)>=8:return error('BUSY',429)
        token=secrets.token_urlsafe(32)
        state.tokens[token]=now+12*3600
        response=web.json_response({'ok':True})
        response.set_cookie(COOKIE,token,secure=True,httponly=True,samesite='Strict',path='/',max_age=12*3600)
        return response
    async def logout(request):
        token=state.auth(request)
        if state.session and state.session.token==token:state.finish()
        state.tokens.pop(token,None)
        r=web.json_response({'ok':True});r.del_cookie(COOKIE,path='/');return r
    async def start(request):
        token=state.auth(request)
        if not token:return error('AUTH_REQUIRED',401)
        async with state.lock:
            if state.closing or state.auth(request)!=token:return error('SESSION_ENDED',410)
            if state.session:
                if state.session.valid():return error('BUSY',409)
                state.finish()
            capture=capture_factory()
            try:
                await capture.prepare()
                if state.closing or state.auth(request)!=token:raise RuntimeError('stopped')
                control=control_factory(capture.monitor)
            except asyncio.CancelledError:
                capture.stop();raise
            except Exception:
                capture.stop();return error('CAPTURE',503)
            current=Session(token,capture,control)
            state.session=current
            notify('sharing','本人認証済み端末に画面を共有中')
            return web.json_response({'ok':True,'id':current.id,'cursor':control.cursor_snapshot(),'audio':audio_factory is not None,'keyboardExtended':True,'platform':platform.system()})
    async def stop(request):
        current=state.active(request)
        if not current:return error('SESSION_ENDED',410)
        state.finish()
        return web.json_response({'ok':True})
    async def frame(request):
        current=state.active(request)
        if not current:return error('SESSION_ENDED',410)
        if current.frame_busy:return error('FRAME_BUSY',409)
        current.frame_busy=True
        try:
            data=await current.capture.jpeg()
            if state.session is not current or not current.valid():return error('SESSION_ENDED',410)
            current.last=time.monotonic()
            return web.Response(body=data,content_type='image/jpeg')
        except asyncio.CancelledError:raise
        except Exception:
            if state.session is current:state.finish()
            return error('CAPTURE',503)
        finally:current.frame_busy=False
    async def control(request):
        current=state.active(request)
        if not current:return error('SESSION_ENDED',410)
        try:data=await request.json()
        except (ValueError,TypeError):return error('BAD_JSON')
        if not isinstance(data,dict):return error('BAD_JSON')
        if state.active(request) is not current:return error('SESSION_ENDED',410)
        seq=data.get('seq');items=data.get('items')
        if type(seq) is not int or not current.seq<seq<2**53 or not isinstance(items,list) or not 1<=len(items)<=16:
            return error('BAD_SEQUENCE',409)
        if any(not isinstance(item,dict) for item in items):return error('BAD_INPUT')
        current.seq=seq;current.last=time.monotonic()
        results=[]
        for item in items:
            kind=item.get('type')
            if kind=='quality':
                results.append('ok' if current.capture.set_profile(item.get('profile')) else 'invalid')
            elif kind=='fps':
                results.append('ok' if current.capture.set_fps(item.get('value')) else 'invalid')
            elif kind=='audio':
                enabled=item.get('enabled')
                if type(enabled) is not bool or audio_factory is None:
                    results.append('invalid')
                elif enabled:
                    if current.audio is None:
                        def audio_state(value):current.audio_state=value
                        current.audio=audio_factory(on_state=audio_state)
                    current.audio.set_enabled(True);current.audio_state='starting';results.append('ok')
                else:
                    if current.audio:current.audio.stop()
                    current.audio=None;current.audio_state='off';results.append('ok')
            elif kind=='ping':
                results.append('ok')
            elif kind in ('move','click','down','up','release','scroll','key','text'):
                results.append(current.control.handle(json.dumps(item)))
            else:results.append('invalid')
        return web.json_response({'ok':True,'seq':seq,'results':results,'cursor':current.control.cursor_snapshot(),'audioState':current.audio_state})
    async def audio(request):
        current=state.active(request)
        if not current:return error('SESSION_ENDED',410)
        track=current.audio
        if track is None:return error('AUDIO_OFF',409)
        if current.audio_busy:return error('AUDIO_BUSY',409)
        current.audio_busy=True
        try:
            parts=[]
            for _ in range(5):
                pcm=await track.recv()
                if current.audio is not track or state.session is not current:return error('AUDIO_OFF',409)
                parts.append(pcm.to_ndarray().astype('<i2',copy=False).tobytes())
            if current.audio_state=='error':return error('AUDIO_ERROR',503)
            return web.Response(body=b''.join(parts),content_type='application/octet-stream')
        except asyncio.CancelledError:raise
        except Exception:return error('AUDIO_ERROR',503)
        finally:current.audio_busy=False
    async def janitor(app):
        async def watch():
            while True:
                await asyncio.sleep(.25)
                current=state.session
                if current:
                    if not current.valid() or state.tokens.get(current.token,0)<=time.monotonic():state.finish()
                    else:current.control.check_drag()
        task=asyncio.create_task(watch())
        try:yield
        finally:
            task.cancel();await asyncio.gather(task,return_exceptions=True)
            state.finish()
    async def shutdown(app):
        state.closing=True
        state.finish()
    app.cleanup_ctx.append(janitor)
    app.on_shutdown.append(shutdown)
    for path,name in [('/','direct.html'),('/apple-touch-icon.png','apple-touch-icon.png'),('/assets/direct.js','direct.js'),('/assets/touchpad.js','touchpad.js'),('/assets/keyboard.js','keyboard.js'),('/assets/style.css','style.css')]:
        async def asset(request,name=name):return web.FileResponse(ROOT/'web'/name)
        app.router.add_get(path,asset)
    for path,handler in [('/auth/status',status),('/direct/frame',frame),('/direct/audio',audio)]:app.router.add_get(path,handler)
    for path,handler in [('/auth/login',login),('/auth/logout',logout),('/direct/start',start),('/direct/stop',stop),('/direct/control',control)]:app.router.add_post(path,handler)
    return app

async def serve(domain,cert,key,password,cancel,notify):
    # Imports are deferred so auth and lifecycle tests need no physical desktop.
    from direct_capture import DirectCapture
    from host import Control
    from system_audio import SystemAudioTrack,supported
    domain=domain_name(domain)
    tls=tls_context(domain,cert,key)
    app=make_direct_app(domain,password,capture_factory=DirectCapture,control_factory=Control,
        audio_factory=SystemAudioTrack if supported() else None,notify=notify)
    runner=web.AppRunner(app,access_log=None,shutdown_timeout=2)
    await runner.setup()
    try:
        # Explicitly no UPnP, reverse tunnel, or cloud fallback.
        site=web.TCPSite(runner,host=None,port=443,ssl_context=tls)
        await site.start()
        notify('waiting','HTTPS待機中: https://'+domain)
        while not cancel.is_set():await asyncio.sleep(.1)
    finally:await runner.cleanup()

