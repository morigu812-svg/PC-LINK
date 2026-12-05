import sys
import unittest
from pathlib import Path
from aiohttp.test_utils import TestClient, TestServer
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import make_app, PAIR_TTL, APPROVAL_TTL, NEGOTIATION_TTL

class SignalingTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = TestClient(TestServer(make_app()))
        await self.client.start_server()
    async def asyncTearDown(self):
        await self.client.close()
    async def create_pair(self):
        host = await self.client.ws_connect('/ws')
        await host.send_json({'type':'host'})
        registration = await host.receive_json(timeout=2)
        self.assertEqual(registration['type'],'registered')
        self.assertEqual(len(registration['code']),12)
        viewer = await self.client.ws_connect('/ws')
        await viewer.send_json({'type':'join','code':registration['code']})
        pending = await viewer.receive_json(timeout=2)
        request = await host.receive_json(timeout=2)
        self.assertEqual(pending['challenge'],request['challenge'])
        return host,viewer,registration['code'],pending['challenge']
    async def test_full_approved_exchange(self):
        host,viewer,code,challenge = await self.create_pair()
        await host.send_json({'type':'approve','challenge':challenge})
        self.assertEqual((await viewer.receive_json(timeout=2))['type'],'approved')
        self.assertEqual((await host.receive_json(timeout=2))['type'],'approved')
        await viewer.send_json({'type':'offer','sdp':'test-offer'})
        self.assertEqual((await host.receive_json(timeout=2))['sdp'],'test-offer')
        await host.send_json({'type':'answer','sdp':'test-answer'})
        self.assertEqual((await viewer.receive_json(timeout=2))['sdp'],'test-answer')
        duplicate = await self.client.ws_connect('/ws')
        await duplicate.send_json({'type':'join','code':code})
        self.assertEqual((await duplicate.receive_json(timeout=2))['type'],'error')
        await duplicate.close()
        await viewer.send_json({'type':'leave'})
        self.assertEqual((await host.receive_json(timeout=2))['type'],'ended')
    async def test_offer_before_approval(self):
        host,viewer,_,_ = await self.create_pair()
        await viewer.send_json({'type':'offer','sdp':'not allowed'})
        self.assertEqual((await host.receive_json(timeout=2))['type'],'ended')
    async def test_incorrect_challenge(self):
        host,viewer,_,challenge = await self.create_pair()
        await host.send_json({'type':'approve','challenge': '000000' if challenge!='000000' else '111111'})
        self.assertEqual((await viewer.receive_json(timeout=2))['type'],'ended')
    async def test_decline(self):
        host,viewer,_,_ = await self.create_pair()
        await host.send_json({'type':'decline'})
        self.assertEqual((await viewer.receive_json(timeout=2))['type'],'ended')
    async def test_viewer_cannot_approve(self):
        host,viewer,_,challenge = await self.create_pair()
        await viewer.send_json({'type':'approve','challenge':challenge})
        self.assertEqual((await host.receive_json(timeout=2))['type'],'ended')
    async def test_health_and_assets(self):
        self.assertEqual(await (await self.client.get('/health')).json(),{'ok':True})
        for path in ('/','/assets/app.js','/assets/style.css','/config'):
            r=await self.client.get(path)
            self.assertEqual(r.status,200)
            self.assertIn('no-store',r.headers['Cache-Control'])
    async def test_plain_http_to_websocket_is_not_server_error(self):
        r = await self.client.get('/ws')
        self.assertEqual(r.status,426)
        self.assertEqual((await r.json())['error'],'WEBSOCKET_UPGRADE_REQUIRED')
        self.assertEqual(self.client.server.app['clients'],0)
    async def test_websocket_probe_creates_no_room(self):
        viewer = await self.client.ws_connect('/ws')
        await viewer.send_json({'type':'probe'})
        self.assertEqual(await viewer.receive_json(timeout=2),{'type':'ready'})
        await viewer.close()
        self.assertEqual(len(self.client.server.app['rooms']),0)
    async def test_same_origin_websocket(self):
        origin = str(self.client.make_url('/')).rstrip('/')
        viewer = await self.client.ws_connect('/ws',headers={'Origin':origin})
        await viewer.send_json({'type':'probe'})
        self.assertEqual((await viewer.receive_json(timeout=2))['type'],'ready')
        await viewer.close()
    async def test_expired_pair_code(self):
        host = await self.client.ws_connect('/ws')
        await host.send_json({'type':'host'})
        code = (await host.receive_json(timeout=2))['code']
        self.client.server.app['rooms'][code].created -= PAIR_TTL + 1
        viewer = await self.client.ws_connect('/ws')
        await viewer.send_json({'type':'join','code':code})
        self.assertEqual((await viewer.receive_json(timeout=2))['type'],'error')
        await host.close()
    async def test_expired_approval(self):
        host,viewer,code,challenge = await self.create_pair()
        self.client.server.app['rooms'][code].requested -= APPROVAL_TTL + 1
        await host.send_json({'type':'approve','challenge':challenge})
        self.assertEqual((await viewer.receive_json(timeout=2))['type'],'ended')
    async def test_expired_negotiation(self):
        host,viewer,code,challenge = await self.create_pair()
        await host.send_json({'type':'approve','challenge':challenge})
        self.assertEqual((await viewer.receive_json(timeout=2))['type'],'approved')
        self.assertEqual((await host.receive_json(timeout=2))['type'],'approved')
        self.client.server.app['rooms'][code].approved -= NEGOTIATION_TTL + 1
        await viewer.send_json({'type':'offer','sdp':'late-offer'})
        self.assertEqual((await host.receive_json(timeout=2))['type'],'ended')
    async def test_disconnect_while_waiting_for_approval(self):
        host,viewer,_,_ = await self.create_pair()
        await viewer.close()
        self.assertEqual((await host.receive_json(timeout=2))['type'],'ended')
    async def test_bad_json_closes_session(self):
        host,viewer,_,_ = await self.create_pair()
        await viewer.send_str('{bad json')
        self.assertEqual((await host.receive_json(timeout=2))['type'],'ended')
    async def test_assets_are_allowlisted(self):
        for path in ('/assets/index.html','/assets/../server.py','/assets/unknown'):
            self.assertEqual((await self.client.get(path)).status,404)
    async def test_unknown_code(self):
        viewer=await self.client.ws_connect('/ws')
        await viewer.send_json({'type':'join','code':'000000000000'})
        self.assertEqual((await viewer.receive_json(timeout=2))['type'],'error')
    async def test_cross_origin_denied(self):
        with self.assertRaises(Exception):
            await self.client.ws_connect('/ws',headers={'Origin':'https://example.invalid'})

if __name__ == '__main__':
    unittest.main()
