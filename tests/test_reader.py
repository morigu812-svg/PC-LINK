import asyncio
import sys
import unittest
from pathlib import Path
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from signaling import receive_messages

class ReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_reader_keeps_heartbeat_alive_during_slow_approval(self):
        async def route(request):
            ws = web.WebSocketResponse(heartbeat=.15)
            await ws.prepare(request)
            await ws.send_json({'type':'request','challenge':'123456'})
            async for msg in ws:
                pass
            return ws
        app = web.Application()
        app.router.add_get('/ws', route)
        async with TestClient(TestServer(app)) as client:
            ws = await client.ws_connect('/ws', heartbeat=.15)
            messages = asyncio.Queue(maxsize=16)
            reader = asyncio.create_task(receive_messages(ws, messages))
            try:
                self.assertEqual((await asyncio.wait_for(messages.get(), 2))['type'],'request')
                await asyncio.sleep(.7)
                self.assertFalse(reader.done())
                self.assertFalse(ws.closed)
            finally:
                await ws.close()
                await asyncio.wait_for(reader, 2)

    async def test_terminal_message_interrupts_wait(self):
        async def route(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_json({'type':'request','challenge':'123456'})
            await ws.send_json({'type':'ended','reason':'closed'})
            await ws.close()
            return ws
        app = web.Application()
        app.router.add_get('/ws',route)
        async with TestClient(TestServer(app)) as client:
            ws = await client.ws_connect('/ws')
            messages=asyncio.Queue(maxsize=16)
            self.assertEqual(await asyncio.wait_for(receive_messages(ws,messages),2),'closed')
            self.assertEqual(messages.get_nowait()['type'],'request')
