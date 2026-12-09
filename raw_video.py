"""Opt-in uncompressed RGB24 frames on the authenticated WebRTC data channel."""
import asyncio
import json

MAX_PIXELS = 3840 * 2160
CHUNK = 16 * 1024
MAX_BUFFER = 64 * 1024
BYTES_PER_SECOND = 8 * 1024 * 1024


def validate_frame(width, height, pixels):
    if (type(width) is not int or type(height) is not int or
            not 1 <= width <= 4096 or not 1 <= height <= 4096 or
            width * height > MAX_PIXELS or
            not isinstance(pixels, bytes) or len(pixels) != width * height * 3):
        raise ValueError('unsupported raw frame dimensions')
    return pixels


class RawVideoSession:
    def __init__(self, channel, capture, pause):
        self.channel = channel
        self.capture = capture
        self.pause = pause
        self.task = None
        self.closed = False
        self.paused = False
        self.sent = False
        self.next_frame = 0
        self.loop = asyncio.get_running_loop()

    def message(self, value):
        if self.closed:
            return
        if value == 'ready' and self.sent and not self.paused:
            self.pause(True)
            self.paused = True
        elif value == 'frame' and (self.task is None or self.task.done()):
            self.task = asyncio.create_task(self._frame())
        elif value == 'stop':
            self.close()

    async def _frame(self):
        try:
            await asyncio.sleep(max(0, self.next_frame - self.loop.time()))
            if self.closed or self.channel.readyState != 'open':
                return
            self.next_frame = self.loop.time() + 1
            await asyncio.wait_for(self._send_frame(), timeout=35)
        except asyncio.CancelledError:
            raise
        except Exception:
            if not self.closed and self.channel.readyState == 'open':
                try:
                    self.channel.send(json.dumps({'type':'error','message':'非圧縮映像を送れません。画面サイズ・回線を確認してください。'}))
                except Exception:
                    pass
            self.close()

    async def _send_frame(self):
        width, height, pixels = await self.capture()
        validate_frame(width, height, pixels)
        if self.closed or self.channel.readyState != 'open':
            raise ConnectionError('raw channel closed')
        self.channel.send(json.dumps({'type':'frame','width':width,'height':height,'bytes':len(pixels)}))
        started = self.loop.time()
        for offset in range(0, len(pixels), CHUNK):
            while self.channel.bufferedAmount > MAX_BUFFER:
                if self.closed or self.channel.readyState != 'open':
                    raise ConnectionError('raw channel closed')
                await asyncio.sleep(.01)
            if self.closed or self.channel.readyState != 'open':
                raise ConnectionError('raw channel closed')
            end = min(offset+CHUNK,len(pixels))
            # Set before enqueueing the last chunk so a fast ready ACK cannot race.
            if end == len(pixels):
                self.sent = True
            self.channel.send(pixels[offset:end])
            delay = started + end/BYTES_PER_SECOND - self.loop.time()
            if delay > 0 or offset % (CHUNK*4) == 0:
                await asyncio.sleep(max(0,delay))

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.task is not None and self.task is not asyncio.current_task() and not self.task.done():
            self.task.cancel()
        if self.paused:
            self.paused = False
            self.pause(False)
        if self.channel.readyState not in ('closing','closed'):
            self.channel.close()
