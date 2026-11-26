"""Crash the QA owner; Windows must release its owned process tree."""
import ctypes
from ctypes import wintypes as w
import json
from pathlib import Path
import subprocess
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
out=ROOT/'evidence/stage4/process-lifecycle.json'
pidfile=out.with_suffix('.pid')
pidfile.unlink(missing_ok=True)
code="import sys,time;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from backend.processes import own;import subprocess;p=own(subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(120)']));Path(sys.argv[2]).write_text(str(p.pid));time.sleep(120)"
owner=subprocess.Popen([sys.executable,'-I','-c',code,str(ROOT),str(pidfile)],creationflags=subprocess.CREATE_NO_WINDOW)
try:
    deadline=time.monotonic()+15
    while not pidfile.exists() and time.monotonic()<deadline:time.sleep(.1)
    child=int(pidfile.read_text())
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];kernel.OpenProcess.restype=w.HANDLE
    kernel.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD]
    kernel.CloseHandle.argtypes=[w.HANDLE]
    handle=kernel.OpenProcess(0x100000,False,child)
    owner.kill();owner.wait(10)
    gone=bool(handle and kernel.WaitForSingleObject(handle,5000)==0)
    if handle:kernel.CloseHandle(handle)
    out.write_text(json.dumps({'owner':owner.pid,'child':child,'killed_on_owner_crash':gone,'ok':gone}),encoding='utf-8')
    print(out.read_text());assert gone
finally:
    if owner.poll() is None:owner.kill();owner.wait(10)
    pidfile.unlink(missing_ok=True)
