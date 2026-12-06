import asyncio
import unittest
from unittest.mock import MagicMock
from aiohttp.test_utils import TestClient, TestServer
from direct_server import make_direct_app, domain_name, COOKIE, LEASE

DOMAIN='pc-link.example.com'
PASSWORD='direct-test-only-strong-password'
ORIGIN='https://'+DOMAIN

class FakeCapture:
    def __init__(self):
        self.monitor={'left':0,'top':0,'width':100,'height':100}
        self.closed=False
    async def prepare(self):pass
    async def jpeg(self):return b'fake-jpeg'
    def set_profile(self,profile):return profile in ('smooth','balanced','detail')
    def stop(self):self.closed=True

class DomainTests(unittest.TestCase):
    def test_domain_only(self):
        self.assertEqual(domain_name('https://PC-Link.Example.com/'),DOMAIN)
        for value in ('192.0.2.5','https://192.0.2.5','https://pc-link.example.com:443','http://pc-link.example.com','pc-link.example.com/path','pc-link.example.com?x=1','user@pc-link.example.com','localhost','[::1]','device.local','1.2.3.4'):
            with self.subTest(value=value),self.assertRaises(ValueError):domain_name(value)

class DirectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.capture=MagicMock(side_effect=FakeCapture)
        self.control=MagicMock()
        self.control.return_value.handle.return_value='ok'
        self.control.return_value.cursor_snapshot.return_value={'x':.5,'y':.5}
        self.client=TestClient(TestServer(make_direct_app(DOMAIN,PASSWORD,capture_factory=self.capture,control_factory=self.control,testing=True)))
        await self.client.start_server()
        self.h={'Origin':ORIGIN,'X-PC-Link':'1'}
    async def asyncTearDown(self):await self.client.close()
    async def login(self):
        r=await self.client.post('/auth/login',headers=self.h,json={'password':PASSWORD})
        self.assertEqual(r.status,200)
        self.assertIn('Secure',r.headers['Set-Cookie'])
        self.assertIn('HttpOnly',r.headers['Set-Cookie'])
        return {**self.h,'Cookie':COOKIE+'='+r.cookies[COOKIE].value}
    async def start(self):
        headers=await self.login()
        r=await self.client.post('/direct/start',headers=headers,json={})
        self.assertEqual(r.status,200)
        data=await r.json()
        self.assertIs(data['keyboardExtended'],True)
        self.assertIn('platform',data)
        return {**headers,'X-PC-Link-Session':data['id']}
    async def test_unauthorized_cannot_capture_or_control(self):
        self.assertEqual((await self.client.post('/direct/start',headers=self.h,json={})).status,401)
        self.assertEqual((await self.client.get('/direct/frame')).status,410)
        self.assertEqual((await self.client.post('/direct/control',headers=self.h,json={})).status,410)
        self.capture.assert_not_called()
        self.control.assert_not_called()
    async def test_origin_and_csrf_required(self):
        for headers in ({'Origin':ORIGIN},{'Origin':'https://other.example.com','X-PC-Link':'1'}):
            self.assertEqual((await self.client.post('/auth/login',headers=headers,json={'password':PASSWORD})).status,403)
    async def test_session_bound_and_no_duplicate_command(self):
        headers=await self.start()
        self.assertEqual((await self.client.get('/direct/frame',headers=headers)).status,200)
        payload={'seq':1,'items':[{'type':'click','button':'left','x':.5,'y':.5}]}
        r=await self.client.post('/direct/control',headers=headers,json=payload)
        self.assertEqual(r.status,200)
        self.assertEqual((await r.json())['results'],['ok'])
        r=await self.client.post('/direct/control',headers=headers,json=payload)
        self.assertEqual(r.status,409)
        self.control.return_value.handle.assert_called_once()
        other=await self.login()
        other['X-PC-Link-Session']=headers['X-PC-Link-Session']
        self.assertEqual((await self.client.get('/direct/frame',headers=other)).status,410)
        self.assertEqual((await self.client.post('/direct/stop',headers=other,json={})).status,410)
        self.assertEqual((await self.client.post('/direct/stop',headers=headers,json={})).status,200)
        self.control.return_value.stop.assert_called_once()
        self.assertEqual((await self.client.get('/direct/frame',headers=headers)).status,410)
    async def test_no_parallel_viewer_and_old_session_rejected(self):
        first=await self.start()
        self.assertEqual((await self.client.post('/direct/start',headers=first,json={})).status,409)
        await self.client.post('/direct/stop',headers=first,json={})
        second=await self.start()
        self.assertNotEqual(first['X-PC-Link-Session'],second['X-PC-Link-Session'])
        self.assertEqual((await self.client.get('/direct/frame',headers=first)).status,410)
        self.assertEqual((await self.client.get('/direct/frame',headers=second)).status,200)
    async def test_login_rate_limit(self):
        for _ in range(8):
            self.assertEqual((await self.client.post('/auth/login',headers=self.h,json={'password':'wrong'})).status,401)
        self.assertEqual((await self.client.post('/auth/login',headers=self.h,json={'password':PASSWORD})).status,429)
    async def test_logout_stops_sharing(self):
        headers=await self.start()
        self.assertEqual((await self.client.post('/auth/logout',headers=headers,json={})).status,200)
        self.control.return_value.stop.assert_called_once()
        self.assertEqual((await self.client.get('/direct/frame',headers=headers)).status,410)
    async def test_production_refuses_plain_http(self):
        async with TestClient(TestServer(make_direct_app(DOMAIN,PASSWORD,capture_factory=self.capture,control_factory=self.control))) as c:
            self.assertEqual((await c.get('/')).status,403)
