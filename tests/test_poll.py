import asyncio
import unittest
from aiohttp.test_utils import TestClient,TestServer
from server import make_app,COOKIE,POLL_LEASE

PASSWORD='poll-test-only-password-strong-12345'

class PollTests(unittest.IsolatedAsyncioTestCase):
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
        return r.cookies[COOKIE].value
    async def host(self):
        ws=await self.client.ws_connect('/ws')
        await ws.send_json({'type':'host','password':PASSWORD})
        self.assertEqual((await ws.receive_json(timeout=4))['type'],'registered')
        return ws
    async def post(self,path,token,body,origin=None):
        r=await self.client.post('/signal/poll/'+path,headers={'Origin':origin or self.origin,'Cookie':f'{COOKIE}={token}'},json=body)
        return r.status,await r.json()
    async def pair(self):
        token=await self.login()
        h=await self.host()
        status,data=await self.post('join',token,{})
        self.assertEqual(status,200)
        self.assertEqual((await h.receive_json(timeout=4))['type'],'approved')
        return h,token,data['id']
    async def test_mixed_transport_exchange(self):
        h,t,key=await self.pair()
        status,first=await self.post('read',t,{'id':key,'ack':0})
        self.assertEqual(status,200)
        self.assertEqual(first['messages'],[{'seq':1,'message':{'type':'approved'}}])
        status,replayed=await self.post('read',t,{'id':key,'ack':0})
        self.assertEqual(replayed,first)
        status,_=await self.post('send',t,{'id':key,'type':'offer','sdp':'test-offer'})
        self.assertEqual(status,200)
        self.assertEqual((await h.receive_json(timeout=4))['sdp'],'test-offer')
        await h.send_json({'type':'answer','sdp':'test-answer'})
        status,answer=await self.post('read',t,{'id':key,'ack':1})
        self.assertEqual(answer['messages'],[{'seq':2,'message':{'type':'answer','sdp':'test-answer'}}])
        status,_=await self.post('leave',t,{'id':key})
        self.assertEqual(status,200)
        self.assertEqual((await h.receive_json(timeout=4))['type'],'ended')
        self.assertIsNone(self.state.room)
        self.assertNotIn(key,self.state.pollers)
    async def test_auth_and_origin(self):
        h=await self.host()
        status,data=await self.post('join','fake',{})
        self.assertEqual(status,401)
        self.assertEqual(data['code'],'AUTH_REQUIRED')
        token=await self.login()
        r=await self.client.post('/signal/poll/join',headers={'Origin':'https://example.invalid','Cookie':f'{COOKIE}={token}'},json={})
        self.assertEqual(r.status,403)
        self.assertEqual(self.state.room.phase,'waiting')
    async def test_offline(self):
        status,data=await self.post('join',await self.login(),{})
        self.assertEqual(status,409)
        self.assertEqual(data['code'],'HOST_OFFLINE')
    async def test_one_viewer_across_transports(self):
        h,t,key=await self.pair()
        status,data=await self.post('join',t,{})
        self.assertEqual(status,409)
        self.assertEqual(data['code'],'HOST_BUSY')
        v=await self.client.ws_connect('/ws',headers={'Origin':self.origin,'Cookie':f'{COOKIE}={t}'})
        await v.send_json({'type':'join'})
        self.assertEqual((await v.receive_json(timeout=4))['code'],'HOST_BUSY')
    async def test_session_id_bound_to_cookie(self):
        h,t,key=await self.pair()
        another=await self.login()
        status,data=await self.post('read',another,{'id':key,'ack':0})
        self.assertEqual(status,410)
        self.assertEqual(data['code'],'SESSION_ENDED')
        status,_=await self.post('send',another,{'id':key,'type':'offer','sdp':'bad'})
        self.assertEqual(status,410)
        self.assertEqual(self.state.room.phase,'approved')
    async def test_invalid_ack_and_signal(self):
        h,t,key=await self.pair()
        status,_=await self.post('read',t,{'id':key,'ack':999})
        self.assertEqual(status,400)
        status,_=await self.post('send',t,{'id':key,'type':'answer','sdp':'bad'})
        self.assertEqual(status,400)
        self.assertEqual(self.state.room.phase,'approved')
    async def test_lease_expires(self):
        h,t,key=await self.pair()
        self.state.pollers[key].last_seen-=POLL_LEASE+1
        self.assertEqual((await h.receive_json(timeout=5))['type'],'ended')
        self.assertIsNone(self.state.room)
        self.assertNotIn(key,self.state.pollers)
    async def test_host_disconnect_delivered(self):
        h,t,key=await self.pair()
        await self.post('read',t,{'id':key,'ack':0})
        await h.close()
        status,data=await self.post('read',t,{'id':key,'ack':1})
        self.assertEqual(status,200)
        self.assertEqual(data['messages'][0]['message']['type'],'ended')
    async def test_logout_ends_poll_session(self):
        h,t,key=await self.pair()
        r=await self.client.post('/auth/logout',headers={'Origin':self.origin,'Cookie':f'{COOKIE}={t}'},json={})
        self.assertEqual(r.status,200)
        self.assertEqual((await h.receive_json(timeout=4))['type'],'ended')
        status,_=await self.post('read',t,{'id':key,'ack':0})
        self.assertEqual(status,401)
