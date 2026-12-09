import asyncio
import unittest
from unittest.mock import patch, MagicMock, AsyncMock
from aiohttp.test_utils import TestClient, TestServer
from aiortc import RTCPeerConnection, RTCConfiguration, RTCSessionDescription, VideoStreamTrack, AudioStreamTrack
from server import make_app, COOKIE
import host

PASSWORD='integration-test-only-password-1234'

class SyntheticTrack(VideoStreamTrack):
    async def prepare(self):
        pass

    def set_profile(self, profile):
        self.profile=profile
        return True

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.monitor={'left':0,'top':0,'width':640,'height':480}
        self.single_monitor=True

    def set_paused(self,paused):
        self.paused=paused

class SyntheticAudioTrack(AudioStreamTrack):
    def __init__(self,on_state):
        super().__init__()
        self.enabled=False
        self.on_state=on_state
    def set_enabled(self,enabled):
        self.enabled=enabled
        self.on_state('on' if enabled else 'off')

class HostIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_host_to_viewer_and_disconnect(self):
        await self._run_connection(False)

    async def test_authenticated_https_poll_to_viewer_and_disconnect(self):
        await self._run_connection(True)

    async def _run_connection(self, use_poll):
        waiting=asyncio.Event()
        frame=asyncio.Event()
        audio_frame=asyncio.Event()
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
                if remote.kind=='audio':audio_frame.set()
                else:frame.set()
            workers.append(asyncio.create_task(read()))
        viewer.addTransceiver('video',direction='recvonly')
        viewer.addTransceiver('audio',direction='recvonly')
        channel=viewer.createDataChannel('control')
        motion=viewer.createDataChannel('motion',ordered=False,maxRetransmits=0)
        motion_open=asyncio.Event()
        capabilities=asyncio.Event()
        cursor_reply=asyncio.Event()
        input_reply=asyncio.Event()
        audio_enabled=asyncio.Event()
        audio_disabled=asyncio.Event()
        screenroom_unavailable=asyncio.Event()
        quality_confirmed=asyncio.Event()
        @motion.on('open')
        def on_motion_open():
            motion_open.set()
        @channel.on('message')
        def on_capability(value):
            import json
            data=json.loads(value)
            if data.get('type')=='screenroom-unavailable':screenroom_unavailable.set()
            if data.get('type')=='quality-ack' and data.get('request')==12 and data.get('profile')=='native' and data.get('accepted') is True:quality_confirmed.set()
            if data.get('type')=='capabilities' and data.get('motion') and data.get('cursorSync') and data.get('keyboardExtended') is True and data.get('cursor')=={'x':0.4,'y':0.6}:
                capabilities.set()
            if data.get('type')=='input-ack' and data.get('ack')==99 and data.get('result')=='ok':
                input_reply.set()
            if data.get('type')=='audio-state':
                if data.get('state')=='on':audio_enabled.set()
                if data.get('state')=='off':audio_disabled.set()
            if data.get('type')=='cursor' and data.get('request')==42 and data.get('cursor')=={'x':0.4,'y':0.6}:
                cursor_reply.set()
        @channel.on('open')
        def on_open():
            opened.set()
        async with TestClient(TestServer(make_app(PASSWORD))) as client:
            origin=str(client.make_url('/')).rstrip('/')
            with patch.object(host,'audio_supported',return_value=True), patch.object(host,'SystemAudioTrack',side_effect=SyntheticAudioTrack) as audio, patch.object(host,'DesktopTrack',side_effect=SyntheticTrack) as capture, patch.object(host,'Control') as control, patch.object(host,'RTCPeerConnection',side_effect=lambda *a,**k:RTCPeerConnection(RTCConfiguration(iceServers=[]))), patch.object(host.BrowserVideo,'start',new_callable=AsyncMock,side_effect=OSError('optional listener unavailable')) as optional_start:
                control.return_value.cursor_snapshot.return_value={'x':0.4,'y':0.6}
                control.return_value.handle.return_value='ok'
                task=asyncio.create_task(host.run(origin,PASSWORD,notify=notify))
                try:
                    await asyncio.wait_for(waiting.wait(),5)
                    capture.assert_not_called()
                    audio.assert_not_called()
                    login=await client.post('/auth/login',headers={'Origin':origin},json={'password':PASSWORD})
                    self.assertEqual(login.status,200)
                    token=login.cookies[COOKIE].value
                    headers={'Origin':origin,'Cookie':f'{COOKIE}={token}'}
                    if use_poll:
                        joined=await client.post('/signal/poll/join',headers=headers,json={})
                        self.assertEqual(joined.status,200)
                        poll_id=(await joined.json())['id']
                        first=await client.post('/signal/poll/read',headers=headers,json={'id':poll_id,'ack':0})
                        self.assertEqual(first.status,200)
                        self.assertEqual((await first.json())['messages'][0]['message']['type'],'approved')
                    else:
                        ws=await client.ws_connect('/ws',headers=headers)
                        await ws.send_json({'type':'join'})
                        self.assertEqual((await ws.receive_json(timeout=5))['type'],'approved')
                    await viewer.setLocalDescription(await viewer.createOffer())
                    offer={'type':'offer','sdp':viewer.localDescription.sdp}
                    if use_poll:
                        posted=await client.post('/signal/poll/send',headers=headers,json={'id':poll_id,**offer})
                        self.assertEqual(posted.status,200)
                        response=await client.post('/signal/poll/read',headers=headers,json={'id':poll_id,'ack':1})
                        self.assertEqual(response.status,200)
                        answer=(await response.json())['messages'][0]['message']
                    else:
                        await ws.send_json(offer)
                        answer=await ws.receive_json(timeout=15)
                    self.assertEqual(answer['type'],'answer')
                    await viewer.setRemoteDescription(RTCSessionDescription(sdp=answer['sdp'],type='answer'))
                    await asyncio.wait_for(asyncio.gather(opened.wait(),frame.wait(),audio_frame.wait(),motion_open.wait(),capabilities.wait()),20)
                    audio.assert_called_once()
                    capabilities.clear()
                    channel.send('{"type":"capabilities-request"}')
                    await asyncio.wait_for(capabilities.wait(),5)
                    channel.send('{"type":"quality","profile":"native","request":12}')
                    await asyncio.wait_for(quality_confirmed.wait(),5)
                    optional_start.assert_not_called()
                    channel.send('{"type":"screenroom-hello"}')
                    await asyncio.wait_for(screenroom_unavailable.wait(),5)
                    optional_start.assert_awaited_once()
                    self.assertEqual(viewer.connectionState,'connected')
                    channel.send('{"type":"audio","enabled":true}')
                    await asyncio.wait_for(audio_enabled.wait(),5)
                    channel.send('{"type":"audio","enabled":false}')
                    await asyncio.wait_for(audio_disabled.wait(),5)
                    channel.send('{"type":"cursor","request":42}')
                    await asyncio.wait_for(cursor_reply.wait(),5)
                    channel.send('{"type":"move","x":0.5,"y":0.5,"ack":99}')
                    await asyncio.wait_for(input_reply.wait(),5)
                    for _ in range(50):
                        if control.return_value.handle.called:
                            break
                        await asyncio.sleep(.05)
                    control.return_value.handle.assert_called_once()
                    motion.send('{"type":"move","x":0.3,"y":0.3,"seq":2}')
                    for _ in range(50):
                        if control.return_value.handle.call_count>=2:
                            break
                        await asyncio.sleep(.05)
                    control.return_value.handle.assert_any_call('{"type":"move","x":0.3,"y":0.3,"seq":2}',motion=True)
                    channel.send('{"type":"quality","profile":"smooth"}')
                    await asyncio.sleep(.2)
                    self.assertEqual(capture.call_count,1)
                    if use_poll:
                        left=await client.post('/signal/poll/leave',headers=headers,json={'id':poll_id})
                        self.assertEqual(left.status,200)
                    else:
                        await ws.send_json({'type':'leave'})
                    await asyncio.wait_for(task,10)
                    control.return_value.stop.assert_called()
                    self.assertTrue(any(kind=='stopped' for kind,_ in events))
                    if not use_poll:
                        await ws.close()
                finally:
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
                    await viewer.close()
                    for worker in workers:worker.cancel()
                    await asyncio.gather(*workers,return_exceptions=True)
