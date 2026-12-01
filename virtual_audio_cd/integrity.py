"""Full-track integrity test; hash only, no audio files or LAN exposure."""
import hashlib
import http.client
import threading
import time
from urllib.parse import quote

SECTOR=2352

def digest_blocks(read, total):
    full=hashlib.sha256()
    blocks=[]
    remaining=total
    while remaining:
        count=min(75*SECTOR,remaining)
        data=read(count)
        if len(data)!=count:
            raise OSError(f"Short read: expected {count}, got {len(data)}")
        full.update(data)
        blocks.append(hashlib.sha256(data).digest())
        remaining-=count
    return full.hexdigest(),blocks

def compare(label, ref, actual):
    mismatch=[i for i,(a,b) in enumerate(zip(ref[1],actual[1])) if a!=b]
    print(f"{label}: SHA256={actual[0]}; mismatched one-second blocks={len(mismatch)}/{len(ref[1])}; first positions (seconds)={mismatch[:30]}")
    print(f"{label}: {'PASS' if ref==actual else 'MISMATCH'}")

def run(device, capacity, Drive, Balanced, CachedReader, ReadAhead, VirtualWav):
    from webdav import make_server
    drive=Drive(device)
    tracks=drive.tracks
    n,start,end=tracks[0]
    total=(end-start)*SECTOR
    print(f"Integrity diagnostic: Track {n:02d}, PCM bytes={total}, seconds={(end-start)/75:.3f}")
    def reference():
        pos=start
        def read(count):
            nonlocal pos
            data=drive.sectors(pos,count//SECTOR)
            pos+=count//SECTOR
            return data
        return digest_blocks(read,total)
    try:
        t=time.monotonic()
        ref=reference()
        print(f"Direct reference: SHA256={ref[0]}; elapsed={time.monotonic()-t:.3f}s")
        compare("Direct reference repeat",ref,reference())
    finally:
        drive.close()
    for mode in ("fast","balanced"):
        reader=Drive(device) if mode=="fast" else Balanced(device,tracks[0][1])
        ahead=None
        server=None
        thread=None
        try:
            cache=CachedReader(reader,capacity)
            ahead=ReadAhead(cache,tracks)
            path=f"/cd/Track {n:02d}.wav"
            wav=VirtualWav(ahead,start,end)
            server=make_server({path:wav},port=0,host="127.0.0.1")
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=90)
            try:
                t=time.monotonic()
                conn.request("GET",quote(path,safe="/"),headers={"Range":f"bytes=44-{wav.size-1}"})
                response=conn.getresponse()
                if response.status!=206 or response.getheader("Content-Range")!=f"bytes 44-{wav.size-1}/{wav.size}" or int(response.getheader("Content-Length","0"))!=total:
                    raise OSError(f"Unexpected HTTP response: {response.status}, {response.getheaders()}")
                actual=digest_blocks(response.read,total)
                if response.read(1):
                    raise OSError("Unexpected trailing bytes")
                print(f"{mode} WebDAV elapsed={time.monotonic()-t:.3f}s")
                compare(f"{mode} WebDAV",ref,actual)
            finally:
                conn.close()
        finally:
            if server is not None:
                if thread is not None and thread.is_alive():
                    server.shutdown()
                    thread.join()
                server.server_close()
            if ahead is not None:
                ahead.close()
            reader.close()
    print("Integrity diagnostic complete. No audio saved. Stop app and disable diagnostic mode to resume WebDAV service.")
