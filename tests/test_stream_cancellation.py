"""Disconnect cancellation must not interrupt native reads or valid streams."""
import socket
import sys
import time
import unittest
from pathlib import Path
from threading import Event, Thread
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from scheduler import ScheduledReader, SECTOR, stream_disconnect_check
from webdav import disconnected_socket

class CancellationTests(unittest.TestCase):
    def test_socket_half_close_not_cancelled(self):
        a,b=socket.socketpair()
        try:
            self.assertFalse(disconnected_socket(a))
            b.shutdown(socket.SHUT_WR)
            self.assertFalse(disconnected_socket(a))
            b.close()
            self.assertTrue(disconnected_socket(a))
        finally:
            a.close()
            b.close()

    def exercise(self,active_cancel):
        entered,release,cancel,returned=Event(),Event(),Event(),Event()
        calls=[]
        results={}
        class Backend:
            def sectors(self,pos,count):
                calls.append((pos,count))
                if len(calls)==1:
                    entered.set()
                    if not release.wait(5):
                        raise OSError("test timeout")
                return bytes([pos//256])*SECTOR*count
        reader=ScheduledReader(Backend(),[(1,0,1024)],SECTOR*1024,early=True)
        def request(name,pos,check):
            try:
                with stream_disconnect_check(check):
                    results[name]=reader.sectors(pos,8)
            except BaseException as exc:
                results[name]=exc
            finally:
                if name=="cancel":
                    returned.set()
        a=Thread(target=request,args=("cancel" if active_cancel else "valid",0,cancel.is_set if active_cancel else None))
        b=Thread(target=request,args=("valid" if active_cancel else "cancel",256,None if active_cancel else cancel.is_set))
        try:
            a.start()
            self.assertTrue(entered.wait(3))
            b.start()
            deadline=time.monotonic()+3
            while time.monotonic()<deadline:
                with reader.cv:
                    if reader.pending:
                        break
                time.sleep(.001)
            else:
                self.fail("request did not queue")
            cancel.set()
            self.assertTrue(returned.wait(2))
            self.assertIsInstance(results["cancel"],ConnectionResetError)
            self.assertEqual(calls,[(0,8)])
            release.set()
            a.join(5)
            b.join(5)
            self.assertTrue(reader.wait_idle(5))
            self.assertEqual(results["valid"],bytes([1 if active_cancel else 0])*SECTOR*8)
            self.assertEqual([p for p,k in calls if p<128],list(range(0,128,8)))
            if not active_cancel:
                self.assertFalse(any(p>=256 for p,k in calls))
        finally:
            release.set()
            reader.close()
            a.join(5)
            if b.ident is not None:
                b.join(5)

    def test_pending_disconnect_removes_only_its_request(self):
        self.exercise(False)

    def test_active_disconnect_releases_handler_not_native_window(self):
        self.exercise(True)

    def test_cancel_before_queue_and_scope_reset(self):
        class Backend:
            def sectors(self,pos,count):
                return b"x"*SECTOR*count
        reader=ScheduledReader(Backend(),[(1,0,512)],SECTOR*512,early=True)
        try:
            with stream_disconnect_check(lambda:True):
                with self.assertRaises(ConnectionResetError):
                    reader.sectors(0,8)
            self.assertEqual(reader.sectors(0,8),b"x"*SECTOR*8)
        finally:
            reader.close()

if __name__=="__main__":
    unittest.main()
