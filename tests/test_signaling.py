import unittest
from aiohttp.test_utils import TestClient,TestServer
from server import make_app,COOKIE,NEGOTIATION_TTL,expired

PASSWORD='test-only-password-strong-12345'
class PrivateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client=TestClient(TestServer(make_app(PASSWORD)))
        await self.client.start_server()
        self.origin=str(self.client.make_url('/')).rstrip('/')
        self.state=self.client.server.app['state']
    async def asyncTearDown(self):
        await self.client.close()
    async def login(self):
        r=await self.client.post('/auth/login',headers={'Origin':self.origin},json={'password':PASSWORD})
        self.assertEqual(r.status,200)
        self.assertIn('HttpOnly',r.headers['Set-Cookie'])
        self.assertIn('SameSite=Strict',r.headers['Set-Cookie'])
        return r.cookies[COOKIE].value
    async def host(self):
        h=await self.client.ws_connect('/ws')
        await h.send_json({'type':'host','password':PASSWORD})
        self.assertEqual((await h.receive_json(timeout=4))['type'],'registered')
        return h
    async def viewer(self,token):
        v=await self.client.ws_connect('/ws',headers={'Origin':self.origin,'Cookie':f'{COOKIE}={token}'})
        await v.send_json({'type':'join'})
        return v
    async def pair(self):
        token=await self.login()
        h=await self.host()
        v=await self.viewer(token)
        self.assertEqual((await h.receive_json(timeout=4))['type'],'approved')
        self.assertEqual((await v.receive_json(timeout=4))['type'],'approved')
        return h,v,token
    async def test_assets(self):
        self.assertEqual(await (await self.client.get('/health')).json(),{'ok':True})
        for path in ('/','/assets/app.js','/assets/touchpad.js','/assets/keyboard.js','/assets/style.css','/auth/status'):
            r=await self.client.get(path)
            self.assertEqual(r.status,200)
            self.assertIn('no-store',r.headers['Cache-Control'])
        self.assertEqual((await self.client.get('/assets/unknown')).status,404)
    async def test_auth_required(self):
        self.assertEqual((await self.client.get('/config')).status,401)
        h=await self.host()
        v=await self.viewer('fake')
        self.assertEqual((await v.receive_json(timeout=4))['code'],'AUTH_REQUIRED')
        self.assertEqual(self.state.room.phase,'waiting')
    async def test_bad_password_and_rate_limit(self):
        for _ in range(8):
            r=await self.client.post('/auth/login',headers={'Origin':self.origin},json={'password':'bad'})
            self.assertEqual(r.status,401)
        r=await self.client.post('/auth/login',headers={'Origin':self.origin},json={'password':'bad'})
        self.assertEqual(r.status,429)
    async def test_cross_origin(self):
        r=await self.client.post('/auth/login',headers={'Origin':'https://example.invalid'},json={'password':PASSWORD})
        self.assertEqual(r.status,403)
    async def test_host_auth(self):
        h=await self.client.ws_connect('/ws')
        await h.send_json({'type':'host'})
        self.assertEqual((await h.receive_json(timeout=4))['code'],'UPDATE_REQUIRED')
        self.assertIsNone(self.state.room)
    async def test_incorrect_host_password(self):
        h=await self.client.ws_connect('/ws')
        await h.send_json({'type':'host','password':'incorrect'})
        self.assertEqual((await h.receive_json(timeout=4))['code'],'AUTH_REQUIRED')
        self.assertIsNone(self.state.room)
    async def test_waiting_never_expires(self):
        h=await self.host()
        self.assertFalse(expired(self.state.room))
    async def test_authenticated_status(self):
        r=await self.client.get('/auth/status')
        self.assertFalse((await r.json())['authenticated'])
        token=await self.login()
        h=await self.host()
        r=await self.client.get('/auth/status',headers={'Cookie':f'{COOKIE}={token}'})
        data=await r.json()
        self.assertTrue(data['authenticated'])
        self.assertTrue(data['hostWaiting'])
        self.assertEqual(data['version'],'0.6.6')
    async def test_offline(self):
        v=await self.viewer(await self.login())
        self.assertEqual((await v.receive_json(timeout=4))['code'],'HOST_OFFLINE')
    async def test_reconnect(self):
        h,v,token=await self.pair()
        await v.send_json({'type':'offer','sdp':'offer'})
        self.assertEqual((await h.receive_json(timeout=4))['sdp'],'offer')
        await h.send_json({'type':'answer','sdp':'answer'})
        self.assertEqual((await v.receive_json(timeout=4))['sdp'],'answer')
        await v.send_json({'type':'leave'})
        self.assertEqual((await h.receive_json(timeout=4))['type'],'ended')
        self.assertIsNone(self.state.room)
        h2=await self.host()
        v2=await self.viewer(token)
        self.assertEqual((await h2.receive_json(timeout=4))['type'],'approved')
        self.assertEqual((await v2.receive_json(timeout=4))['type'],'approved')
    async def test_abrupt_disconnect(self):
        h,v,_=await self.pair()
        await v.close()
        self.assertEqual((await h.receive_json(timeout=6))['type'],'ended')
        self.assertIsNone(self.state.room)
    async def test_second_viewer(self):
        h,v,token=await self.pair()
        other=await self.viewer(token)
        self.assertEqual((await other.receive_json(timeout=4))['code'],'HOST_BUSY')
    async def test_second_host(self):
        h=await self.host()
        other=await self.client.ws_connect('/ws')
        await other.send_json({'type':'host','password':PASSWORD})
        self.assertEqual((await other.receive_json(timeout=4))['code'],'HOST_BUSY')
    async def test_expired_negotiation(self):
        h,v,_=await self.pair()
        self.state.room.started-=NEGOTIATION_TTL+1
        await v.send_json({'type':'offer','sdp':'late'})
        self.assertEqual((await h.receive_json(timeout=4))['type'],'ended')
    async def test_logout(self):
        h,v,token=await self.pair()
        r=await self.client.post('/auth/logout',headers={'Origin':self.origin,'Cookie':f'{COOKIE}={token}'},json={})
        self.assertEqual(r.status,200)
        self.assertFalse(self.state.valid(token))
        self.assertEqual((await h.receive_json(timeout=4))['type'],'ended')
    async def test_malformed(self):
        h,v,_=await self.pair()
        await v.send_str('{bad json')
        self.assertEqual((await h.receive_json(timeout=4))['type'],'ended')
    async def test_probe(self):
        self.assertEqual((await self.client.get('/ws')).status,426)
        ws=await self.client.ws_connect('/ws')
        await ws.send_json({'type':'probe'})
        self.assertEqual(await ws.receive_json(timeout=4),{'type':'ready'})
    async def test_unconfigured_fails_closed(self):
        async with TestClient(TestServer(make_app(''))) as c:
            ws=await c.ws_connect('/ws')
            await ws.send_json({'type':'host','password':PASSWORD})
            self.assertEqual((await ws.receive_json(timeout=4))['code'],'NOT_CONFIGURED')
