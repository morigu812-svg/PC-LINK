"""Read signaling independently of slow local approval and WebRTC setup."""
import asyncio
import json
from aiohttp import WSMsgType

async def receive_messages(ws, queue):
    """Return a terminal reason and never log pairing data or SDP."""
    async for msg in ws:
        if msg.type != WSMsgType.TEXT:
            return 'シグナリング通信が切断されました [WS-CLOSED]'
        try:
            data = json.loads(msg.data)
        except (ValueError, TypeError):
            return '不正なサーバー応答です [WS-PROTOCOL]'
        if not isinstance(data, dict):
            return '不正なサーバー応答です [WS-PROTOCOL]'
        kind = data.get('type')
        if kind in ('ended', 'error'):
            return str(data.get('reason') or data.get('message') or '接続終了')[:300]
        if kind not in ('request', 'approved', 'offer'):
            return '想定外のサーバー応答です [WS-PROTOCOL]'
        try:
            queue.put_nowait(data)
        except asyncio.QueueFull:
            return '通信が混雑しています [WS-QUEUE]'
    return 'シグナリング通信が切断されました [WS-CLOSED]'
