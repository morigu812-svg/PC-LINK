import asyncio
import json
import threading
import unittest
from unittest.mock import Mock
from host import InputDispatcher


class InputDispatcherTests(unittest.IsolatedAsyncioTestCase):
    async def test_os_worker_does_not_block_loop_and_coalesces_motion(self):
        control = Mock()
        entered, unblock = threading.Event(), threading.Event()
        actions = []
        acks = []
        threads = []
        def dispatch(value, *, motion=False):
            data = json.loads(value)
            threads.append(threading.get_ident())
            if data['type'] == 'key':
                entered.set()
                unblock.wait(3)
            actions.append((data['type'], data.get('seq')))
            return 'ok'
        control.handle.side_effect = dispatch
        control.stop.side_effect = lambda: threads.append(threading.get_ident())
        d = InputDispatcher(control)
        try:
            d.handle('{"type":"key","key":"a"}',done=acks.append)
            self.assertTrue(await asyncio.to_thread(entered.wait,1))
            d.handle('{"type":"move","seq":1,"x":0.1,"y":0.1}',motion=True)
            d.handle('{"type":"move","seq":3,"x":0.3,"y":0.3}',motion=True)
            d.handle('{"type":"move","seq":2,"x":0.2,"y":0.2}',motion=True)
            d.handle('{"type":"click","seq":4,"x":0.4,"y":0.4,"button":"left"}',done=acks.append)
            d.handle('{"type":"move","seq":5,"x":0.5,"y":0.5}',motion=True)
            self.assertEqual(actions,[])
            unblock.set()
            for _ in range(100):
                if len(actions)==4 and len(acks)==2:
                    break
                await asyncio.sleep(.01)
            self.assertEqual(actions,[('key',None),('move',3),('click',4),('move',5)])
            self.assertEqual(acks,['ok','ok'])
        finally:
            unblock.set()
            await d.close()
        self.assertEqual(len(set(threads)),1)
        self.assertNotEqual(threads[0],threading.get_ident())
        control.stop.assert_called_once()

    async def test_stop_discards_pending_and_releases_after_current_input(self):
        control = Mock()
        entered, unblock = threading.Event(), threading.Event()
        actions = []
        def dispatch(value):
            actions.append(json.loads(value)['type'])
            entered.set()
            unblock.wait(3)
            return 'ok'
        control.handle.side_effect = dispatch
        control.stop.side_effect = lambda: actions.append('stop')
        d = InputDispatcher(control)
        acks=[]
        try:
            d.handle('{"type":"down"}')
            self.assertTrue(await asyncio.to_thread(entered.wait,1))
            d.handle('{"type":"click"}',done=acks.append)
            d.stop()
            self.assertEqual(acks,['closed'])
            d.handle('{"type":"key"}',done=acks.append)
            self.assertEqual(acks,['closed','closed'])
        finally:
            unblock.set()
            await d.close()
        self.assertEqual(actions,['down','stop'])

    async def test_overload_is_bounded_and_release_is_not_dropped(self):
        control=Mock()
        control.handle.return_value='ok'
        d=InputDispatcher(control)
        acks=[]
        try:
            for _ in range(d.LIMIT):
                d.handle('{"type":"key"}',done=acks.append)
            d.handle('{"type":"click"}',done=acks.append)
            self.assertEqual(acks,['busy'])
            d.handle('{"type":"release"}',done=acks.append)
            self.assertEqual(len(d.pending),1)
            for _ in range(100):
                if len(acks)==d.LIMIT+2:
                    break
                await asyncio.sleep(.01)
            self.assertEqual(acks,['busy']*(d.LIMIT+1)+['ok'])
            control.handle.assert_called_once_with('{"type":"release"}')
        finally:
            await d.close()
