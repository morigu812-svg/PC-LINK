"""Bounded, on-demand JPEG capture on a dedicated worker."""
import asyncio
import io
import time
from concurrent.futures import ThreadPoolExecutor
import mss
from PIL import Image

PROFILES={'smooth':(1280,720,15,65),'balanced':(1920,1080,15,78),'detail':(1920,1080,10,88)}
class DirectCapture:
    def __init__(self):
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='direct-capture')
        self.capture=None;self.monitor=None;self.profile='balanced';self.fps_limit=None;self.closed=False;self.next=0
    def _open(self):
        self.capture=mss.mss()
        if len(self.capture.monitors)<2:raise RuntimeError('No display')
        return dict(self.capture.monitors[1])
    async def prepare(self):
        self.monitor=await asyncio.get_running_loop().run_in_executor(self.executor,self._open)
    def set_profile(self,p):
        if not isinstance(p,str) or p not in PROFILES:return False
        self.profile=p;return True
    def set_fps(self,value):
        if value=='auto':self.fps_limit=None
        elif type(value) is int and 5<=value<=30 and value%5==0:self.fps_limit=value
        else:return False
        self.next=time.monotonic()
        return True
    def _jpeg(self,p):
        w,h,_,quality=PROFILES[p]
        shot=self.capture.grab(self.monitor)
        im=Image.frombytes('RGB',shot.size,shot.rgb)
        im.thumbnail((w,h),Image.Resampling.BILINEAR)
        out=io.BytesIO()
        im.save(out,format='JPEG',quality=quality,subsampling=1,optimize=False)
        return out.getvalue()
    async def jpeg(self):
        if self.closed or not self.monitor:raise RuntimeError('Capture closed')
        p=self.profile
        await asyncio.sleep(max(0,self.next-time.monotonic()))
        if self.closed:raise RuntimeError('Capture closed')
        self.next=time.monotonic()+1/(self.fps_limit or PROFILES[p][2])
        return await asyncio.get_running_loop().run_in_executor(self.executor,self._jpeg,p)
    def _close(self):
        if self.capture:self.capture.close();self.capture=None
    def stop(self):
        if not self.closed:
            self.closed=True
            self.executor.submit(self._close)
            self.executor.shutdown(wait=False)

