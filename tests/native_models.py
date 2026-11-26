"""Actual WebView2 model UI on QA-only configuration and synthetic SQLite."""
import json
from pathlib import Path
import shutil
import time
import traceback
from unittest.mock import patch
import threading

from backend import model_paths as paths
from backend.storage import ROOT


def exercise(window, url, api, out, result_slot):
    out.mkdir(parents=True,exist_ok=True)
    report={'checks':[],'real_download':'Pinned Embedding config (266 bytes), existing pinned weights reused.'}
    original=paths.CONFIG.read_bytes() if paths.CONFIG.exists() else None
    from .qa_models import prepare
    model_store=prepare(out/'model-store')
    held=None
    def check(label,value):
        if not value:raise AssertionError(label)
        report['checks'].append(label)
    def js(code):return window.evaluate_js(code)
    def wait(predicate,seconds=40):
        end=time.monotonic()+seconds
        while time.monotonic()<end:
            if predicate():return
            time.sleep(.1)
        raise TimeoutError('Model manager UI timed out')
    def button(label):
        js('[...document.querySelectorAll("button")].find(e=>e.textContent.trim()==='+json.dumps(label)+')?.click()')
    def op(action,payload=None):
        value=api.models(action,payload or {})
        check('bridge '+action,value['ok'])
        return value['data']
    def screenshot(name):
        from System import Action
        from System.IO import FileStream, FileMode, FileAccess
        from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
        stream=FileStream(str(out/name),FileMode.Create,FileAccess.Write)
        tasks=[]
        window.native.webview.Invoke(Action(lambda:tasks.append(
            window.native.webview.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,stream))))
        tasks[0].Wait(10000)
        stream.Close()
    def choose(ids):
        job=op('download',{'ids':ids})
        wait(lambda:not api._models.active,120)
        return op('status')
    try:
        check('Native WebView loaded',window.events.loaded.wait(30))
        wait(lambda:js("document.body.innerText.includes('Python · SQLite · Подключено')"))
        empty=out/'absent-models'
        state=op('status')
        with patch.object(window,'create_file_dialog',return_value=(str(empty),)):
            op('directory')
        js('location.reload()')
        wait(lambda:js("!!document.querySelector('[aria-label=\"Первичная настройка моделей\"]')"))
        check('First launch without models offers components',op('status')['first_run'])
        button('Выбрать модели')
        wait(lambda:js("!!document.querySelector('[aria-label=\"Выбрать Whisper Small\"]')"))
        check('Five role groups shown',all(name in js('document.body.innerText') for name in (
            'Распознавание речи','Семантический поиск','Улучшение поиска','Генерация ответов','Дополнительные AI-возможности')))
        check('Missing directory safely created',empty.is_dir())
        js("document.querySelector('[aria-label=\"Выбрать Whisper Small\"]').click()")
        wait(lambda:js("[...document.querySelectorAll('button')].some(e=>e.textContent.includes('Скачать выбранные · 463.')&&!e.disabled)"))
        check('Selected download size is displayed',True)
        time.sleep(.2)
        screenshot('model-manager-empty.png')
        window.resize(800,650)
        time.sleep(.3)
        check('Model manager fits narrow window',js('document.documentElement.scrollWidth<=innerWidth+1'))
        screenshot('model-manager-800.png')
        window.resize(1200,900)
        button('Пропустить установку')
        button('Профили')
        wait(lambda:js("document.querySelector('.nav-item.active')?.innerText==='Профили'"))
        check('Profiles accessible without models',api.get_bootstrap()['ok'])
        button('Материалы')
        wait(lambda:js("document.querySelector('.nav-item.active')?.innerText==='Материалы'"))
        check('Materials accessible without models',len(api.list_materials()['data'])>=7)
        button('Настройки')
        wait(lambda:js("document.body.innerText.includes('Ключ Groq')"))
        check('Cloud credentials UI accessible without local models',True)
        readiness=api.check_interview_ready(api.get_bootstrap()['data']['active_id'])
        check('Local interview reports missing components',readiness['ok'] and not readiness['data']['ready'])
        check('Missing API key reports clear message',not op('cloud_check')['ok'])
        op('cloud_model',{'model':'openai/gpt-oss-120b'})
        check('Cloud selection persisted',op('status')['cloud_model']=='openai/gpt-oss-120b')
        # Actual supported model install with a small external request. The QA
        # model store contains the original, already-downloaded pinned weights.
        api._models.change_directory(str(model_store))
        item=paths.MODELS['qwen3-embedding']
        config=next(f for f in item['files'] if f['size']==266)
        target=model_store/config['path']
        held=out/'embedding-config-original'
        shutil.copy2(target,held)
        target.unlink()
        button('Модели')
        wait(lambda:js("document.querySelector('.nav-item.active')?.innerText==='Модели'"))
        section="[...document.querySelectorAll('.form-section')].find(e=>e.querySelector('h2')?.innerText==='Qwen3 Embedding 0.6B')"
        wait(lambda:js(section+"?.innerText.includes('Не установлена')"))
        js(section+".querySelector('button').click()")
        wait(lambda:api._models.active)
        wait(lambda:not api._models.active,120)
        state=op('status')
        embedding=next(m for m in state['models'] if m['id']=='qwen3-embedding')
        check('Real HTTPS install completes with pinned SHA-256',embedding['installed'] and embedding['verified'])
        check('Installed config matches original',target.read_bytes()==held.read_bytes())
        report['installed_job']=embedding['job']
        op('verify',{'ids':['qwen3-embedding']})
        wait(lambda:not api._models.active,120)
        check('Independent integrity action succeeds',api._models.verified['qwen3-embedding'])
        op('choose',{'id':'qwen3-embedding','active':False})
        import retrieval_local
        check('Deactivation changes the engine model',retrieval_local.EMBED_MODEL=='__voxen_disabled__')
        op('choose',{'id':'qwen3-embedding','active':True})
        check('Activation changes the engine model',retrieval_local.EMBED_MODEL==item['tag'])
        check('Active deletion rejected',not api.models('remove',{'id':item['id'],'confirmed':True})['ok'])
        paths.CONFIG.write_text('{broken',encoding='utf-8')
        check('Corrupt config is reported without crashing',bool(op('status')['config_error']))
        api._models.change_directory(str(model_store))
        # Close a real WebView2 while a cancellable transfer is running.
        from .test_models import entry
        from backend import model_download
        fixture=dict(paths.MODELS['qwen3-4b'])
        fixture.update(files=[entry()],role='stt')
        api._models.catalog=[fixture]
        api._models.by_id={fixture['id']:fixture}
        api._models.change_directory(str(out/'closing-models'))
        entered=threading.Event()
        def waiting(spec,part,stop,progress):
            entered.set()
            stop.wait(8)
            model_download.check_stop(stop)
        with patch.object(model_download,'fetch',side_effect=waiting):
            api._models.start([fixture['id']])
            check('Transfer started before native window close',entered.wait(5))
            window.destroy()
            wait(lambda:not api._models.active,12)
            check('Window close pauses transfer before exit',
                  api._models.jobs[fixture['id']]['phase']=='paused')
        report['ok']=True
    except Exception:
        report.update(ok=False,error=traceback.format_exc())
    finally:
        if api._models:
            api._models.close()
            if api._models.thread:api._models.thread.join(30)
        if held and held.exists():
            item=paths.MODELS['qwen3-embedding']
            target=model_store/next(f['path'] for f in item['files'] if f['size']==266)
            shutil.copy2(held,target)
        if original is None:paths.CONFIG.unlink(missing_ok=True)
        else:paths.CONFIG.write_bytes(original)
        paths.runtime_values()
        (out/'native-models.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        result_slot.update(report)
        window.destroy()
