"""External native deployment probe. It never opens the user's database.

Runs the installed React/bridge and the real EXE twice with a transaction-bound
synthetic store. It is a developer harness, not a portable payload member.
"""
import ctypes
import os


def admit_job():
    name = os.environ.get('VOXEN_DEPLOY_READY_EVENT')
    if not name:
        return
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenEventW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]; k.OpenEventW.restype = w.HANDLE
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]; k.CloseHandle.argtypes = [w.HANDLE]
    handle = k.OpenEventW(0x100000, False, name)
    if not handle:
        raise RuntimeError('QA process was not admitted into its owning Windows job.')
    try:
        if k.WaitForSingleObject(handle, 15000) != 0:
            raise TimeoutError('QA admission timed out.')
    finally:
        k.CloseHandle(handle)


admit_job()

import argparse
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import traceback


def descendants(pid):
    from ctypes import wintypes as w
    class Entry(ctypes.Structure):
        _fields_ = [('size',w.DWORD),('usage',w.DWORD),('pid',w.DWORD),('heap',ctypes.c_size_t),
                    ('module',w.DWORD),('threads',w.DWORD),('parent',w.DWORD),('priority',ctypes.c_long),
                    ('flags',w.DWORD),('exe',w.WCHAR*260)]
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.CreateToolhelp32Snapshot.argtypes=[w.DWORD,w.DWORD];k.CreateToolhelp32Snapshot.restype=w.HANDLE
    k.Process32FirstW.argtypes=[w.HANDLE,ctypes.POINTER(Entry)];k.Process32NextW.argtypes=k.Process32FirstW.argtypes
    k.CloseHandle.argtypes=[w.HANDLE]
    handle=k.CreateToolhelp32Snapshot(2,0)
    if handle==ctypes.c_void_p(-1).value:raise ctypes.WinError(ctypes.get_last_error())
    rows=[];entry=Entry();entry.size=ctypes.sizeof(entry)
    try:
        ok=k.Process32FirstW(handle,ctypes.byref(entry))
        while ok:
            rows.append((entry.pid,entry.parent));ok=k.Process32NextW(handle,ctypes.byref(entry))
    finally:k.CloseHandle(handle)
    owned={pid}
    while True:
        added={child for child,parent in rows if parent in owned}
        if added.issubset(owned):return owned
        owned.update(added)


def native_window(pids):
    from ctypes import wintypes as w
    user=ctypes.WinDLL('user32',use_last_error=True)
    callback=ctypes.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
    user.EnumWindows.argtypes=[callback,w.LPARAM]
    user.GetWindowThreadProcessId.argtypes=[w.HWND,ctypes.POINTER(w.DWORD)]
    user.GetWindowTextW.argtypes=[w.HWND,w.LPWSTR,ctypes.c_int]
    user.IsWindowVisible.argtypes=[w.HWND]
    found=[]
    def visit(hwnd,_):
        pid=w.DWORD();user.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
        if pid.value in pids and user.IsWindowVisible(hwnd):
            title=ctypes.create_unicode_buffer(512);user.GetWindowTextW(hwnd,title,len(title))
            if title.value=='Voxen':found.append(int(hwnd))
        return True
    user.EnumWindows(callback(visit),0)
    return found[0] if found else None


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--rollback',action='store_true')
    args=parser.parse_args();target=args.target.resolve()
    report={'ok':False,'target':str(target),'checks':[],'user_database_opened':False}
    def check(name,value):
        if not value:raise AssertionError(name)
        report['checks'].append(name)
    value=os.environ.get('VOXEN_QA_DATA_DIR','')
    data=(target/value).resolve()
    if not value or not data.is_relative_to(target/'evidence') or data==target/'evidence':
        raise ValueError('An isolated QA evidence directory is required.')
    data.mkdir(parents=True,exist_ok=True)
    scratch=data/'native-temp';scratch.mkdir(exist_ok=True)
    os.environ.update(TEMP=str(scratch),TMP=str(scratch),PYTHONDONTWRITEBYTECODE='1')
    sys.path.insert(0,str(target))
    from backend.storage import DB,ROOT,initialize
    check('Installed modules resolve inside the target',ROOT==target)
    check('Effective SQLite path is synthetic QA',DB==data/'profile.sqlite3')
    initialize()
    from backend import model_paths
    model_paths.save({'directory':str(data/'models'),'active':dict(model_paths.DEFAULT_ACTIVE),
                      'onboarding_done':True,'cloud_model':'profile'})
    check('Model configuration and downloads stay inside QA',model_paths.directory().is_relative_to(data))
    from backend.bridge import Bridge
    api=Bridge(DB)
    title='Deployment QA reference'
    existing=[row for row in api._store.all_docs() if row['title']==title]
    doc=existing[0]['id'] if existing else api._store.save_doc('Технический банк',title,'Synthetic deployment reference. SQLite transactions preserve consistency.')
    profiles=api._store.profiles()
    chosen=next((p for p in profiles if p['name']=='Deployment QA'),None)
    if chosen is None:
        result=api.save_profile({'name':'Deployment QA','role':'Synthetic context analysis','company':'',
                                 'model':'local','primary':[doc],'shared':[],'terms':['SQLite']})
        check('Synthetic profile is saved',result['ok']);pid=result['data']['saved_id']
    else:pid=chosen['id']
    check('Synthetic profile activates',api.activate_profile(pid)['ok'])
    from desktop import start_assets
    server,url=start_assets()
    import webview
    webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER']=False
    window=webview.create_window('Voxen · Deployment QA',url,js_api=api,width=1200,height=900,
                                  min_size=(680,540),background_color='#0c0c0c')
    screen=api._attach_window(window)
    def exercise():
        try:
            check('Native WebView loads',window.events.loaded.wait(30))
            end=time.monotonic()+30
            while time.monotonic()<end and not window.evaluate_js("document.body.innerText.includes('Python · SQLite · Подключено')"):
                time.sleep(.1)
            check('React receives the real Python bridge',window.evaluate_js("document.body.innerText.includes('Python · SQLite · Подключено')"))
            check('Historical Tk UI is not imported','tkinter' not in sys.modules and 'customtkinter' not in sys.modules)
            done=threading.Event();result=[]
            window.evaluate_js('window.pywebview.api.list_materials()',lambda value:(result.append(value),done.set()))
            check('JavaScript bridge call completes',done.wait(15))
            check('SQLite materials cross the real bridge',result[0]['ok'] and title in json.dumps(result[0],ensure_ascii=False))
            report['bridge_native_ok']=True
        except BaseException:
            report['error']=traceback.format_exc()
        finally:
            if api._models:api._models.close()
            screen.shutdown();window.destroy()
    try:
        webview.start(exercise,gui='edgechromium',private_mode=True,debug=False,
                      icon=str(target/'voxen.ico'),storage_path=str(scratch/'webview'))
        check('Native React/bridge scenario succeeds',report.get('bridge_native_ok') is True)
        launcher=target/'Voxen.exe'
        supports_marker='--deployment-status'.encode('utf-16le') in launcher.read_bytes()
        if not args.rollback:check('Launcher includes deployment protection',supports_marker)
        if supports_marker:
            good=subprocess.run([str(launcher),'--deployment-status'],env=dict(os.environ),timeout=15)
            check('Correct transaction grants QA-only startup',good.returncode==0)
            denied=subprocess.run([str(launcher),'--deployment-status'],env=dict(os.environ,VOXEN_DEPLOY_QA_TOKEN=''),timeout=15)
            if (target/'.voxen-deploying').exists():check('Normal startup is denied during replacement',denied.returncode==3)
            wrong=subprocess.run([str(launcher),'--deployment-status'],env=dict(os.environ,VOXEN_QA_DATA_DIR='data'),timeout=15)
            if (target/'.voxen-deploying').exists():check('A valid QA token cannot select the private database',wrong.returncode==3)
        from backend.processes import own,close
        from ctypes import wintypes as w
        user=ctypes.WinDLL('user32',use_last_error=True);user.PostMessageW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM]
        for index in range(2):
            process=own(subprocess.Popen([str(launcher)],cwd=target,env=dict(os.environ),creationflags=subprocess.CREATE_NO_WINDOW))
            try:
                hwnd=None;end=time.monotonic()+35
                while time.monotonic()<end and process.poll() is None:
                    hwnd=native_window(descendants(process.pid))
                    if hwnd:break
                    time.sleep(.1)
                check('Real Voxen.exe opens its window (%d)'%(index+1),bool(hwnd))
                time.sleep(1)
                user.PostMessageW(hwnd,0x10,0,0)
                check('Real Voxen.exe closes cleanly (%d)'%(index+1),process.wait(timeout=25)==0)
            finally:
                if process.poll() is None:
                    close();process.wait(timeout=10)
            check('QA profile/material persist after restart (%d)'%(index+1),
                  api.get_profile(pid)['ok'] and api.get_material(doc)['ok'])
        close()
        report['ok']=True
    except BaseException:
        report['error']=traceback.format_exc()
    finally:
        server.shutdown();server.server_close()
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'ok':report['ok'],'checks':len(report['checks'])}),flush=True)
    return 0 if report['ok'] else 1


if __name__=='__main__':
    raise SystemExit(main())
