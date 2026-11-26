"""Close the real WebView2 window while a QA OCR worker is still running."""
import ctypes
import json
import os
import threading
import time
import traceback
from unittest.mock import patch

from backend import screen as screen_module


def exercise(window, url, api, out, result_slot):
    out.mkdir(parents=True, exist_ok=True)
    report = {'checks': [], 'process_id': os.getpid()}
    entered = threading.Event()
    release = threading.Event()
    screen = api._screen

    def check(name, truth):
        if not truth:raise AssertionError(name)
        report['checks'].append(name)

    def delayed_ocr(path):
        entered.set()
        if not release.wait(12):raise TimeoutError('QA OCR release timed out')
        return 'QA close after OCR'

    try:
        check('WebView2 loaded', window.events.loaded.wait(25))
        deadline = time.monotonic() + 10
        while not window.evaluate_js("document.body.innerText.includes('Python · SQLite · Подключено')") and time.monotonic() < deadline:
            time.sleep(.1)
        check('React bridge ready', window.evaluate_js("document.body.innerText.includes('Python · SQLite · Подключено')"))
        window.evaluate_js("Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='Запуск интервью')?.click()")
        deadline = time.monotonic() + 8
        while not screen.snapshot()['hotkey'] and time.monotonic() < deadline:
            time.sleep(.1)
        check('Interview hotkey active before close', screen.snapshot()['hotkey'])
        with screen.lock:
            screen.phase = 'selected'
            screen.region = (100, 100, 300, 120)
            screen.token = 'qa-close-token'
        hwnd = int(window.native.Handle.ToInt64())
        with patch.object(screen_module.windows_ocr, 'extract', side_effect=delayed_ocr):
            confirmed = api.confirm_screen_capture('qa-close-token', 'ocr', False)
            check('QA capture confirmed', confirmed['ok'])
            check('OCR worker reached processing', entered.wait(10))
            check('WM_CLOSE posted to own HWND', bool(ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)))
            deadline = time.monotonic() + 8
            while not screen.closed and time.monotonic() < deadline:
                time.sleep(.1)
            check('Close handler entered while OCR pending', screen.closed and screen.active)
            check('Window stays alive until OCR completes', bool(ctypes.windll.user32.IsWindow(hwnd)))
            check('Hotkey released during close', not screen.snapshot()['hotkey'])
        report['ok'] = True
    except Exception:
        report['ok'] = False
        report['error'] = traceback.format_exc()
    finally:
        result_slot.update(report)
        (out/'native-close.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        release.set()
        if not report['ok']:
            screen.shutdown()
            window.destroy()
