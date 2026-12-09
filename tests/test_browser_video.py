import unittest
from aiohttp import ClientSession, WSServerHandshakeError
from browser_video import BrowserVideo, valid_candidate

ID = 'a1234567-1234-1234-1234-123456789012'
SDP = 'v=0\r\ns=-\r\n'

class BrowserVideoTests(unittest.IsolatedAsyncioTestCase):
    async def test_loopback_authorization_and_signaling(self):
        messages, pauses, events = [], [], []
        relay = BrowserVideo(lambda d: (messages.append(d) or True), pauses.append, lambda k,v: events.append((k,v)))
        await relay.start()
        try:
            async with ClientSession() as client:
                async with client.get(relay.url) as r:
                    self.assertEqual(r.status, 403)
                relay.viewer_message({'type':'screenroom-hello'})
                async with client.get(relay.url) as r:
                    self.assertEqual(r.status, 200)
                    self.assertIn('Screenroom',await r.text())
                with self.assertRaises(WSServerHandshakeError):
                    await client.ws_connect(relay.url+'ws',origin='https://invalid.example')
                async with client.ws_connect(relay.url+'ws',origin=relay.origin) as ws:
                    await ws.send_json({'type':'offer','id':ID,'sdp':SDP})
                    for _ in range(100):
                        if messages:break
                        import asyncio
                        await asyncio.sleep(.01)
                    self.assertEqual(messages[-1],{'type':'screenroom-offer','id':ID,'sdp':SDP})
                    relay.viewer_message({'type':'screenroom-ready','id':'wrong'})
                    self.assertEqual(pauses,[])
                    relay.viewer_message({'type':'screenroom-answer','id':ID,'sdp':SDP})
                    self.assertEqual(await ws.receive_json(timeout=2),{'type':'answer','id':ID,'sdp':SDP})
                    relay.viewer_message({'type':'screenroom-ready','id':ID})
                    self.assertEqual(pauses,[True])
                    relay.viewer_message({'type':'screenroom-stop','id':ID})
                    self.assertEqual(await ws.receive_json(timeout=2),{'type':'stop','id':ID})
                    self.assertEqual(pauses,[True,False])
        finally:
            await relay.close()

    async def test_screenroom_trickle_candidates_and_legacy_compatibility(self):
        import asyncio
        messages, pauses = [], []
        relay = BrowserVideo(lambda d: (messages.append(d) or True), pauses.append, lambda k,v: None)
        candidate = {'candidate':'candidate:1 1 udp 2122260223 192.0.2.1 12345 typ host',
                     'sdpMid':'0','sdpMLineIndex':0}
        await relay.start()
        try:
            relay.viewer_message({'type':'screenroom-hello','trickle':True})
            async with ClientSession() as client:
                async with client.get(relay.url+'app.js') as response:
                    self.assertIn('const trickleEnabled=true;',await response.text())
                async with client.ws_connect(relay.url+'ws',origin=relay.origin) as ws:
                    await ws.send_json({'type':'offer','id':ID,'sdp':SDP,'trickle':True})
                    await ws.send_json({'type':'ice','id':ID,'candidate':candidate})
                    for _ in range(100):
                        if len(messages)>=2:break
                        await asyncio.sleep(.01)
                    self.assertEqual(messages[:2],[
                        {'type':'screenroom-offer','id':ID,'sdp':SDP,'trickle':True},
                        {'type':'screenroom-ice','id':ID,'candidate':candidate}])
                    relay.viewer_message({'type':'screenroom-ice','id':ID,'candidate':candidate})
                    self.assertEqual(await ws.receive_json(timeout=2),{'type':'ice','id':ID,'candidate':candidate})
                    relay.viewer_message({'type':'screenroom-answer','id':ID,'sdp':SDP})
                    self.assertEqual(await ws.receive_json(timeout=2),{'type':'answer','id':ID,'sdp':SDP})
                    self.assertEqual(pauses,[])
                    relay.viewer_message({'type':'screenroom-ready','id':ID})
                    self.assertEqual(pauses,[True])
                    relay.viewer_message({'type':'screenroom-stop','id':ID})
                    self.assertEqual(await ws.receive_json(timeout=2),{'type':'stop','id':ID})
                    self.assertEqual(pauses,[True,False])
        finally:
            await relay.close()

    def test_ice_validation(self):
        good={'candidate':'candidate:1 1 udp 1 192.0.2.1 12345 typ host','sdpMid':'0','sdpMLineIndex':0}
        self.assertTrue(valid_candidate(good))
        self.assertFalse(valid_candidate({'candidate':'not an ICE candidate','sdpMid':'0'}))
        self.assertFalse(valid_candidate({**good,'sdpMLineIndex':True}))
        self.assertFalse(valid_candidate({**good,'candidate':'candidate:x'+chr(10)+'foo'}))
        self.assertFalse(valid_candidate({**good,'candidate':'candidate:x'+chr(13)+'foo'}))
        self.assertFalse(valid_candidate({**good,'extra':'not allowed'}))
