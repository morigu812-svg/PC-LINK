"""Low latency desktop encoding with a bounded CPU budget."""
from fractions import Fraction
import av
from aiortc import codecs
from aiortc.codecs import h264, vpx


class DesktopH264Encoder(h264.H264Encoder):
    def _encode_frame(self, frame, force_keyframe):
        if self.codec and (frame.width != self.codec.width or frame.height != self.codec.height or
                           abs(self.target_bitrate-self.codec.bit_rate)/self.codec.bit_rate > .1):
            self.codec = None
        if self.codec is None:
            self.codec = av.CodecContext.create('libx264', 'w')
            self.codec.width, self.codec.height = frame.width, frame.height
            self.codec.bit_rate = self.target_bitrate
            self.codec.pix_fmt = 'yuv420p'
            self.codec.framerate = Fraction(60, 1)
            self.codec.time_base = Fraction(1, 60)
            self.codec.thread_count = 2
            self.codec.options = {'preset': 'veryfast', 'tune': 'zerolatency',
                                  'x264-params': 'keyint=120:scenecut=0'}
            self.codec.profile = 'Baseline'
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
