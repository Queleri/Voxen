"""Stage 4 UI acceptance; file dialog results are scoped QA fixtures, AI is real."""
import json
import time
import traceback
import subprocess
from tempfile import TemporaryDirectory
from backend.storage import ROOT
from pathlib import Path
from unittest.mock import patch

def exercise(window,url,api,out,result_slot):
    out.mkdir(parents=True,exist_ok=True)
    report={'checks':[],'dialog_policy':'Native dialog selection mocked to QA-only paths; import/export are real.'}
    def js(code):return window.evaluate_js(code)
    def check(name,ok):
        if not ok:raise AssertionError(name)
        report['checks'].append(name)
    def wait(predicate,seconds=30):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            if predicate():return
            time.sleep(.1)
        raise TimeoutError('UI/AI timed out')
    def click(label):
        js(f"[...document.querySelectorAll('button')].find(e=>e.textContent.trim()==={json.dumps(label)})?.click()")
    def fill(label,value,tag='input'):
        prototype='HTMLTextAreaElement' if tag=='textarea' else 'HTMLInputElement'
        js(f"(()=>{{let e=document.querySelector('[aria-label=\"{label}\"]');Object.getOwnPropertyDescriptor({prototype}.prototype,'value').set.call(e,{json.dumps(value)});e.dispatchEvent(new Event('input',{{bubbles:true}}));}})()")
    def screenshot(name):
        from System import Action
        from System.IO import FileStream,FileMode,FileAccess
        from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
        stream=FileStream(str(out/name),FileMode.Create,FileAccess.Write);tasks=[]
        window.native.webview.Invoke(Action(lambda:tasks.append(window.native.webview.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,stream))))
        tasks[0].Wait(10000);stream.Close()
    def op(action,payload=None):
        r=api.workspace(action,payload or {});check('bridge '+action,r['ok']);return r['data']
    try:
        check('WebView loaded',window.events.loaded.wait(30))
        launcher=ROOT/'Voxen.exe'
        guarded='--deployment-status'.encode('utf-16le') in launcher.read_bytes()
        status=subprocess.run([str(launcher),'--deployment-status'],creationflags=subprocess.CREATE_NO_WINDOW,timeout=15) if guarded else None
        if status is not None and status.returncode==3:
            # A real launcher now holds the stronger installation-wide mutex.
            # Query its no-dialog status instead of opening a blocking dialog.
            check('Second EXE startup denied by installation mutex',True)
        else:
            if status is not None:check('Launcher status is healthy',status.returncode==0)
            duplicate=subprocess.run([str(launcher),'--smoke','--qa-db',str(api._store.path)],creationflags=subprocess.CREATE_NO_WINDOW,timeout=20)
            check('Second EXE instance rejected for same database',duplicate.returncode==1)
        wait(lambda:js("document.body.innerText.includes('Python · SQLite · Подключено')"))
        # A second EXE process verifies durable data, before further writes.
        marker=out/'persisted.json'
        if marker.exists():
            previous=json.loads(marker.read_text(encoding='utf-8'))
            check('Editor persisted across EXE restart',api.get_material(previous['material'])['data']['body']=='Stage 4 durable material')
            check('Settings persisted across EXE restart',op('settings')['values']['pause']=='1.7')
            report['restart']=True
        else:
            pid=api.save_profile({'name':'Stage4 UI local QA','role':'QA','model':'local','length':'Коротко'})['data']['saved_id']
            api.activate_profile(pid);js('location.reload()');time.sleep(1)
        for route in ('Главная','Профили','Материалы','Редактор','Проверка ответов','Отчёты','Стиль ответов','Инструменты','Настройки','Запуск интервью'):
            click(route);time.sleep(.4)
            check('Navigation '+route,js(f"document.querySelector('.nav-item.active')?.innerText==={json.dumps(route)}"))
            check('Layout '+route,js('document.documentElement.scrollWidth<=innerWidth+1'))
            screenshot(route+'.png')
        click('Редактор');time.sleep(.5)
        fill('Название материала','Stage4 UI material');fill('Текст материала','Stage 4 durable material','textarea')
        click('Отчёты');time.sleep(.2)
        check('Unsaved editor guard',js("!!document.querySelector('[aria-label=\"Несохранённые изменения\"]')"))
        click('Продолжить редактирование');click('Сохранить материал')
        wait(lambda:js("document.body.innerText.includes('Материал сохранён')"))
        doc=next(d for d in reversed(api._store.all_docs()) if d['title']=='Stage4 UI material')
        check('React editor saved exact body',doc['body']=='Stage 4 durable material')
        fixture=out/f'import-{time.time_ns()}.txt';fixture.write_text('Stage 4 import round trip '+str(time.time()),encoding='utf-8')
        with patch.object(window,'create_file_dialog',return_value=(str(fixture),)):
            click('Импорт файлов');wait(lambda:js("document.body.innerText.includes('Импортировано: 1')"))
        check('Real import parsed file',any(d['body'].startswith('Stage 4 import round trip') for d in api._store.all_docs()))
        from .test_docx_text import package
        docx=out/f'word-import-{time.time_ns()}.docx'
        word_text='Stage5D3 Word text '+str(time.time_ns())
        package(docx,'<w:p><w:r><w:t>'+word_text+'</w:t></w:r></w:p>')
        with patch.object(window,'create_file_dialog',return_value=(str(docx),)):
            click('Импорт файлов')
            wait(lambda:any(d['body']==word_text for d in api._store.all_docs()))
        check('React imports DOCX without lxml',any(d['body']==word_text for d in api._store.all_docs()))
        from backend.legacy.core import Store
        check('DOCX persists after reopening SQLite',any(d['body']==word_text for d in Store(api._store.path).all_docs()))
        before = api._store.all_docs()
        broken = out/'stage5b1-invalid.pdf'
        broken.write_bytes(b'not a PDF')
        new_file = out/'stage5b1-should-roll-back.txt'
        new_file.write_text('Synthetic text that must roll back',encoding='utf-8')
        with patch.object(window,'create_file_dialog',return_value=(str(new_file),str(broken))):
            click('Импорт файлов')
            wait(lambda:js("document.body.innerText.includes('Пакетный импорт отменён')"))
        check('Failed batch rolled back in SQLite',api._store.all_docs()==before)
        with patch.object(window,'create_file_dialog',return_value=(str(fixture),)):
            click('Импорт файлов')
            wait(lambda:js("document.body.innerText.includes('Импортировано: 0') && document.body.innerText.includes('дубликат')"))
        check('React displays duplicate skip',api._store.all_docs()==before)
        click('Настройки');time.sleep(.5)
        op('save_settings',{'pause':'1.7','session_opacity':'1.0','screen_hotkey':'1'})
        click('Сохранить настройки');time.sleep(.4) # Native window application must succeed.
        check('Settings UI saved',js("document.body.innerText.includes('Настройки сохранены')"))
        op('save_settings',{'pause':'1.7'})
        click('Стиль ответов');time.sleep(.3);click('Сохранить стиль')
        wait(lambda:js("document.body.innerText.includes('Стиль сохранён')"))
        click('Отчёты');time.sleep(.3)
        with TemporaryDirectory(prefix='voxen-qa-export-', dir=ROOT.parent) as folder:
            export=Path(folder)/'export.txt'
            with patch.object(window,'create_file_dialog',return_value=str(export)):
                click('Экспорт истории в TXT')
                wait(lambda:js("document.body.innerText.includes('История экспортирована')"))
                initial=export.read_bytes()
                check('TXT export includes history and BOM',initial.startswith(b'\xef\xbb\xbf') and len(initial)>3)
                export.write_text('keep me',encoding='utf-8')
                with patch.object(window,'create_confirmation_dialog',return_value=False) as confirm:
                    click('Экспорт истории в TXT')
                    wait(lambda:js("document.body.innerText.includes('Экспорт отменён')"))
                    check('Existing export preserved when replacement declined',
                          confirm.call_count==1 and export.read_text(encoding='utf-8')=='keep me')
                with patch.object(window,'create_confirmation_dialog',return_value=True):
                    click('Экспорт истории в TXT')
                    wait(lambda:js("document.body.innerText.includes('История экспортирована')"))
                    check('Confirmed export replaces complete contents',export.read_bytes()==initial)
        ready=op('check_models');check('Bundled model readiness',all(ready.values()))
        click('Инструменты');time.sleep(.3)
        click('Обновить поисковый индекс')
        wait(lambda:js("document.body.innerText.includes('Обновляю поисковый индекс') || document.body.innerText.includes('Индекс обновлён')"))
        click('Материалы')
        wait(lambda:js("document.querySelector('.nav-item.active')?.innerText==='Материалы'"))
        check('Navigation remains usable during reindex',api.get_bootstrap()['ok'])
        click('Инструменты')
        wait(lambda:js("document.body.innerText.includes('Индекс обновлён')"),180)
        check('Real indexing completed',op('index_job')['documents']>0)
        click('Обновить поисковый индекс')
        wait(lambda:api._workspace.index_snapshot({})['phase']=='done'
             and api._workspace.index_snapshot({})['changed']==0,180)
        check('Reindex does not duplicate unchanged chunks',op('index_job')['changed']==0)
        click('Проверка ответов');time.sleep(.3)
        fill('Проверочный вопрос','Скажи коротко: что такое SQLite?','textarea');click('Спросить')
        wait(lambda:api._workspace.snapshot({})['phase'] in ('done','error'),180)
        job=api._workspace.snapshot({});report['answer']=job
        check('Real Qwen response in playground',job['phase']=='done' and len(job['text'])>20)
        wait(lambda:js("[...document.querySelectorAll('button')].some(e=>e.textContent.trim()==='Спросить'&&!e.disabled)"))
        fill('Проверочный вопрос','Назови одно преимущество этой базы данных.','textarea');click('Спросить')
        wait(lambda:api._workspace.snapshot({})['phase']=='running' or len(api._workspace.dialogue)>=2)
        wait(lambda:api._workspace.snapshot({})['phase'] in ('done','error'),180)
        check('Second chat turn with context',api._workspace.snapshot({})['phase']=='done' and len(api._workspace.dialogue)>=2)
        wait(lambda:js("[...document.querySelectorAll('button')].some(e=>e.textContent.trim()==='Сбросить контекст'&&!e.disabled)"))
        click('Сбросить контекст');time.sleep(.3);check('Chat reset',not api._workspace.dialogue)
        (out/'persisted.json').write_text(json.dumps({'material':doc['id']}),encoding='utf-8')
        from tools.audit_runtime import snapshot
        report['runtime']=snapshot()
        check('Runtime imports and native libraries are portable',report['runtime']['ok'])
        report['ok']=True
    except Exception:report.update(ok=False,error=traceback.format_exc())
    finally:
        (out/'native-workspace.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        result_slot.update(report);window.destroy()
