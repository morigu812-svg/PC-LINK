import asyncio
import unittest
from unittest.mock import patch
from system_audio import PCMBuffer,SystemAudioTrack

class BufferTests(unittest.TestCase):
    def test_bounded_and_silent_padding(self):
        b=PCMBuffer()
        b.configure(8000,1)
        b.append(bytes(1600)+b'\x01\x02'*800)
        self.assertEqual(b.take(1600),b'\x01\x02'*800)
        self.assertEqual(b.take(8),bytes(8))

class AudioTests(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_audio_is_silence_and_clock_advances(self):
        track=SystemAudioTrack()
        try:
            with patch.object(track,'_open') as opened:
                frame=await track.recv()
                second=await track.recv()
                self.assertEqual(frame.samples,960)
                self.assertEqual(frame.sample_rate,48000)
                self.assertEqual(second.pts-frame.pts,960)
                self.assertFalse(frame.to_ndarray().any())
                opened.assert_not_called()
        finally:
            track.stop()
    async def test_capture_error_is_nonfatal(self):
        states=[]
        track=SystemAudioTrack(on_state=states.append)
        try:
            track.set_enabled(True)
            with patch.object(track,'_open',side_effect=RuntimeError('no device')):
                frame=await track.recv()
                self.assertFalse(frame.to_ndarray().any())
                self.assertEqual(states,['error'])
                self.assertFalse(track.enabled)
        finally:
            track.stop()
    async def test_enabled_capture_and_disable(self):
        states=[]
        track=SystemAudioTrack(on_state=states.append)
        def fake_open():
            track.buffer.configure(48000,2)
            track.buffer.append(b'\x01\x00'*1920)
        try:
            with patch.object(track,'_open',side_effect=fake_open):
                track.set_enabled(True)
                frame=await track.recv()
                self.assertTrue(frame.to_ndarray().any())
                track.set_enabled(False)
                silence=await track.recv()
                self.assertFalse(silence.to_ndarray().any())
                self.assertEqual(states,['on','off'])
        finally:
            track.stop()

    async def test_rapid_off_on_resumes_capture(self):
        track=SystemAudioTrack()
        try:
            with patch.object(track,'_open'):
                track.set_enabled(True)
                await track.recv()
                track.set_enabled(False)
                track.set_enabled(True)
                self.assertTrue(track.accepting.is_set())
                track.buffer.append(b'\x01\x00'*1920)
                self.assertTrue((await track.recv()).to_ndarray().any())
        finally:
            track.stop()
