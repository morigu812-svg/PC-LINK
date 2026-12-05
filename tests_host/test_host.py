import asyncio
import unittest
from unittest.mock import patch, MagicMock
import host
from aiortc import RTCPeerConnection, RTCConfiguration, VideoStreamTrack

class InputTests(unittest.TestCase):
    def setUp(self):
        self.mouse=patch.object(host.mouse,'Controller').start()
        self.keyboard=patch.object(host.keyboard,'Controller').start()
        self.addCleanup(patch.stopall)
        self.control=host.Control({'left':0,'top':0,'width':100,'height':100})
    def test_invalid_pointer_ignored(self):
        self.control.handle('{"type":"click","button":"left","x":2,"y":0.5}')
        self.mouse.return_value.click.assert_not_called()
    def test_drag_released_on_stop(self):
        self.control.handle('{"type":"down","x":0.5,"y":0.5}')
        self.assertTrue(self.control.held)
        self.control.stop()
        self.assertFalse(self.control.held)
        self.mouse.return_value.release.assert_called_once()
    def test_drag_timeout(self):
        self.control.handle('{"type":"down","x":0.5,"y":0.5}')
        self.control.last_drag -= 9
        self.control.check_drag()
        self.assertFalse(self.control.held)
    def test_closed_session_ignores_input(self):
        self.control.stop()
        self.control.handle('{"type":"text","text":"test"}')
        self.keyboard.return_value.type.assert_not_called()
    def test_double_click_and_invalid_button(self):
        self.control.handle('{"type":"click","button":"invalid","x":0.5,"y":0.5}')
        self.mouse.return_value.click.assert_not_called()
        self.control.handle('{"type":"click","button":"left","count":2,"x":0.5,"y":0.5}')
        self.mouse.return_value.click.assert_called_once_with(host.mouse.Button.left,2)

class WebRTCLoopback(unittest.IsolatedAsyncioTestCase):
    async def test_video_and_datachannel(self):
        # Local synthetic video and data; no real desktop, no external STUN.
        viewer=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        sender=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        track=VideoStreamTrack()
        frame=asyncio.Event()
        received=asyncio.Event()
        workers=[]
        @viewer.on('track')
        def on_track(remote):
            async def read():
                await remote.recv()
                frame.set()
            workers.append(asyncio.create_task(read()))
        @sender.on('datachannel')
        def on_channel(ch):
            @ch.on('message')
            def on_message(value):
                if value=='test':received.set()
        channel=viewer.createDataChannel('control')
        @channel.on('open')
        def opened():
            channel.send('test')
        try:
            viewer.addTransceiver('video',direction='recvonly')
            await viewer.setLocalDescription(await viewer.createOffer())
            await sender.setRemoteDescription(viewer.localDescription)
            sender.addTrack(track)
            await sender.setLocalDescription(await sender.createAnswer())
            await viewer.setRemoteDescription(sender.localDescription)
            await asyncio.wait_for(asyncio.gather(frame.wait(),received.wait()),20)
        finally:
            track.stop()
            await viewer.close()
            await sender.close()
            for task in workers:task.cancel()
            await asyncio.gather(*workers,return_exceptions=True)
