"""Real WebView2, Win32 selection/hotkey and Windows OCR on an isolated QA DB."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback


def fixture_origin(screen):
    """Use the available pointer area without releasing another app's clip."""
    from ctypes import wintypes as w
    user=ctypes.WinDLL('user32',use_last_error=True)
    clip=w.RECT()
    if not user.GetClipCursor(ctypes.byref(clip)):raise ctypes.WinError(ctypes.get_last_error())
    x,y,width,height=screen
    additional=user.GetSystemMetrics(80)>1
    left=x+(width//2 if additional else 80);top=y+180
    if not(clip.left<=left and left+600<=clip.right and clip.top<=top and top+180<=clip.bottom):
        left=max(x,clip.left)+80;top=max(y,clip.top)+180;additional=False
    if left+600>clip.right or top+180>clip.bottom:raise RuntimeError('Pointer clip is too small for a safe QA fixture')
    return left,top,{'pointer_clip':[clip.left,clip.top,clip.right,clip.bottom],
                     'additional_monitor_tested':additional,'pointer_clip_changed':False}


def drag_region(x1, y1, x2, y2):
    """Send position/button endpoints together, allowing the overlay to process down."""
    from ctypes import wintypes as w
    class Mouse(ctypes.Structure):
        _fields_=[('x',w.LONG),('y',w.LONG),('data',w.DWORD),('flags',w.DWORD),
                  ('time',w.DWORD),('extra',ctypes.c_size_t)]
    class Input(ctypes.Structure):
        _fields_=[('type',w.DWORD),('mouse',Mouse)]
    user=ctypes.WinDLL('user32',use_last_error=True)
    user.SendInput.argtypes=[w.UINT,ctypes.POINTER(Input),ctypes.c_int]
    user.SendInput.restype=w.UINT
    left,top,width,height=[user.GetSystemMetrics(n) for n in (76,77,78,79)]
    events=(Input*2)()
    for event,(x,y,button) in zip(events,((x1,y1,2),(x2,y2,4))):
        if not(left<=x<left+width and top<=y<top+height):raise ValueError('QA drag outside virtual desktop')
        event.type=0
        event.mouse=Mouse(round((x-left)*65535/(width-1)),round((y-top)*65535/(height-1)),
                          0,0xC001|button,0,0)
    if user.SendInput(1,ctypes.pointer(events[0]),ctypes.sizeof(Input))!=1:raise ctypes.WinError(ctypes.get_last_error())
    time.sleep(.1)
    if user.SendInput(1,ctypes.pointer(events[1]),ctypes.sizeof(Input))!=1:
        user.mouse_event(4,0,0,0,0)
        raise ctypes.WinError(ctypes.get_last_error())


def exercise(window, url, api, out, result_slot):
    out.mkdir(parents=True, exist_ok=True)
    report = {'checks': [], 'process_id': os.getpid(), 'device_dpi': None}
    fixture_process = None
    screen = api._screen

    def check(name, truth):
        if not truth:
            raise AssertionError(name)
        report['checks'].append(name)

    def state():
        return api.get_screen_state()['data']

    def wait_phase(phase, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            current = state()
            if current['phase'] in phase:
                return current
            time.sleep(.1)
        raise TimeoutError(f'Screen state did not reach {phase}: {state()}')

    def drag(x1, y1, x2, y2):
        drag_region(x1,y1,x2,y2)

    def key(vk, up=False):
        ctypes.windll.user32.keybd_event(vk, 0, 2 if up else 0, 0)

    def screenshot(name):
        from System import Action
        from System.IO import FileStream, FileMode, FileAccess
        from Microsoft.Web.WebView2.Core import CoreWebView2CapturePreviewImageFormat
        stream = FileStream(str(out/name), FileMode.Create, FileAccess.Write)
        tasks = []
        window.native.webview.Invoke(Action(lambda: tasks.append(window.native.webview.CoreWebView2.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream))))
        if not tasks[0].Wait(10000):raise TimeoutError('WebView2 screenshot timed out')
        stream.Close()

    try:
        check('WebView2 loaded', window.events.loaded.wait(25))
        for _ in range(100):
            if window.evaluate_js("document.body.innerText.includes('Python · SQLite · Подключено')"):
                break
            time.sleep(.1)
        check('React and bridge ready', window.evaluate_js("document.body.innerText.includes('Python · SQLite · Подключено')"))
        from System import Action
        window.native.webview.Invoke(Action(lambda: report.update(device_dpi=int(window.native.DeviceDpi))))
        check('Hotkey inactive outside interview page', not state()['hotkey'])
        window.evaluate_js("Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='Запуск интервью')?.click()")
        for _ in range(50):
            if state()['hotkey']:break
            time.sleep(.1)
        initial = state()
        report['virtual_screen'] = initial['virtual_screen']
        configured=api.workspace('save_settings',{'hide_capture':'1'})
        check('QA capture protection configured',configured['ok'])
        initial=state()
        check('Own HWND protection verified', initial['protection']['enabled'])
        check('Screenshot hotkey registered', initial['hotkey'])
        check('Only expected screen methods exported', all(hasattr(api, name) for name in (
              'get_screen_state', 'select_screen_region', 'cancel_screen_capture',
              'confirm_screen_capture', 'register_screen_hotkey', 'unregister_screen_hotkey')))

        target_x,target_y,placement=fixture_origin(initial['virtual_screen'])
        report.update(placement)
        fixture_process = subprocess.Popen([sys.executable, str(Path(__file__).with_name('ocr_fixture.py')),
                                            str(target_x), str(target_y)], stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True)
        check('Native OCR target visible', fixture_process.stdout.readline().strip() == 'READY')
        time.sleep(.5)

        check('Start real region selector', api.select_screen_region()['ok'])
        wait_phase({'selecting'})
        time.sleep(.25)
        drag(target_x + 20, target_y + 20, target_x + 570, target_y + 150)
        selected = wait_phase({'selected', 'error'}, 10)
        report['selected_region'] = selected.get('region')
        check('Mouse selection completed', selected['phase'] == 'selected')
        expected=(target_x+20,target_y+20,550,130)
        check('Selected coordinates match the synthetic target',all(abs(a-b)<=2 for a,b in zip(selected['region'],expected)))
        if placement['additional_monitor_tested']:
            check('Second monitor coordinates retained',selected['region'][0]>=target_x)
        check('Invalid confirmation token rejected', not api.confirm_screen_capture('bad', 'ocr', False)['ok'])
        check('No screenshot before confirmation', not list(screen.temp_dir.glob('voxen-capture-*.png')))
        confirmed = api.confirm_screen_capture(selected['token'], 'ocr', False)
        check('Explicit OCR confirmation accepted', confirmed['ok'] and confirmed['data']['phase'] == 'processing')
        processed = wait_phase({'done', 'error'}, 65)
        report['ocr_result'] = processed['result']
        report['ocr_error'] = processed['error']
        check('Windows OCR read real captured pixels', processed['phase'] == 'done' and '4827' in processed['result'])
        check('Temporary image removed after OCR', not list(screen.temp_dir.glob('voxen-capture-*.png')))
        for _ in range(40):
            if window.evaluate_js("document.querySelector('.screen-tools')?.innerText.includes('VOXEN TEST 4827')"):
                break
            time.sleep(.1)
        check('React displays real OCR result', window.evaluate_js("document.querySelector('.screen-tools')?.innerText.includes('VOXEN TEST 4827')"))
        screenshot('screen-ocr-result.png')
        fixture_process.terminate()
        fixture_process.wait(3)
        fixture_process = None

        check('Second selection starts', api.select_screen_region()['ok'])
        wait_phase({'selecting'})
        time.sleep(.5)
        key(0x1B)
        key(0x1B, True)
        cancelled = wait_phase({'cancelled', 'error'}, 10)
        check('Escape cancels selection', cancelled['phase'] == 'cancelled')

        # A registered Win32 hotkey must work after minimize and restore.
        check('Native minimize succeeds', api.window_action('minimize')['ok'])
        time.sleep(.2)
        check('Native restore succeeds', api.window_action('restore')['ok'])
        key(0x11); key(0x12); key(0x20); key(0x20, True); key(0x12, True); key(0x11, True)
        hotkey_state = wait_phase({'selecting', 'selected'}, 5)
        check('Ctrl+Alt+Space opens selector after restore', hotkey_state['phase'] == 'selecting')
        check('Cancel command reaches native overlay', api.cancel_screen_capture()['ok'])
        wait_phase({'cancelled'}, 10)
        check('Hotkey unregisters', api.unregister_screen_hotkey()['data']['hotkey'] is False)
        check('Hotkey registers once again', api.register_screen_hotkey()['data']['hotkey'] is True)
        check('No duplicate hotkey on repeated registration', api.register_screen_hotkey()['data']['hotkey'] is True)
        hwnd = int(window.native.Handle.ToInt64())
        check('Native hide succeeds', api.window_action('hide')['ok'])
        time.sleep(.2)
        check('Own window really hidden', not ctypes.windll.user32.IsWindowVisible(hwnd))
        key(0x11); key(0x12); key(0x20); key(0x20, True); key(0x12, True); key(0x11, True)
        wait_phase({'selecting'}, 5)
        api.cancel_screen_capture()
        wait_phase({'cancelled'}, 10)
        check('Hotkey restores hidden window', bool(ctypes.windll.user32.IsWindowVisible(hwnd)))

        # Capture the actual rendered React page with its OCR result and status.
        screenshot('screen-tools.png')
        check('WebView2 screenshots created', (out/'screen-ocr-result.png').is_file() and (out/'screen-tools.png').is_file())
        report['ok'] = True
    except Exception:
        report['ok'] = False
        report['error'] = traceback.format_exc()
    finally:
        if fixture_process is not None and fixture_process.poll() is None:
            fixture_process.terminate()
            fixture_process.wait(5)
        screen.shutdown()
        (out/'native-screen.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        result_slot.update(report)
        window.destroy()
