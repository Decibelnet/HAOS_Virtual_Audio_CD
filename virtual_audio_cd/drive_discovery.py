"""Discover optical block devices without opening unrelated disks."""
import glob
import os
import re
import stat
from pathlib import Path

def optical_path(path):
    os.stat(path)  # missing aliases raise OSError, not invalid-device errors
    resolved=os.path.realpath(path)
    if not re.fullmatch(r"/dev/sr[0-9]+",resolved):
        raise ValueError("Select an optical drive (/dev/srN or its stable device alias), not a hard disk")
    if not stat.S_ISBLK(os.stat(resolved).st_mode):
        raise ValueError("Optical device is not a block device")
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

def select(configured=None,quiet=False):
    """Return a validated accessible device, or None while waiting for mapping."""
    if configured:
        # A persistent symlink may disappear while the USB drive is unplugged.
        try:
            resolved=optical_path(configured)
            fd=os.open(configured,os.O_RDONLY|os.O_NONBLOCK)
            os.close(fd)
        except OSError:
            if not quiet:
                print(f"Selected optical drive unavailable: {configured}",flush=True)
            return None
        if not quiet:
            print(f"Selected optical drive: {configured} -> {resolved}",flush=True)
        return configured
    rows=discover()
    if not quiet:
        for path,vendor,model,generic,accessible in rows:
            print(f"Optical drive: {path}; {vendor} {model}; SCSI generic={generic}; accessible={accessible}",flush=True)
    accessible=[row[0] for row in rows if row[-1]]
    if len(accessible)==1:
        if not quiet:
            print(f"Automatically selected optical drive: {accessible[0]}",flush=True)
        return accessible[0]
    if not quiet:
        print("Multiple accessible optical drives; select optical_device" if len(accessible)>1 else
              "No accessible optical drive; select optical_device in configuration",flush=True)
    return None
