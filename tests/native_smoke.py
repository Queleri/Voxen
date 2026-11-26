"""Actual WebView2 window checks; screenshots are captured by its rendering engine."""
import json
import threading
import time
import traceback
from backend.storage import ROOT

def exercise(window, url, api, out=None, result_slot=None):
    import os
    result={'checks':[], 'screenshots':[], 'process_id':os.getpid()}
    out=out or ROOT/'evidence'/'stage2'/'profiles-native'
    out.mkdir(exist_ok=True)
    pid=None; snap=None
    def js(script):return window.evaluate_js(script)
    def async_js(script):
        done=threading.Event(); holder=[]
        window.evaluate_js(script, lambda value:(holder.append(value),done.set()))
        if not done.wait(15):raise TimeoutError('JavaScript bridge did not complete')
        return holder[0]
    def check(name, value):
        if not value:raise AssertionError(name)
        result['checks'].append(name)
    def screenshot(name):
        from System import Action
        from System.IO import FileStream,FileMode,FileAccess
        from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
        stream=FileStream(str(out/name),FileMode.Create,FileAccess.Write)
        tasks=[]
        window.native.webview.Invoke(Action(lambda:tasks.append(window.native.webview.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,stream))))
        if not tasks[0].Wait(10000):raise TimeoutError('CapturePreview timeout')
        stream.Close();result['screenshots'].append(name)
    def button(text):
        return js(f"Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==={json.dumps(text)})?.click(); true")
    def audit(name):
        state=js("""(()=>{
          const colors=[],small=[];
          for(const e of document.querySelectorAll('*')){
            if(!e.getClientRects().length)continue;
            const s=getComputedStyle(e);
            for(const key of ['color','backgroundColor','borderTopColor','outlineColor','fill','stroke']){
              const v=s[key],m=v?.match(/^rgba?\\(([^)]+)\\)$/);if(!m)continue;
              const c=m[1].split(',').map(Number);if(c.length===4&&c[3]===0)continue;
              if(c[0]!==c[1]||c[1]!==c[2])colors.push([e.className?.baseVal??e.className,key,v]);
            }
            if(Array.from(e.childNodes).some(n=>n.nodeType===3&&n.textContent.trim())&&parseFloat(s.fontSize)>0&&parseFloat(s.fontSize)<12)small.push([e.tagName,s.fontSize]);
          }
          return {colors,small};
        })()""")
        result.setdefault('style_audits',{})[name]=state
        check(name+' uses neutral rendered colors',not state['colors'])
        check(name+' has no text below 12px',not state['small'])
    try:
        check('WebView loaded',window.events.loaded.wait(25))
        for _ in range(100):
            if js("document.body.innerText.includes('Python · SQLite · Подключено')"):break
            time.sleep(.1)
        check('React received real data',js("document.body.innerText.includes('Python · SQLite · Подключено')"))
        from System import Action
        window.native.webview.Invoke(Action(lambda:result.update(browser_process_id=int(window.native.webview.CoreWebView2.BrowserProcessId),dpi=int(window.native.DeviceDpi))))
        check('No Tkinter in desktop process', 'tkinter' not in __import__('sys').modules)
        exposed=js('Object.keys(window.pywebview.api).sort()')
        check('Only explicit API exposed',exposed==sorted(['activate_profile','delete_profile','get_bootstrap','get_material','get_profile','list_materials','save_profile','save_profile_sources',
            'get_interview_setup','check_interview_ready','start_interview','get_interview_state','finish_interview',
            'interview_action','acknowledge_answer_visible','list_interview_history','get_interview_history',
            'get_screen_state','select_screen_region','cancel_screen_capture','confirm_screen_capture',
            'register_screen_hotkey','unregister_screen_hotkey','window_action','workspace','models']))
        snap=async_js('window.pywebview.api.get_bootstrap()')
        check('Existing profiles and documents',snap['ok'] and len(snap['data']['profiles'])>=2 and len(snap['data']['materials'])>=7)
        persisted = out.parent / 'persistence-manifest.json'
        if persisted.is_file():
            ids=json.loads(persisted.read_text(encoding='utf-8'))
            qa_profile=async_js(f"window.pywebview.api.get_profile({ids['profile_id']})")
            qa_material=async_js(f"window.pywebview.api.get_material({ids['material_id']})")
            qa_history=async_js(f"window.pywebview.api.get_interview_history({json.dumps(ids['session_id'])})")
            check('QA profile, material and history survive native restart',
                  qa_profile['ok'] and ids['material_id'] in qa_profile['data']['primary']
                  and qa_material['ok'] and qa_material['data']['body']
                  and qa_history['ok'] and any(a['id']==ids['answer_id'] for a in qa_history['data']))
        from unittest.mock import patch
        real_docs=api._store.all_docs
        def slow_docs():
            time.sleep(.8)
            return real_docs()
        with patch.object(api._store,'all_docs',side_effect=slow_docs):
            js("window.__slowDone=false;window.__uiTick=false;window.pywebview.api.list_materials().then(()=>window.__slowDone=true);setTimeout(()=>window.__uiTick=true,40)")
            time.sleep(.2)
            check('UI responsive while Python operation is pending',js('window.__uiTick&&!window.__slowDone'))
            time.sleep(.9)
            check('Long Python operation completes',js('window.__slowDone'))
        screenshot('profiles-desktop.png')
        audit('Profiles')
        check('Clean profile hides action footer',js("!document.querySelector('.action-footer')"))
        js("document.querySelector('[aria-label=\"Активный профиль\"]').click()");time.sleep(.15)
        screenshot('profile-dropdown.png')
        audit('Profile menu')
        check('Two-profile menu does not clip options',js("(()=>{const e=document.querySelector('.choice-menu');return e.scrollHeight<=e.clientHeight+1})()"))
        check('Profile dropdown opens',js("!!document.querySelector('[role=listbox]')"))
        js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowDown',bubbles:true}))")
        check('Keyboard option navigation',js("!!document.querySelector('.choice-option.highlighted')"))
        js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))")
        check('Escape closes dropdown and restores focus',js("!document.querySelector('[role=listbox]')&&document.activeElement.getAttribute('aria-label')==='Активный профиль'"))
        js("document.querySelector('[aria-label=\"Активный профиль\"]').click()");time.sleep(.1)
        js("document.querySelector('h1').dispatchEvent(new PointerEvent('pointerdown',{bubbles:true}))")
        check('Outside click closes dropdown',js("!document.querySelector('[role=listbox]')"))
        js("document.querySelector('[aria-label=\"Активный профиль\"]').click()");time.sleep(.1)
        js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Home',bubbles:true}))");time.sleep(.1)
        js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))");time.sleep(.4)
        check('Keyboard profile selection activates Python profile',async_js('window.pywebview.api.get_bootstrap()')['data']['active_id']==snap['data']['profiles'][0]['id'])
        async_js(f"window.pywebview.api.activate_profile({snap['data']['active_id']})")
        js('location.reload()');time.sleep(.7)
        js("Array.from(document.querySelectorAll('[role=tab]')).find(b=>b.innerText==='Ответы').click()");time.sleep(.2)
        screenshot('profile-answer-settings.png');audit('Answer settings')
        js("document.querySelector('[aria-label=\"Режим модели\"]').click()");time.sleep(.1)
        screenshot('model-choice.png');audit('Model choice')
        js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))")
        js("Array.from(document.querySelectorAll('[role=tab]')).find(b=>b.innerText==='Основное').click()");time.sleep(.1)
        button('Материалы');time.sleep(.3);screenshot('materials-desktop.png')
        audit('Materials')
        js("document.querySelector('.material-name').click()");time.sleep(.2)
        check('Material preview opens',js("!!document.querySelector('.document-preview')"))
        audit('Material preview')
        js("document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}))");time.sleep(.1)
        check('Material preview closes with Escape',js("!document.querySelector('[role=dialog]')"))
        window.resize(1920,1080);time.sleep(.5);screenshot('materials-1920.png')
        check('1920 materials fit window',js('document.documentElement.scrollWidth<=innerWidth+1'))
        button('Профили');time.sleep(.2);screenshot('profiles-1920.png')
        window.resize(1200,900);time.sleep(.3)
        button('Профили');button('Новый профиль');time.sleep(.2)
        def fill(label,value):
            js(f"(()=>{{const e=document.querySelector('[aria-label=\"{label}\"]');Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(e,{json.dumps(value)});e.dispatchEvent(new Event('input',{{bubbles:true}}));}})()")
        fill('Название профиля','Native smoke profile');fill('Целевая роль','QA Engineer');time.sleep(.2)
        button('Сохранить изменения');time.sleep(.8)
        saved=async_js('window.pywebview.api.get_bootstrap()')
        p=next(p for p in saved['data']['profiles'] if p['name']=='Native smoke profile')
        check('Create profile through React controls',p['primary']==[] and p['shared']==[])
        pid=p['id'];docid=saved['data']['materials'][0]['id']
        fill('Название профиля','x'*201);time.sleep(.1)
        button('Сохранить изменения');time.sleep(.4)
        check('Python validation error displayed in React',js("!!document.querySelector('[role=alert]')&&document.querySelector('[role=alert]').innerText.includes('200')"))
        audit('Validation error')
        check('Long profile title stays within header',js("(()=>{const e=document.querySelector('.editor-heading h2');return e.getBoundingClientRect().right<=innerWidth+1&&getComputedStyle(e).textOverflow==='ellipsis'})()"))
        screenshot('profile-validation-error.png')
        fill('Название профиля','Native smoke renamed');time.sleep(.1)
        button('Сохранить изменения');time.sleep(.5)
        check('Profile edit persists',async_js(f'window.pywebview.api.get_profile({pid})')['data']['name']=='Native smoke renamed')
        check('Save clears error and hides footer',js("!document.querySelector('[role=alert]')&&!document.querySelector('.action-footer')"))
        # Real source selector and save button, not just a direct backend call.
        js("Array.from(document.querySelectorAll('[role=tab]')).find(b=>b.textContent.trim()==='Материалы').click()")
        time.sleep(.2)
        js("document.querySelector('[aria-label^=\"Источник:\"]').click()");time.sleep(.1)
        screenshot('material-priority-dropdown.png')
        audit('Source menu')
        js("Array.from(document.querySelectorAll('[role=option]')).find(e=>e.innerText==='Основной').click()")
        time.sleep(.2);button('Сохранить изменения');time.sleep(.5)
        check('Material assignment saved through React',async_js(f'window.pywebview.api.get_profile({pid})')['data']['primary']==[docid])
        # Unsaved edits must be confirmed on profile selection.
        js("Array.from(document.querySelectorAll('[role=tab]')).find(b=>b.textContent.trim()==='Основное').click()")
        time.sleep(.1);fill('Название профиля','Unsaved draft');time.sleep(.1)
        js("document.querySelector('.profile-row').click()");time.sleep(.2)
        check('Unsaved draft confirmation',js("!!document.querySelector('[role=dialog][aria-label=\"Несохранённые изменения\"]')"))
        button('Продолжить редактирование');button('Отмена');time.sleep(.2)
        linked=async_js(f'window.pywebview.api.save_profile_sources({pid},[{docid}],[])')
        check('Save sources through native bridge',linked['ok'])
        check('Activate through native bridge',async_js(f'window.pywebview.api.activate_profile({pid})')['ok'])
        check('Delete requires confirmation',not async_js(f'window.pywebview.api.delete_profile({pid},false)')['ok'])
        check('Invalid input returns error',not async_js('window.pywebview.api.get_profile(-1)')['ok'])
        button('Удалить профиль');time.sleep(.2)
        check('Delete confirmation in React',js("!!document.querySelector('[role=dialog][aria-label=\"Удалить профиль?\"]')"))
        screenshot('delete-confirmation.png')
        audit('Delete confirmation')
        button('Удалить');time.sleep(.5)
        check('Delete through React',not async_js(f'window.pywebview.api.get_profile({pid})')['ok'])
        async_js(f"window.pywebview.api.activate_profile({snap['data']['active_id']})")
        # Reload local document to verify persistence and reset deleted editor.
        js('location.reload()');time.sleep(1)
        fill('Название профиля',snap['data']['profiles'][0]['name']+' — черновик')
        time.sleep(.2)
        screenshot('profiles-unsaved.png')
        from System import Action
        for zoom in (1.25,1.5):
            window.native.webview.Invoke(Action(lambda: setattr(window.native.webview,'ZoomFactor',zoom)))
            time.sleep(.4)
            check(f'No page horizontal overflow at WebView zoom {zoom}',js('document.documentElement.scrollWidth<=innerWidth+1'))
            screenshot(f'profiles-zoom-{zoom}.png')
            # Scroll area and footer remain usable, not only the document width.
            check(f'Save footer visible at zoom {zoom}',js("(()=>{const r=document.querySelector('.action-footer').getBoundingClientRect();return r.bottom<=innerHeight&&r.top>=0})()"))
            button('Материалы');time.sleep(.2);screenshot(f'materials-zoom-{zoom}.png')
            check(f'Materials fit zoom {zoom}',js('document.documentElement.scrollWidth<=innerWidth+1'))
            button('Профили');time.sleep(.2)
        window.native.webview.Invoke(Action(lambda:setattr(window.native.webview,'ZoomFactor',1.0)))
        window.resize(800,650);time.sleep(.4)
        check('Resize 800x650 no horizontal overflow',js('document.documentElement.scrollWidth<=innerWidth+1'))
        screenshot('profiles-small.png')
        window.minimize();time.sleep(.3);window.restore();time.sleep(.3)
        check('Responsive after minimize/restore',js('1+1')==2)
        # A forbidden local navigation must be cancelled before any foreign script could load.
        js("location.href='http://127.0.0.1:1/untrusted'");time.sleep(.4)
        check('External navigation blocked',js('location.href')==url)
        check('Desktop renderer',js('window.pywebview.platform')=='edgechromium')
        result['ok']=True
    except Exception:
        result['ok']=False;result['error']=traceback.format_exc()
    finally:
        if pid is not None and api.get_profile(pid)['ok']:
            api.delete_profile(pid,True)
        if snap and snap.get('ok'):
            api.activate_profile(snap['data']['active_id'])
        (out/'native-smoke.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        if result_slot is not None:
            result_slot.update(result)
        window.destroy()
