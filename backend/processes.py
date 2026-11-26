"""Kill only Voxen-owned child processes, including after a parent crash."""
import atexit
import ctypes
from ctypes import wintypes as w
import threading

class Basic(ctypes.Structure):
    _fields_=[('per_process',ctypes.c_int64),('per_job',ctypes.c_int64),('flags',w.DWORD),
              ('min_ws',ctypes.c_size_t),('max_ws',ctypes.c_size_t),('active',w.DWORD),
              ('affinity',ctypes.c_size_t),('priority',w.DWORD),('scheduling',w.DWORD)]
class IO(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ('read_ops','write_ops','other_ops','read_bytes','write_bytes','other_bytes')]
class Limits(ctypes.Structure):
    _fields_=[('basic',Basic),('io',IO),('process_memory',ctypes.c_size_t),('job_memory',ctypes.c_size_t),
              ('peak_process',ctypes.c_size_t),('peak_job',ctypes.c_size_t)]
_handle=None
_lock=threading.Lock()

def own(process):
    global _handle
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateJobObjectW.argtypes=[ctypes.c_void_p,w.LPCWSTR];kernel.CreateJobObjectW.restype=w.HANDLE
    kernel.SetInformationJobObject.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD]
    kernel.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE]
    with _lock:
        if _handle is None:
            _handle=kernel.CreateJobObjectW(None,None)
            limits=Limits();limits.basic.flags=0x2000 # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not _handle or not kernel.SetInformationJobObject(_handle,9,ctypes.byref(limits),ctypes.sizeof(limits)):
                process.terminate();raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(_handle,w.HANDLE(int(process._handle))):
            process.terminate();raise ctypes.WinError(ctypes.get_last_error())
    return process

def close():
    global _handle
    with _lock:
        if _handle:
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            kernel.CloseHandle.argtypes=[w.HANDLE]
            kernel.CloseHandle(_handle);_handle=None

atexit.register(close)
