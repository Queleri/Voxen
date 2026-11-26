"""Inventory live Python/native modules and owned subprocesses, without secrets."""
import ctypes
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]

def owned_processes(records,root_pid):
    """Reject stale parent PIDs reused by Windows after their original owner exits."""
    records={p['ProcessId']:p for p in records}
    if root_pid not in records:raise ValueError('Current process missing from process inventory')
    owned={root_pid:records[root_pid]}
    while True:
        children={pid:p for pid,p in records.items() if pid not in owned and p['ParentProcessId'] in owned
                  and p['Created']>=owned[p['ParentProcessId']]['Created']}
        if not children:return list(owned.values())
        owned.update(children)

def snapshot():
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.GetCurrentProcess.restype=w.HANDLE
    kernel.K32EnumProcessModules.argtypes=[w.HANDLE,ctypes.c_void_p,w.DWORD,ctypes.POINTER(w.DWORD)]
    kernel.K32GetModuleFileNameExW.argtypes=[w.HANDLE,w.HMODULE,w.LPWSTR,w.DWORD]
    handles=(w.HMODULE*4096)();needed=w.DWORD();process=kernel.GetCurrentProcess()
    if not kernel.K32EnumProcessModules(process,handles,ctypes.sizeof(handles),ctypes.byref(needed)):raise ctypes.WinError()
    native=[]
    for handle in handles[:needed.value//ctypes.sizeof(w.HMODULE)]:
        name=ctypes.create_unicode_buffer(32768)
        if kernel.K32GetModuleFileNameExW(process,handle,name,len(name)):native.append(name.value)
    modules=sorted({str(Path(m.__file__).resolve()) for m in list(sys.modules.values()) if getattr(m,'__file__',None) and not str(m.__file__).startswith('<')})
    windows=Path(os.environ['WINDIR']).resolve()
    allowed_system=[windows,Path(os.environ.get('ProgramData',str(windows.parent/'ProgramData')))/'Microsoft'/'Windows Defender',Path(os.environ.get('ProgramFiles',str(windows.parent/'Program Files')))/'dotnet',
                    Path(os.environ.get('ProgramFiles(x86)',str(windows.parent/'Program Files (x86)')))/'Microsoft'/'EdgeWebView']
    def permitted(value):
        path=Path(value).resolve()
        return path.is_relative_to(ROOT) or any(path.is_relative_to(base) for base in allowed_system)
    invalid=[p for p in native+modules if not permitted(p)]
    script="Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,ExecutablePath,CommandLine,@{Name='Created';Expression={$_.CreationDate.ToUniversalTime().Ticks}} | ConvertTo-Json -Compress"
    result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',script],capture_output=True,encoding='utf-8',errors='replace',creationflags=subprocess.CREATE_NO_WINDOW,timeout=30)
    children=[];process_audit_ok=False
    if result.returncode==0:
        try:
            records=json.loads(result.stdout)
            children=owned_processes(records if isinstance(records,list) else [records],os.getpid())
            process_audit_ok=True
        except (ValueError,KeyError,TypeError):pass
    for child in children:
        path=child.get('ExecutablePath')
        if path and not permitted(path):invalid.append(path)
    return {'root':str(ROOT),'python':sys.executable,'prefix':sys.prefix,'search_path':sys.path,
            'python_modules':modules,'native_modules':sorted(native),'processes':children,
            'unexpected_paths':sorted(set(invalid)),'process_audit_ok':process_audit_ok,
            'ok':not invalid and process_audit_ok and Path(sys.executable).is_relative_to(ROOT)}

def forbid_old_resources():
    """Reject Python file reads from historical development/user locations."""
    def audit(event,args):
        if event=='open' and isinstance(args[0],(str,bytes)):
            path=Path(os.fsdecode(args[0])).resolve()
            if path.is_relative_to(ROOT):return
            folded=str(path).casefold()
            if folded.startswith(('f:\\','c:\\users\\','d:\\development\\')):
                raise PermissionError('Isolation test rejected external resource: '+str(path))
    sys.addaudithook(audit)
