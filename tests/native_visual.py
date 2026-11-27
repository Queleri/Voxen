"""Read-only native visual/Windows identity acceptance on a synthetic QA store."""
import ctypes
import json
import os
import sys
import time
import traceback
from backend.storage import ROOT

def exercise(window,url,api,out,result_slot):
    phase=os.environ.get('VOXEN_VISUAL_PHASE','after')
    out=out/('visual-'+phase)
    out.mkdir(parents=True,exist_ok=True)
    report={'phase':phase,'checks':[],'layouts':{},'screenshots':[],
            'dpi_note':'WebView zoom 1.25/1.5 is emulation, not a physical Windows DPI test.'}
    def check(label,value):
        if not value:raise AssertionError(label)
        report['checks'].append(label)
    def js(code):return window.evaluate_js(code)
    def wait(fn,seconds=30):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            if fn():return
            time.sleep(.1)
        raise TimeoutError('Native visual UI timeout')
    def button(label):
        js('[...document.querySelectorAll("button")].find(b=>b.textContent.trim()==='+json.dumps(label)+')?.click()')
    def screenshot(name):
        from System import Action
        from System.IO import FileStream,FileMode,FileAccess
        from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
        stream=FileStream(str(out/name),FileMode.Create,FileAccess.Write)
        tasks=[]
        window.native.webview.Invoke(Action(lambda:tasks.append(window.native.webview.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,stream))))
        check('Screenshot '+name,tasks[0].Wait(10000))
        stream.Close()
        report['screenshots'].append(name)
    def layout(name):
        value=js('''(()=>{const d=document.documentElement;return {width:innerWidth,height:innerHeight,
          scroll:d.scrollWidth,overflow:d.scrollWidth>innerWidth+1,
          buttons:[...document.querySelectorAll('.button')].filter(e=>e.getClientRects().length).map(e=>{
            const r=e.getBoundingClientRect();return {text:e.innerText,width:r.width,height:r.height,right:r.right}})}})()''')
        report['layouts'][name]=value
        if phase!='before':check('No horizontal overflow '+name,not value['overflow'])
    try:
        check('Native WebView loaded',window.events.loaded.wait(30))
        wait(lambda:js("document.body.innerText.includes('Python · SQLite · Подключено')"))
        if js("!!document.querySelector('[aria-label=\"Первичная настройка моделей\"]')"):
            button('Пропустить')
        from System import Action
        window.native.webview.Invoke(Action(lambda:report.update(dpi=int(window.native.DeviceDpi))))
        report['python']=sys.executable
        report['tk_in_main_process']='tkinter' in sys.modules
        check('No old Tk interface imported',not report['tk_in_main_process'])
        if phase!='before':
            from backend.windows_identity import APP_ID,properties
            report['identity']=properties(window.native.Handle.ToInt64())
            check('Stable window AppUserModelID',report['identity']['app_id']==APP_ID)
            check('Pinned relaunch uses Voxen.exe',report['identity']['command']=='"'+str(ROOT/'Voxen.exe')+'"')
            check('Pinned icon uses Voxen',report['identity']['icon']==str(ROOT/'voxen.ico')+',0')
            check('Native title icon enabled',window.native.ShowIcon)
        report['show_icon']=bool(window.native.ShowIcon)
        from System.Drawing.Imaging import ImageFormat
        window.native.Icon.ToBitmap().Save(str(out/'window-icon.png'),ImageFormat.Png)
        if phase!='before':
            from ctypes import wintypes
            send=ctypes.windll.user32.SendMessageW
            send.argtypes=[wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
            send.restype=ctypes.c_void_p
            hwnd=window.native.Handle.ToInt64()
            check('Large native icon for Alt+Tab',bool(send(hwnd,0x7f,1,0)))
            check('Small native icon for title/taskbar',bool(send(hwnd,0x7f,0,0)))
            from PIL import Image
            with Image.open(out/'window-icon.png') as icon:
                with Image.open(ROOT/'voxen.ico') as source:
                    reference=source.ico.getimage(icon.size).convert('RGBA')
                pixels=[(icon.convert('RGBA').getpixel((x,y)),reference.getpixel((x,y)))
                        for x in range(icon.width) for y in range(icon.height)]
                opaque=[(actual,expected) for actual,expected in pixels if actual[3]==expected[3]==255]
                check('Native icon matches the existing Voxen asset',len(opaque)>100 and all(a==b for a,b in opaque))
        routes=[('Главная','home'),('Запуск интервью','interview'),('Профили','profiles'),
                           ('Материалы','materials'),('Редактор','editor'),('Проверка ответов','chat'),
                           ('Отчёты','reports'),('Стиль ответов','style'),('Модели','models'),
                           ('Инструменты','tools'),('Настройки','settings')]
        for route,slug in routes:
            button(route)
            wait(lambda:js("document.querySelector('.nav-item.active')?.textContent.trim()==="+json.dumps(route)))
            time.sleep(.3)
            layout(slug+'-1200')
            screenshot(slug+'-1200.png')
        button('Инструменты')
        time.sleep(.3)
        if phase!='before':
            check('Maintenance action separate from folders',js("!!document.querySelector('.maintenance-action')&&!!document.querySelector('.maintenance-folders')"))
            check('Four real folder buttons',js("document.querySelectorAll('.folder-actions button').length===4"))
            js("document.querySelector('.folder-actions button')?.focus()")
            check('Folder button keyboard focus',js("document.activeElement?.textContent==='Данные'"))
        for width,height in ((960,720),(680,540)):
            window.resize(width,height)
            time.sleep(.3)
            layout('tools-'+str(width))
            screenshot('tools-'+str(width)+'.png')
        window.resize(1200,900)
        for factor in (1.25,1.5):
            window.native.webview.Invoke(Action(lambda f=factor:setattr(window.native.webview,'ZoomFactor',f)))
            time.sleep(.3)
            for route,slug in routes:
                button(route)
                wait(lambda:js("document.querySelector('.nav-item.active')?.textContent.trim()==="+json.dumps(route)))
                time.sleep(.15)
                layout(slug+'-zoom-'+str(factor))
                if slug in ('profiles','interview','models','tools'):
                    screenshot(slug+'-zoom-'+str(factor)+'.png')
        window.native.webview.Invoke(Action(lambda:setattr(window.native.webview,'ZoomFactor',1.0)))
        if phase!='before':
            from tools.audit_runtime import snapshot
            report['runtime']=snapshot()
            check('Runtime independent of historical projects',report['runtime']['ok'])
        if os.environ.get('VOXEN_SHELL_WAIT')=='1':
            (out/'shell-ready.json').write_text(json.dumps({'hwnd':int(window.native.Handle.ToInt64())}),encoding='utf-8')
            end=time.monotonic()+90
            while not (out/'shell-done').exists() and time.monotonic()<end:time.sleep(.2)
        report['ok']=True
    except Exception:
        report.update(ok=False,error=traceback.format_exc())
    finally:
        (out/'visual.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        result_slot.update(report)
        window.destroy()
