import asyncio
import json
import unittest
from aiortc import RTCPeerConnection, RTCConfiguration
from raw_video import RawVideoSession


class RawWebRTCIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_dedicated_channel_preserves_rgb_and_resumes_video(self):
        viewer = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        host = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        pauses, sessions = [], []
        pixels = bytes([17, 33, 99]) * 10000
        frame = bytearray()
        completed, ready, resumed = asyncio.Event(), asyncio.Event(), asyncio.Event()
        control = viewer.createDataChannel('control')
        raw = viewer.createDataChannel('raw-video')
        async def capture():
            return 100, 100, pixels
        def pause(value):
            pauses.append(value)
            (ready if value else resumed).set()
        @host.on('datachannel')
        def on_channel(channel):
            if channel.label == 'raw-video':
                session = RawVideoSession(channel, capture, pause)
                sessions.append(session)
                channel.on('message', session.message)
                channel.on('close', session.close)
        @raw.on('open')
        def request():
            raw.send('frame')
        @raw.on('message')
        def receive(data):
            if isinstance(data, str):
                self.assertEqual(json.loads(data), {'type':'frame','width':100,'height':100,'bytes':len(pixels)})
            else:
                frame.extend(data)
                if len(frame) == len(pixels):
                    raw.send('ready')
                    completed.set()
        try:
            await viewer.setLocalDescription(await viewer.createOffer())
            await host.setRemoteDescription(viewer.localDescription)
            await host.setLocalDescription(await host.createAnswer())
            await viewer.setRemoteDescription(host.localDescription)
            await asyncio.wait_for(completed.wait(), 15)
            await asyncio.wait_for(ready.wait(), 5)
            self.assertEqual(bytes(frame), pixels)
            self.assertEqual(control.readyState, 'open')
            raw.send('stop')
            await asyncio.wait_for(resumed.wait(), 5)
            self.assertEqual(pauses, [True,False])
            self.assertEqual(control.readyState, 'open')
        finally:
            for session in sessions:
                session.close()
            await viewer.close()
            await host.close()
