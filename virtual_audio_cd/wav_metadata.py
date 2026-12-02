"""Isolated virtual WAV tag compatibility experiment, no audio files written."""
import struct

def chunk(name,data):
    return name+struct.pack("<I",len(data))+data+(b"\0" if len(data)%2 else b"")

def syncsafe(n):
    return bytes((n>>21&127,n>>14&127,n>>7&127,n&127))

def tags(kind,title,number):
    if kind=="info":
        values={b"INAM":title,b"IART":"Virtual CD Test Artist",b"IPRD":"Virtual CD Test Album",b"ITRK":str(number),b"ICRD":"2006"}
        return chunk(b"LIST",b"INFO"+b"".join(chunk(k,v.encode("ascii")+b"\0") for k,v in values.items()))
    values={b"TIT2":title,b"TPE1":"Virtual CD Test Artist",b"TPE2":"Virtual CD Test Artist",b"TALB":"Virtual CD Test Album",b"TRCK":f"{number}/3",b"TPOS":"1/1",b"TDRC":"2006"}
    frames=b""
    for key,value in values.items():
        data=b"\x03"+value.encode("utf-8")
        frames+=key+syncsafe(len(data))+b"\0\0"+data
    return chunk(b"id3 ",b"ID3\x04\x00\x00"+syncsafe(len(frames))+frames)

class TaggedWav:
    """Insert metadata before data chunk, preserving original virtual PCM."""
    def __init__(self,wav,metadata):
        self.wav=wav
        self.header=wav.header[:4]+struct.pack("<I",wav.size-8+len(metadata))+wav.header[8:36]+metadata+wav.header[36:]
        self.size=wav.size+len(metadata)
    def read_at(self,offset,count):
        if offset<0 or count<0:
            raise ValueError("Negative range")
        stop=min(offset+count,self.size)
        if stop<=offset:
            return b""
        h=len(self.header)
        result=self.header[offset:min(stop,h)] if offset<h else b""
        if stop>h:
            start=max(offset,h)
            result+=self.wav.read_at(44+start-h,stop-start)
        return result

def test_files(session,VirtualWav):
    files={}
    n,s,e=session.drive.tracks[0]
    for i,kind in enumerate(("info","id3","both"),1):
        title=f"Metadata Test {kind.upper()}"
        metadata=tags("info",title,i) if kind=="info" else tags("id3",title,i)
        if kind=="both":
            metadata=tags("info",title,i)+tags("id3",title,i)
        base=VirtualWav(session,s,e)
        wav=TaggedWav(base,metadata)
        h=len(wav.header)
        assert wav.read_at(0,h)==wav.header
        assert wav.read_at(wav.size,1)==b""
        # Compare PCM and boundary slices using the same session reader.
        sample=base.read_at(44,4704)
        assert wav.read_at(h,4704)==sample
        assert wav.read_at(h-3,11)==wav.header[-3:]+sample[:8]
        assert wav.read_at(wav.size-7,100)==base.read_at(base.size-7,7)
        print(f"Metadata test {kind}: data_offset={h}, size={wav.size}, PCM range checks PASS",flush=True)
        files[f"/cd/{session.id}/MetadataTest{i}.wav"]=wav
    return files

def production_tags(meta,artwork=None):
    values={b"TIT2":meta["title"],b"TPE1":meta["artist"],b"TPE2":meta["album_artist"],
            b"TALB":meta["album"],b"TRCK":meta["track"],b"TPOS":meta["disc"],b"TDRC":meta["date"]}
    frames=b""
    for key,value in values.items():
        if not value:
            continue
        data=b"\x03"+str(value).encode("utf-8")
        frames+=key+syncsafe(len(data))+b"\0\0"+data
    if artwork:
        kind,image=artwork
        data=b"\x03"+kind.encode("ascii")+b"\0\x03\0"+image
        frames+=b"APIC"+syncsafe(len(data))+b"\0\0"+data
    return chunk(b"id3 ",b"ID3\x04\x00\x00"+syncsafe(len(frames))+frames)
