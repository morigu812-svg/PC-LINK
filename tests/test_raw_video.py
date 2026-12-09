import json
import unittest
from raw_video import RawVideoSession, validate_frame

class FakeChannel:
    readyState = 'open'
    bufferedAmount = 0
    def __init__(self):
        self.messages = []
    def send(self, data):
        self.messages.append(data)
    def close(self):
        self.readyState = 'closed'

class RawVideoTests(unittest.IsolatedAsyncioTestCase):
    def test_bounds_and_uncompressed_bytes(self):
        pixels = bytes([1,2,3,4,5,6])
        self.assertIs(validate_frame(2,1,pixels),pixels)
        for args in [(0,1,b''),(4096,4096,b''),(2,1,b'wrong')]:
            with self.assertRaises(ValueError):
                validate_frame(*args)

    async def test_frame_and_restore_without_touching_control(self):
        channel=FakeChannel()
        pauses=[]
        data=bytes([13,27,99])*10000
        async def capture():
            return 100,100,data
        session=RawVideoSession(channel,capture,pauses.append)
        session.message('frame')
        await session.task
        self.assertEqual(json.loads(channel.messages[0]),{'type':'frame','width':100,'height':100,'bytes':len(data)})
        self.assertEqual(b''.join(channel.messages[1:]),data)
        self.assertTrue(all(len(part)<=16384 for part in channel.messages[1:]))
        self.assertEqual(pauses,[])
        session.message('ready')
        self.assertEqual(pauses,[True])
        session.close()
        self.assertEqual(pauses,[True,False])
