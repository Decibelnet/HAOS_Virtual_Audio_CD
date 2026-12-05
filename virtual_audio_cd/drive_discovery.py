"""Discover optical block devices without opening unrelated disks."""
import glob
import os
import re
import stat
from pathlib import Path

def optical_path(path):
    resolved=os.path.realpath(path)
    if not re.fullmatch(r"/dev/sr[0-9]+",resolved):
        raise ValueError("Select an optical drive (/dev/srN or its stable device alias), not a hard disk")
    return resolved

def discover():
    rows=[]
    for path in sorted(glob.glob("/dev/sr[0-9]*")):
        try:
            resolved=optical_path(path)
            if not stat.S_ISBLK(os.stat(resolved).st_mode):
                continue
            sysdir=Path("/sys/class/block")/Path(resolved).name/"device"
            def read(name):
                try:
                    return (sysdir/name).read_text().strip()
                except OSError:
                    return ""
            generic=sorted(p.name for p in (sysdir/"scsi_generic").glob("sg*"))
            fd=None
            try:
                fd=os.open(resolved,os.O_RDONLY|os.O_NONBLOCK)
                accessible=True
            except OSError:
                accessible=False
            finally:
                if fd is not None:
                    os.close(fd)
            rows.append((resolved,read("vendor"),read("model"),generic,accessible))
        except (OSError,ValueError):
            continue
    return rows

def select(configured=None):
    rows=discover()
    for path,vendor,model,generic,accessible in rows:
        print(f"Optical drive: {path}; {vendor} {model}; SCSI generic={generic}; accessible={accessible}",flush=True)
    if configured:
        resolved=optical_path(configured)
        print(f"Selected optical drive: {configured} -> {resolved}",flush=True)
        return configured
    accessible=[row[0] for row in rows if row[-1]]
    if len(accessible)==1:
        print(f"Automatically selected optical drive: {accessible[0]}",flush=True)
        return accessible[0]
    if len(accessible)>1:
        raise ValueError("Multiple accessible optical drives; select optical_device in configuration")
    # Preserve the existing dynamic lifecycle when the default drive is absent.
    print("No accessible optical drive; waiting for default /dev/sr0",flush=True)
    return "/dev/sr0"
