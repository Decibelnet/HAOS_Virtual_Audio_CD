"""Socket-level HTTP security regressions; no physical drive or external network."""
import hashlib
import http.client
import json
import socket
import sys
import threading
import unittest
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"virtual_audio_cd"))
from webdav import make_server
from opensubsonic import SonicCatalogue,server

class HTTPTests(unittest.TestCase):
    def start(self,s):
        self.addCleanup(s.server_close)
        thread=threading.Thread(target=s.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join,2)
        self.addCleanup(s.shutdown)
        return s.server_address[1]

    def request(self,port,path,method="GET",headers=None):
        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=3)
        try:
            conn.request(method,path,headers=headers or {})
            response=conn.getresponse()
            return response.status,response.read()
        finally:
            conn.close()

    def test_authentication(self):
        port=self.start(server(SonicCatalogue(),"cd","test-secret",0))
        token=hashlib.md5(b"test-secretsalt",usedforsecurity=False).hexdigest()
        query=urlencode(dict(u="cd",s="salt",t=token))
        path="/rest/ping.view?"
        for suffix,expected in [(query,"ok"),("u=cd&p=test-secret","failed"),(query+"x","failed"),("","failed")]:
            code,body=self.request(port,path+suffix)
            self.assertEqual(code,200)
            self.assertEqual(json.loads(body)["subsonic-response"]["status"],expected)
        self.assertEqual(self.request(port,path+query+"&u=cd")[0],400)
        self.assertEqual(self.request(port,path+query+"&"+"x=1&"*129)[0],400)

    def test_request_limits(self):
        port=self.start(make_server({},0,host="127.0.0.1"))
        self.assertEqual(self.request(port,"/"+"x"*8192)[0],414)
        self.assertEqual(self.request(port,"/cd/",headers={"Content-Length":"1"})[0],400)
        self.assertEqual(self.request(port,"/cd/",headers={"Transfer-Encoding":"chunked"})[0],400)
        self.assertEqual(self.request(port,"/cd/",method="PROPFIND",headers={"Depth":"0"})[0],207)

    def test_connection_limit_and_recovery(self):
        s=make_server({},0,host="127.0.0.1",max_connections=1)
        port=self.start(s)
        # Hold one accepted connection at the request reader.
        first=socket.create_connection(("127.0.0.1",port),timeout=2)
        try:
            first.sendall(b"GET / HTTP/1.1\r\n")
            # FIFO accept ordering ensures the next connection is rejected.
            self.assertEqual(self.request(port,"/")[0],503)
            first.sendall(b"Host: localhost\r\n\r\n")
            while first.recv(4096):
                pass
        finally:
            first.close()
        # Wait for request-thread cleanup (socket close can precede slot release).
        import time
        deadline=time.monotonic()+2
        while True:
            code,_=self.request(port,"/")
            if code!=503 or time.monotonic()>=deadline:
                break
            time.sleep(0.01)
        self.assertEqual(code,404)

if __name__=="__main__":
    unittest.main()
