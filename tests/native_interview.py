"""Real WebView2 + real WASAPI/Whisper/Qwen integration on an isolated QA database.

Replays the explicit synthetic test question through the default playback device.
No fake responses, model patches, production database writes, or injected transcript.
"""
from contextlib import closing
import argparse
import ctypes
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.audit_runtime import forbid_old_resources,snapshot
forbid_old_resources()
from backend.bridge import Bridge
from backend.storage import DB
from desktop import start_assets

parser=argparse.ArgumentParser()
parser.add_argument('--out',type=Path,default=ROOT/'evidence'/'stage2'/'acceptance')
parser.add_argument('--screen-vision',action='store_true')
parser.add_argument('--qa-output-device',type=int,help='Play only the synthetic WAV on this WASAPI output and capture its matching loopback.')
args=parser.parse_args()
OUT=args.out.resolve()
if not OUT.is_relative_to((ROOT/'evidence').resolve()):
    parser.error('Каталог QA-прогона должен находиться внутри evidence.')
OUT.mkdir(parents=True,exist_ok=True)
QA=OUT/'native-qa.sqlite3'
# A dedicated QA file; explicit name, never replace the experimental user database.
if QA.exists():
    raise RuntimeError('QA database already exists; choose a new evidence run before retrying.')
with QA.open('xb'):
    pass
with closing(sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True)) as source,closing(sqlite3.connect(QA)) as target: source.backup(target)
api=Bridge(QA)
qa_output=None
if args.qa_output_device is not None:
    import pyaudiowpatch as pa
    with pa.PyAudio() as audio:
        qa_output=audio.get_device_info_by_index(args.qa_output_device)
        host=audio.get_host_api_info_by_type(pa.paWASAPI)
        if qa_output['hostApi']!=host['index'] or not qa_output['maxOutputChannels']:
            raise ValueError('QA output must be a real WASAPI playback device.')
        loopback=audio.get_wasapi_loopback_analogue_by_dict(qa_output)
        api._store.set('audio_device',str(loopback['index']))
material=api._store.save_doc('Технический банк','QA · Структура в 1С',
    'Вопрос: Что такое структура в языке программирования 1С?\n'
    'Ответ: Структура в 1С — коллекция пар ключ–значение. Ключ — строка, '
    'значение может иметь любой тип. Используется для хранения набора именованных значений.')
created=api.save_profile({'name':'QA · Локальное интервью','role':'Junior 1С-разработчик','model':'local',
    'primary':[material],'shared':[],'terms':['1С','структура','соответствие'],'length':'Коротко'})
assert created['ok'],created
api.activate_profile(created['data']['saved_id'])
server,url=start_assets()
import webview
from backend.windows_identity import set_process_identity,apply_window
set_process_identity()
window=webview.create_window('Voxen · Проверка интервью',url,js_api=api,width=1200,height=900,
                            min_size=(680,540),background_color='#0c0c0c')
screen=api._attach_window(window)
window.events.before_show += screen.initialize
window.events.before_show += lambda:apply_window(window)
report={'checks':[],'screenshots':[],'errors':[]}
playback_stop=threading.Event()
playback_thread=None

def play_fixture():
    import numpy as np
    import pyaudiowpatch as pa
    import wave
    with wave.open(str(ROOT/'tests/fixtures/question.wav'),'rb') as source:
        assert source.getsampwidth()==2
        samples=np.frombuffer(source.readframes(source.getnframes()),dtype=np.int16).reshape(-1,source.getnchannels()).mean(axis=1)
        source_rate=source.getframerate()
    rate=int(qa_output['defaultSampleRate'])
    channels=min(2,int(qa_output['maxOutputChannels']))
    mono=np.interp(np.arange(round(len(samples)*rate/source_rate))*source_rate/rate,np.arange(len(samples)),samples)
    mono=np.concatenate([mono,np.zeros(rate*2)]).astype(np.int16)
    frames=np.repeat(mono[:,None],channels,axis=1)
    with pa.PyAudio() as audio:
        with audio.open(format=pa.paInt16,channels=channels,rate=rate,output=True,
                        output_device_index=int(qa_output['index'])) as stream:
            for start in range(0,len(frames),round(rate*.032)):
                if playback_stop.is_set():break
                stream.write(frames[start:start+round(rate*.032)].tobytes())

def exercise():
    global playback_thread
    def js(code): return window.evaluate_js(code)
    def check(name,ok):
        if not ok: raise AssertionError(name)
        report['checks'].append(name); print('PASS '+name,flush=True)
    def wait(predicate,timeout=30):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if predicate(): return
            time.sleep(.1)
        raise TimeoutError('Timed out waiting for UI / engine')
    def button(label):
        return js(f"Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==={json.dumps(label)})?.click();true")
    def screenshot(name):
        from System import Action
        from System.IO import FileStream,FileMode,FileAccess
        from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
        stream=FileStream(str(OUT/name),FileMode.Create,FileAccess.Write)
        tasks=[]
        window.native.webview.Invoke(Action(lambda:tasks.append(window.native.webview.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,stream))))
        if not tasks[0].Wait(10000): raise TimeoutError('Screenshot timeout')
        stream.Close(); report['screenshots'].append(name)
    def layout(label):
        values=js('''(()=>{const d=document.documentElement;return {width:innerWidth,height:innerHeight,
          overflow:d.scrollWidth>innerWidth+1,buttons:[...document.querySelectorAll('button')].filter(e=>e.getClientRects().length&&e.getBoundingClientRect().right>innerWidth+1).map(e=>e.textContent)}})()''')
        report.setdefault('layouts',{})[label]=values
        check(label+' no horizontal overflow',not values['overflow'] and not values['buttons'])
    try:
        wait(lambda:window.events.loaded.is_set())
        wait(lambda:js("document.body.innerText.includes('Python · SQLite · Подключено')"))
        button('Запуск интервью')
        wait(lambda:js("document.body.innerText.includes('Проверить готовность')"))
        wait(lambda:api._interview is not None)
        check('No Tkinter loaded','tkinter' not in sys.modules)
        button('Проверить готовность')
        wait(lambda:js("[...document.querySelectorAll('button')].some(b=>b.textContent.trim()==='Начать интервью'&&!b.disabled)"),60)
        screenshot('launch-1200.png');layout('launch 1200x900')
        for width,height in ((960,720),(680,540)):
            window.resize(width,height);time.sleep(.5);layout(f'launch {width}x{height}');screenshot(f'launch-{width}.png')
        window.resize(1200,900);time.sleep(.3)
        button('Начать интервью')
        wait(lambda:api._interview.phase=='listening',60)
        check('Real Session capture thread alive',api._interview.session.capture_thread.is_alive())
        check('Real Session consumer thread alive',api._interview.session.consumer_thread.is_alive())
        check('Profile writes locked',not api.activate_profile(created['data']['saved_id'])['ok'])
        # The UI must remain responsive while the real engines work.
        js('window.qaTicks=0;window.qaTimer=setInterval(()=>window.qaTicks++,50)')
        import winsound
        speech_start=time.monotonic()
        if qa_output is None:
            winsound.PlaySound(str(ROOT/'tests/fixtures/question.wav'),winsound.SND_FILENAME|winsound.SND_ASYNC)
        else:
            report['qa_audio']={'output':qa_output['name'],'loopback':api._store.get('audio_device'),'system_default_changed':False}
            playback_thread=threading.Thread(target=play_fixture,name='VoxenQAPlayback',daemon=True)
            playback_thread.start()
        wait(lambda:bool(api._interview.rows),180)
        report['recognized_question']=api._interview.rows[0]['question']
        check('Real STT produced question',len(report['recognized_question'])>3)
        check('Synthetic question recognized', 'структур' in report['recognized_question'].lower())
        # Poll DOM, not backend, to prove a visible partial answer while generating.
        wait(lambda:js("[...document.querySelectorAll('.interview-answer')].some(e=>e.innerText.includes('Формируется ответ')&&!e.innerText.includes('Ожидаю текст модели'))"),180)
        report['first_visible_from_playback_ms']=round((time.monotonic()-speech_start)*1000)
        check('Visible text before generation finishes',api._interview.busy)
        screenshot('streaming-1200.png')
        check('Browser timer responsive during inference',js('window.qaTicks')>10)
        window.resize(960,720);time.sleep(.3);layout('active 960x720');screenshot('active-960.png')
        window.resize(680,540);time.sleep(.3);layout('active 680x540');screenshot('active-680.png')
        window.resize(1200,900)
        wait(lambda:not api._interview.busy,180)
        row=dict(api._interview.rows[0]);report['answer_state']=row['state'];report['answer']=row['answer']
        check('Real model completed',row['state']=='complete' and len(row['answer'])>10)
        saved=api.get_interview_history(api._interview.session_id)['data'][0]
        check('Final streamed text persisted unchanged',saved['answer']==row['answer'])
        check('Visible chunk acknowledgement recorded',bool(api._store.get('last_request_to_first_visible_ms','')))
        report['timings']={k:api._store.get(k,'') for k in ('last_request_to_first_visible_ms','last_utterance_to_first_visible_ms','last_request_to_first_chunk_ms','last_generation_total_ms')}
        if args.screen_vision:
            from tests.native_screen import fixture_origin
            tx,ty,placement=fixture_origin(screen.snapshot()['virtual_screen'])
            report['vision_fixture_placement']=placement
            fixture=subprocess.Popen([sys.executable,str(ROOT/'tests'/'ocr_fixture.py'),str(tx),str(ty)],
                                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
            try:
                check('Vision target visible',fixture.stdout.readline().strip()=='READY')
                selected=api.select_screen_region()
                check('Vision region selection starts',selected['ok'])
                wait(lambda:screen.snapshot()['phase']=='selecting',10)
                time.sleep(.25)
                from tests.native_screen import drag_region
                drag_region(tx+20,ty+20,tx+570,ty+150)
                wait(lambda:screen.snapshot()['phase'] in ('selected','error'),15)
                choice=screen.snapshot()
                check('Vision area chosen',choice['phase']=='selected')
                confirmation=api.confirm_screen_capture(choice['token'],'vision',False)
                check('Local Vision confirmed without cloud consent',confirmation['ok'])
                wait(lambda:screen.snapshot()['phase'] in ('done','error'),30)
                check('Image queued through real bridge',screen.snapshot()['phase']=='done')
                wait(lambda:len(api._interview.rows)>=2,20)
                # Production permits 240s for Vision, then OCR/text fallback.
                # The QA deadline must cover that existing chain, not expire
                # at the exact instant the first production request times out.
                wait(lambda:len(api._interview.rows)>=2 and api._interview.rows[-1]['state'] in ('complete','error'),510)
                vision=dict(api._interview.rows[-1])
                report['vision']={'state':vision['state'],'answer':vision['answer'],
                                  'fallback_detail':api._store.get('last_cloud_error','')}
                check('Real local Vision or OCR fallback completed',vision['state']=='complete' and len(vision['answer'])>10)
                check('Vision answer persisted',any(a['id']==vision['id'] and a['state']=='complete' for a in api.get_interview_history(api._interview.session_id)['data']))
                screenshot('vision-answer.png')
            finally:
                fixture.terminate();fixture.wait(5)
        button('Завершить интервью')
        wait(lambda:api._interview.phase=='finished',60)
        check('Capture released and session saved',api._interview.session is None and api._interview._lease is None)
        screenshot('finished-1200.png')
        wait(lambda:js("[...document.querySelectorAll('button')].some(b=>b.textContent.trim()==='Главная'&&!b.disabled)"))
        button('Главная');wait(lambda:js("document.body.innerText.includes('История интервью')"))
        wait(lambda:js("document.querySelector('.history-session')!==null"))
        js("document.querySelector('.history-session')?.click()")
        wait(lambda:js("document.querySelector('.interview-answer')!==null"))
        screenshot('history-1200.png');layout('history 1200x900')
        check('History renders real answer',row['answer'].replace('**','')[:25] in js('document.body.innerText'))
        # Microphone lifecycle, without submitting ambient speech to generation.
        setup=api.get_interview_setup()['data']
        mic=next((d for d in setup['devices'] if d['label'].startswith('Микрофон:') and 'G435' in d['label']),None)
        if mic:
            result=api.start_interview(dict(profile_id=created['data']['saved_id'],scenario=setup['scenarios'][0],device=mic['id'],mode='По клавишам'))
            check('Real microphone session starts',result['ok'])
            wait(lambda:api._interview.phase=='listening',30);time.sleep(.3)
            api.finish_interview();wait(lambda:api._interview.phase=='finished',60)
            check('Microphone released',not api._interview.errors and api._interview._lease is None)
        report['runtime']=snapshot()
        check('Runtime isolation audit',report['runtime']['ok'])
        report['ok']=True
    except Exception:
        report['errors'].append(traceback.format_exc());report['ok']=False
        print(report['errors'][-1],flush=True)
        try:screenshot('failure.png')
        except Exception:pass
    finally:
        playback_stop.set()
        if playback_thread:playback_thread.join(5)
        screen.shutdown()
        if api._interview is not None:
            api._interview.finish()
            deadline=time.monotonic()+200
            while api._interview.active and time.monotonic()<deadline:time.sleep(.1)
            if not api._interview.active:api._interview.dispose()
        (OUT/'native-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        window.destroy()

try:webview.start(exercise,gui='edgechromium',debug=False,private_mode=True,icon=str(ROOT/'voxen.ico'))
finally:server.shutdown();server.server_close()
raise SystemExit(not report.get('ok'))
