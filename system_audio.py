"""Optional Windows speaker loopback; no microphone, recording or disk storage."""
import asyncio
import platform
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import av
import numpy as np
from aiortc import AudioStreamTrack
from aiortc.mediastreams import MediaStreamError

def supported():
    return platform.system() == 'Windows'

class PCMBuffer:
    def __init__(self):
        self.lock=threading.Lock()
        self.data=bytearray()
        self.limit=19200
    def configure(self, rate, channels):
        with self.lock:
            self.data.clear()
            self.limit=int(rate*.1)*channels*2
    def append(self, data):
        if not data:
            return
        with self.lock:
            self.data.extend(data[-self.limit:])
            if len(self.data)>self.limit:
                del self.data[:-self.limit]
    def take(self, size):
        with self.lock:
            count=min(size,len(self.data))
            result=bytes(self.data[:count])
            del self.data[:count]
        return result + bytes(size-count)
    def clear(self):
        with self.lock:
            self.data.clear()

class SystemAudioTrack(AudioStreamTrack):
    """20 ms audio frames. Capture only after an authenticated listener opts in."""
    def __init__(self, on_state=lambda *args:None):
        super().__init__()
        self.on_state=on_state
        self.buffer=PCMBuffer()
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='pc-link-audio')
        self.accepting=threading.Event()
        self.enabled=False
        self.opened=False
        self.manager=None
        self.stream=None
        self.rate=48000
        self.channels=2
        self.started=None
        self.next_frame=None
        self.pts=0
        self.closed=False
        self.failed=False
    def set_enabled(self, enabled):
        if self.closed or type(enabled) is not bool:
            return
        if enabled!=self.enabled:
            self.enabled=enabled
            self.failed=False
            if not enabled:
                self.accepting.clear()
                self.buffer.clear()
            elif self.opened:
                # Handle a rapid off/on before the next encoder read.
                self.accepting.set()
                self.on_state('on')
    def _open(self):
        import pyaudiowpatch as pa
        self.manager=pa.PyAudio()
        try:
            device=self.manager.get_default_wasapi_loopback()
            if not device.get('isLoopbackDevice'):
                raise RuntimeError('Not a speaker loopback device')
            rate=int(device['defaultSampleRate'])
            channels=int(device['maxInputChannels'])
            if not 8000<=rate<=192000 or rate%50 or not 1<=channels<=8:
                raise RuntimeError('Unsupported speaker format')
            self.rate,self.channels=rate,channels
            self.buffer.configure(rate,channels)
            def callback(in_data, frame_count, time_info, status):
                if self.accepting.is_set() and in_data:
                    self.buffer.append(in_data)
                return (None,pa.paContinue)
            self.stream=self.manager.open(format=pa.paInt16,channels=channels,rate=rate,
                input=True,input_device_index=int(device['index']),
                frames_per_buffer=rate//50,stream_callback=callback)
        except BaseException:
            self._close()
            raise
    def _close(self):
        stream,self.stream=self.stream,None
        manager,self.manager=self.manager,None
        if stream is not None:
            try: stream.stop_stream()
            except Exception: pass
            try: stream.close()
            except Exception: pass
        if manager is not None:
            try: manager.terminate()
            except Exception: pass
        self.buffer.clear()
    async def recv(self):
        if self.closed or self.readyState!='live':
            raise MediaStreamError
        loop=asyncio.get_running_loop()
        if self.enabled and not self.opened and not self.failed:
            try:
                self.accepting.set()
                await loop.run_in_executor(self.executor,self._open)
                if self.closed:
                    raise MediaStreamError
                self.opened=True
                if self.enabled:
                    self.accepting.set()
                    self.on_state('on')
            except asyncio.CancelledError:
                raise
            except MediaStreamError:
                raise
            except Exception:
                self.accepting.clear()
                self.failed=True
                self.enabled=False
                self.on_state('error')
        if self.opened and not self.enabled:
            self.accepting.clear()
            await loop.run_in_executor(self.executor,self._close)
            self.opened=False
            self.on_state('off')
        if self.closed:
            raise MediaStreamError
        now=time.monotonic()
        if self.started is None:
            self.started=now
            self.next_frame=now
        await asyncio.sleep(max(0,self.next_frame-time.monotonic()))
        if self.closed:
            raise MediaStreamError
        self.next_frame=max(self.next_frame+.02,time.monotonic())
        # Convert to 48 kHz stereo for a stable Opus clock, including silence.
        samples=self.rate//50
        if self.opened and self.enabled and self.accepting.is_set():
            raw=self.buffer.take(samples*self.channels*2)
            pcm=np.frombuffer(raw,dtype='<i2').reshape(samples,self.channels)
            if self.channels==1:
                pcm=np.repeat(pcm,2,axis=1)
            else:
                pcm=pcm[:,:2]
            if samples!=960:
                x=np.arange(samples,dtype=float)
                positions=np.arange(960,dtype=float)*samples/960
                pcm=np.stack([np.interp(positions,x,pcm[:,c]) for c in (0,1)],axis=1)
            packed=np.ascontiguousarray(pcm,dtype=np.int16).reshape(1,1920)
        else:
            packed=np.zeros((1,1920),dtype=np.int16)
        frame=av.AudioFrame.from_ndarray(packed,format='s16',layout='stereo')
        frame.sample_rate=48000
        frame.time_base=Fraction(1,48000)
        frame.pts=self.pts
        self.pts+=960
        return frame
    def stop(self):
        if self.closed:
            return
        self.closed=True
        self.enabled=False
        self.accepting.clear()
        self.buffer.clear()
        super().stop()
        # Open and close use the same worker; shutdown never blocks signaling.
        self.executor.submit(self._close)
        self.executor.shutdown(wait=False)
