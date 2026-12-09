"""Low latency desktop encoding with a bounded CPU budget."""
from fractions import Fraction
import os
import time
import av
from aiortc import codecs
from aiortc.codecs import h264, vpx


def needs_reconfigure(codec, frame, bitrate, elapsed):
    if frame.width != codec.width or frame.height != codec.height:
        return True
    previous = codec.bit_rate
    if not previous or previous <= 0:
        return True
    change = (bitrate - previous) / previous
    # Rapidly honor a major congestion-driven decrease. Debounce smaller
    # bandwidth fluctuations so rebuilding libx264 does not interrupt every few frames.
    return change <= -.35 or (abs(change) > .10 and elapsed >= 1.0)


class DesktopH264Encoder(h264.H264Encoder):
    def _encode_frame(self, frame, force_keyframe):
        now = time.monotonic()
        if self.codec and needs_reconfigure(
                self.codec, frame, self.target_bitrate,
                now - getattr(self, '_configured_at', 0.0)):
            self.codec = None
        if self.codec is None:
            self.codec = av.CodecContext.create('libx264', 'w')
            self.codec.width, self.codec.height = frame.width, frame.height
            self.codec.bit_rate = self.target_bitrate
            self.codec.pix_fmt = 'yuv420p'
            self.codec.framerate = Fraction(60, 1)
            self.codec.time_base = Fraction(1, 60)
            self.codec.thread_count = min(4, max(1, os.cpu_count() or 2))
            self.codec.options = {'preset': 'veryfast', 'tune': 'zerolatency',
                                  'x264-params': 'keyint=120:scenecut=0'}
            self.codec.profile = 'Baseline'
            self._configured_at = now
            force_keyframe = True
        frame.pict_type = av.video.frame.PictureType.I if force_keyframe else av.video.frame.PictureType.NONE
        data = b''.join(bytes(packet) for packet in self.codec.encode(frame))
        if data:
            yield from self._split_bitstream(data)


def configure():
    # Keep receiver congestion feedback active; do not force traffic above capacity.
    h264.DEFAULT_BITRATE = 8_000_000
    h264.MAX_BITRATE = 24_000_000
    h264.MAX_FRAME_RATE = 60
    vpx.DEFAULT_BITRATE = 6_000_000
    vpx.MAX_BITRATE = 16_000_000
    vpx.MAX_FRAME_RATE = 60
    codecs.H264Encoder = DesktopH264Encoder
