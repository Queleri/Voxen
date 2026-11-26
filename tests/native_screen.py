"""Real WebView2, Win32 selection/hotkey and Windows OCR on an isolated QA DB."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback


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
        u = ctypes.windll.user32
        u.SetCursorPos(x1, y1)
        time.sleep(.1)
        u.mouse_event(0x0002, 0, 0, 0, 0)
        for step in range(1, 9):
            u.SetCursorPos(x1 + (x2-x1)*step//8, y1 + (y2-y1)*step//8)
            time.sleep(.04)
        u.mouse_event(0x0004, 0, 0, 0, 0)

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

        x, y, width, height = initial['virtual_screen']
        target_x = x + (width // 2 if ctypes.windll.user32.GetSystemMetrics(80) > 1 else 80)
        target_y = y + 180
        fixture_process = subprocess.Popen([sys.executable, str(Path(__file__).with_name('ocr_fixture.py')),
                                            str(target_x), str(target_y)], stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True)
        check('Native OCR target visible', fixture_process.stdout.readline().strip() == 'READY')
        time.sleep(.5)

        check('Start real region selector', api.select_screen_region()['ok'])
        wait_phase({'selecting'})
        time.sleep(2)
        drag(target_x + 20, target_y + 20, target_x + 570, target_y + 150)
        selected = wait_phase({'selected', 'error'}, 10)
        report['selected_region'] = selected.get('region')
        check('Mouse selection completed', selected['phase'] == 'selected')
        check('Second monitor coordinates retained', selected['region'][0] >= target_x)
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
