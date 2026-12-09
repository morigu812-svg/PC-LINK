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
    def test_extended_shortcut_and_modifier_release(self):
        k=self.keyboard.return_value
        self.assertEqual(self.control.handle('{"type":"key","key":"c","mods":["Ctrl","Shift"]}'),'ok')
        self.assertEqual([x.args[0] for x in k.press.call_args_list],[host.keyboard.Key.ctrl,host.keyboard.Key.shift,'c'])
        self.assertEqual([x.args[0] for x in k.release.call_args_list],['c',host.keyboard.Key.shift,host.keyboard.Key.ctrl])
        k.reset_mock()
        self.assertEqual(self.control.handle('{"type":"key","key":"Meta","mods":[]}'),'ok')
        k.press.assert_called_once_with(host.keyboard.Key.cmd)
        k.release.assert_called_once_with(host.keyboard.Key.cmd)
    def test_punctuation_shortcut_and_invalid_key(self):
        k=self.keyboard.return_value
        self.assertEqual(self.control.handle('{"type":"key","key":"/","mods":["Ctrl"]}'),'ok')
        self.assertEqual([x.args[0] for x in k.press.call_args_list],[host.keyboard.Key.ctrl,'/'])
        k.reset_mock()
        self.assertEqual(self.control.handle('{"type":"key","key":"Meta","mods":["Ctrl"]}'),'invalid')
        self.assertEqual(self.control.handle('{"type":"key","key":"unknown","mods":[]}'),'invalid')
        k.press.assert_not_called()
    def test_confirmed_ime_text_uses_exact_text_dispatch(self):
        with patch.object(host,'committed_text') as insert:
            result=self.control.handle('{"type":"text","text":"日本語 abc","committed":true}')
            self.assertEqual(result,'ok')
            insert.assert_called_once_with(self.keyboard.return_value,'日本語 abc')
            self.keyboard.return_value.type.assert_not_called()
        self.assertEqual(self.control.handle('{"type":"text","text":"abc","committed":"yes"}'),'invalid')
        self.keyboard.return_value.type.assert_not_called()
    def test_kana_mode_uses_windows_ime_on_key_only(self):
        with patch.object(host.platform,'system',return_value='Windows'), patch.object(host,'enable_windows_ime') as enable:
            self.assertEqual(self.control.handle('{"type":"ime","mode":"kana"}'),'ok')
            enable.assert_called_once()
            self.assertEqual(self.control.handle('{"type":"ime","mode":"off"}'),'invalid')
        self.keyboard.return_value.press.assert_not_called()
    def test_confirmed_text_error_is_reported_without_retry(self):
        with patch.object(host,'committed_text',side_effect=OSError('denied')) as insert:
            self.assertEqual(self.control.handle('{"type":"text","text":"かな","committed":true}'),'os-error')
            insert.assert_called_once()
    def test_committed_text_non_windows_uses_controller(self):
        with patch.object(host.platform,'system',return_value='Darwin'):
            host.committed_text(self.keyboard.return_value,'日本語')
            self.keyboard.return_value.type.assert_called_once_with('日本語')
    def test_windows_unicode_packets_are_not_reinterpreted_as_letters(self):
        import sys
        if sys.platform!='win32':
            self.skipTest('Windows INPUT structures only')
        from pynput._util import win32
        with patch.object(win32,'SendInput') as send:
            def inspect(n,arr,size):
                self.assertEqual(n,8)
                self.assertEqual([x.value.ki.wVk for x in arr],[0]*8)
                self.assertEqual([x.value.ki.wScan for x in arr],[65,65,0x65e5,0x65e5,0xd83d,0xd83d,0xde00,0xde00])
                self.assertEqual([x.value.ki.dwFlags for x in arr],[4,6]*4)
                return n
            send.side_effect=inspect
            host.committed_text(self.keyboard.return_value,'A日😀')
            send.assert_called_once()
    def test_windows_kana_packet_uses_ime_on_virtual_key(self):
        import sys
        if sys.platform!='win32':
            self.skipTest('Windows INPUT structures only')
        from pynput._util import win32
        with patch.object(win32,'SendInput') as send:
            def inspect(n,arr,size):
                self.assertEqual(n,2)
                self.assertEqual([x.value.ki.wVk for x in arr],[0x16,0x16])
                self.assertEqual([x.value.ki.dwFlags for x in arr],[0,win32.KEYBDINPUT.KEYUP])
                return n
            send.side_effect=inspect
            host.enable_windows_ime()
            send.assert_called_once()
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
    def test_motion_budget_does_not_starve_click(self):
        for i in range(140):
            self.control.handle('{"type":"move","x":0.2,"y":0.2}')
        self.control.handle('{"type":"click","button":"left","x":0.5,"y":0.5}')
        self.mouse.return_value.click.assert_called_once_with(host.mouse.Button.left,1)
    def test_input_dispatch_result_and_os_error(self):
        self.assertEqual(self.control.handle('{"type":"click","button":"left","x":0.5,"y":0.5}'),'ok')
        self.mouse.return_value.click.side_effect=OSError('denied')
        self.assertEqual(self.control.handle('{"type":"click","button":"left","x":0.5,"y":0.5}'),'os-error')
        self.mouse.return_value.click.side_effect=None
        self.assertEqual(self.control.handle('{"type":"click","button":"left","x":0.5,"y":0.5}'),'ok')
    def test_failed_release_can_be_retried(self):
        self.assertEqual(self.control.handle('{"type":"down","x":0.5,"y":0.5}'),'ok')
        self.mouse.return_value.release.side_effect=OSError('denied')
        self.assertEqual(self.control.handle('{"type":"release"}'),'os-error')
        self.assertTrue(self.control.held)
        self.assertEqual(self.control.handle('{"type":"click","button":"left","x":0.5,"y":0.5}'),'held')
        self.mouse.return_value.release.side_effect=None
        self.assertEqual(self.control.handle('{"type":"release"}'),'ok')
        self.assertFalse(self.control.held)
    def test_new_control_after_disconnect(self):
        self.control.handle('{"type":"down","x":0.5,"y":0.5}')
        self.control.stop()
        self.assertEqual(self.control.handle('{"type":"move","x":0.5,"y":0.5}'),'closed')
        next_control=host.Control({'left':0,'top':0,'width':100,'height':100})
        self.assertEqual(next_control.handle('{"type":"click","button":"left","x":0.5,"y":0.5}'),'ok')
    def test_cursor_snapshot(self):
        self.mouse.return_value.position=(50,25)
        point=self.control.cursor_snapshot()
        self.assertAlmostEqual(point['x'],50/99)
        self.assertAlmostEqual(point['y'],25/99)
        self.mouse.return_value.position=(-100,900)
        self.assertEqual(self.control.cursor_snapshot(),{'x':0.0,'y':1.0})
    def test_horizontal_scroll_and_invalid_delta(self):
        self.control.handle('{"type":"scroll","dx":2,"dy":-3}')
        self.mouse.return_value.scroll.assert_called_once_with(2,-3)
        self.control.handle('{"type":"scroll","dx":10,"dy":1}')
        self.mouse.return_value.scroll.assert_called_once()
    def test_double_click_and_invalid_button(self):
        self.control.handle('{"type":"click","button":"invalid","x":0.5,"y":0.5}')
        self.mouse.return_value.click.assert_not_called()
        self.control.handle('{"type":"click","button":"left","count":2,"x":0.5,"y":0.5}')
        self.mouse.return_value.click.assert_called_once_with(host.mouse.Button.left,2)

class QualityTests(unittest.TestCase):
    def test_native_profile_preserves_source_pixels_with_bounded_resolution(self):
        self.assertEqual(host.PROFILES['native'], (3840, 2160, 30))
        self.assertEqual(host.profile_frame_size(2560, 1440, 'native'), (2560, 1440))
        self.assertEqual(host.profile_frame_size(3840, 2160, 'native'), (3840, 2160))
        self.assertEqual(host.profile_frame_size(7680, 4320, 'native'), (3840, 2160))
        self.assertEqual(host.profile_frame_size(1440, 2560, 'native'), (1440, 2560))
        self.assertEqual(host.profile_frame_size(1920, 1080, 'native'), (1920, 1080))
        self.assertEqual(host.profile_frame_size(2560, 1440, 'balanced'), (1920, 1080))
    def test_native_profile_fps_cap_preserves_existing_modes(self):
        self.assertEqual(host.capture_fps('native'), 30)
        self.assertEqual(host.capture_fps('native', 10), 10)
        self.assertEqual(host.capture_fps('native', 25), 25)
        self.assertEqual(host.capture_fps('native', 60), 60)
        self.assertEqual(host.capture_fps('highfluid'), 60)
        self.assertEqual(host.capture_fps('balanced', 60), 60)
    def test_fluid_profile_targets_60_fps_without_upscaling(self):
        self.assertEqual(host.PROFILES['fluid'],(1280,720,60))
        self.assertEqual(host.frame_size(1920,1080,*host.PROFILES['fluid'][:2]),(1280,720))
    def test_encoder_limits_allow_motion_heavy_video(self):
        from aiortc.codecs import h264, vpx
        host.configure_video_encoder()
        self.assertEqual((h264.DEFAULT_BITRATE,h264.MAX_BITRATE,h264.MAX_FRAME_RATE),(8_000_000,24_000_000,60))
        self.assertEqual((vpx.DEFAULT_BITRATE,vpx.MAX_BITRATE,vpx.MAX_FRAME_RATE),(6_000_000,16_000_000,60))
    def test_encoder_rebuilds_only_when_needed(self):
        from types import SimpleNamespace
        from video_encoder import needs_reconfigure
        codec = SimpleNamespace(width=1920,height=1080,bit_rate=8_000_000)
        frame = SimpleNamespace(width=1920,height=1080)
        self.assertFalse(needs_reconfigure(codec,frame,7_000_000,.2))
        self.assertTrue(needs_reconfigure(codec,frame,7_000_000,1.1))
        self.assertTrue(needs_reconfigure(codec,frame,4_000_000,.1))
        self.assertFalse(needs_reconfigure(codec,frame,8_200_000,2))
        self.assertTrue(needs_reconfigure(codec,SimpleNamespace(width=3840,height=2160),8_000_000,.1))
    def test_frame_sizes_preserve_aspect_and_never_upscale(self):
        self.assertEqual(host.frame_size(3840,2160,1920,1080),(1920,1080))
        self.assertEqual(host.frame_size(1920,1080,1280,720),(1280,720))
        self.assertEqual(host.frame_size(800,600,1920,1080),(800,600))
        self.assertEqual(host.frame_size(1920,1200,1920,1080),(1728,1080))

class CaptureTests(unittest.IsolatedAsyncioTestCase):
    async def test_capture_worker_affinity_and_quality(self):
        import threading
        import numpy as np
        calls=[]
        class FakeCapture:
            monitors=[{}, {'left':0,'top':0,'width':1920,'height':1080}]
            def __init__(self):calls.append(('open',threading.get_ident()))
            def grab(self, monitor):
                calls.append(('grab',threading.get_ident()))
                return np.zeros((1080,1920,4),dtype=np.uint8)
            def close(self):calls.append(('close',threading.get_ident()))
        with patch.object(host.mss,'mss',side_effect=FakeCapture):
            track=host.DesktopTrack()
            try:
                await track.prepare()
                first=await track.recv()
                self.assertEqual((first.width,first.height),(1920,1080))
                self.assertTrue(track.set_profile('smooth'))
                self.assertFalse(track.set_profile('bad'))
                second=await track.recv()
                self.assertEqual((second.width,second.height),(1280,720))
                self.assertGreater(second.pts,first.pts)
            finally:
                track.stop()
                for _ in range(100):
                    if any(k=='close' for k,t in calls):break
                    await asyncio.sleep(.01)
        self.assertEqual([k for k,t in calls],['open','grab','grab','close'])
        self.assertEqual(len({t for k,t in calls}),1)
        self.assertNotEqual(calls[0][1],threading.get_ident())

    async def test_one_frame_lookahead_and_profile_invalidation(self):
        import av
        calls=[]
        track=host.DesktopTrack()
        track.monitor={'width':1920,'height':1080}
        def capture(profile):
            calls.append(profile)
            width,height=host.profile_frame_size(1920,1080,profile)
            return av.VideoFrame(width,height,'yuv420p')
        try:
            with patch.object(track,'_capture_frame',side_effect=capture):
                await track.recv()
                pending=track.prefetch
                self.assertIsNotNone(pending)
                await asyncio.wait_for(asyncio.shield(pending),2)
                self.assertEqual(calls,['balanced','balanced'])
                # No unbounded production while encoding is still busy.
                await asyncio.sleep(.08)
                self.assertEqual(len(calls),2)
                track.set_profile('smooth')
                frame=await track.recv()
                self.assertEqual((frame.width,frame.height),(1280,720))
                track.set_paused(True)
                pending=track.prefetch
                await asyncio.wait_for(asyncio.shield(pending),2)
                count=len(calls)
                await asyncio.sleep(.08)
                self.assertEqual(len(calls),count)
                track.set_paused(False)
                frame=await track.recv()
                self.assertEqual((frame.width,frame.height),(1280,720))
        finally:
            track.stop()

class MotionTests(InputTests):
    def test_stale_motion_and_drag_are_ignored(self):
        self.control.handle('{"type":"move","x":0.5,"y":0.5,"seq":5}',motion=True)
        initial=self.mouse.return_value.position
        self.control.handle('{"type":"move","x":0.1,"y":0.1,"seq":4}',motion=True)
        self.assertEqual(self.mouse.return_value.position,initial)
        self.control.handle('{"type":"down","x":0.2,"y":0.2,"seq":6}')
        initial=self.mouse.return_value.position
        self.control.handle('{"type":"move","x":0.9,"y":0.9,"seq":7}',motion=True)
        self.assertEqual(self.mouse.return_value.position,initial)
        self.control.handle('{"type":"up","x":0.3,"y":0.3,"seq":8}')
        self.assertFalse(self.control.held)
    def test_late_reliable_move_cannot_rewind_newer_pointer(self):
        self.assertEqual(self.control.handle('{"type":"move","x":0.6,"y":0.6,"seq":10}',motion=True),'ok')
        initial=self.mouse.return_value.position
        self.assertEqual(self.control.handle('{"type":"move","x":0.1,"y":0.1,"seq":9}'),'ignored')
        self.assertEqual(self.mouse.return_value.position,initial)
        self.assertEqual(self.control.handle('{"type":"click","x":0.8,"y":0.8,"button":"left","seq":11}'),'ok')
        clicked=self.mouse.return_value.position
        self.assertEqual(self.control.handle('{"type":"move","x":0.6,"y":0.6,"seq":10}',motion=True),'ignored')
        self.assertEqual(self.mouse.return_value.position,clicked)
        self.assertEqual(self.control.handle('{"type":"move","x":0.9,"y":0.9,"seq":12}'),'ok')
    def test_motion_cannot_click_or_type(self):
        self.control.handle('{"type":"click","button":"left","x":0.5,"y":0.5,"seq":1}',motion=True)
        self.control.handle('{"type":"text","text":"test","seq":2}',motion=True)
        self.mouse.return_value.click.assert_not_called()
        self.keyboard.return_value.type.assert_not_called()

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
