import asyncio
import unittest
from unittest.mock import patch, MagicMock
from aiohttp.test_utils import TestClient, TestServer
from aiortc import RTCPeerConnection, RTCConfiguration, RTCSessionDescription, VideoStreamTrack
from server import make_app, COOKIE
import host

PASSWORD='integration-test-only-password-1234'

class SyntheticTrack(VideoStreamTrack):
    def __init__(self, *args, **kwargs):
        super().__init__()
        self.monitor={'left':0,'top':0,'width':640,'height':480}

class HostIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_host_to_viewer_and_disconnect(self):
        waiting=asyncio.Event()
        frame=asyncio.Event()
        opened=asyncio.Event()
        events=[]
        workers=[]
        viewer=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        def notify(kind,value):
            events.append((kind,value))
            if kind=='waiting':
                waiting.set()
        @viewer.on('track')
        def on_track(remote):
            async def read():
                await remote.recv()
                frame.set()
            workers.append(asyncio.create_task(read()))
        viewer.addTransceiver('video',direction='recvonly')
        channel=viewer.createDataChannel('control')
        @channel.on('open')
        def on_open():
            opened.set()
        async with TestClient(TestServer(make_app(PASSWORD))) as client:
            origin=str(client.make_url('/')).rstrip('/')
            with patch.object(host,'DesktopTrack',side_effect=SyntheticTrack) as capture, patch.object(host,'Control') as control, patch.object(host,'RTCPeerConnection',side_effect=lambda *a,**k:RTCPeerConnection(RTCConfiguration(iceServers=[]))):
                task=asyncio.create_task(host.run(origin,PASSWORD,notify=notify))
                try:
                    await asyncio.wait_for(waiting.wait(),5)
                    capture.assert_not_called()
                    login=await client.post('/auth/login',headers={'Origin':origin},json={'password':PASSWORD})
                    self.assertEqual(login.status,200)
                    token=login.cookies[COOKIE].value
                    ws=await client.ws_connect('/ws',headers={'Origin':origin,'Cookie':f'{COOKIE}={token}'})
                    await ws.send_json({'type':'join'})
                    self.assertEqual((await ws.receive_json(timeout=5))['type'],'approved')
                    await viewer.setLocalDescription(await viewer.createOffer())
                    await ws.send_json({'type':'offer','sdp':viewer.localDescription.sdp})
                    answer=await ws.receive_json(timeout=15)
                    self.assertEqual(answer['type'],'answer')
                    await viewer.setRemoteDescription(RTCSessionDescription(sdp=answer['sdp'],type='answer'))
                    await asyncio.wait_for(asyncio.gather(opened.wait(),frame.wait()),20)
                    channel.send('{"type":"move","x":0.5,"y":0.5}')
                    for _ in range(50):
                        if control.return_value.handle.called:
                            break
                        await asyncio.sleep(.05)
                    control.return_value.handle.assert_called_once()
                    await ws.send_json({'type':'leave'})
                    await asyncio.wait_for(task,10)
                    control.return_value.stop.assert_called()
                    self.assertTrue(any(kind=='stopped' for kind,_ in events))
                    await ws.close()
                finally:
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
                    await viewer.close()
                    for worker in workers:worker.cancel()
                    await asyncio.gather(*workers,return_exceptions=True)
