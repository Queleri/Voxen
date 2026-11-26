"""Windows screen features for the existing pywebview window and legacy pipeline."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time

from .legacy import screen_capture, windows_ocr
from .legacy.global_hotkey import GlobalHotkey, MOD_ALT, MOD_CONTROL, VK_SPACE

MAX_PIXELS = 4_000_000
MAX_PNG = 3_500 * 1024
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


def virtual_screen():
    user32 = ctypes.windll.user32
    return tuple(int(user32.GetSystemMetrics(n)) for n in (76, 77, 78, 79))


def validate_region(rect):
    if not isinstance(rect, (tuple, list)) or len(rect) != 4 or any(type(n) is not int for n in rect):
        raise ValueError('Некорректная область экрана.')
    left, top, width, height = rect
    x, y, desktop_width, desktop_height = virtual_screen()
    if (width < 8 or height < 8 or width * height > MAX_PIXELS or
            left < x or top < y or left + width > x + desktop_width or top + height > y + desktop_height):
        raise ValueError('Область выходит за границы экрана или слишком велика (максимум 4 млн пикселей).')
    return tuple(rect)


def protect_window(window):
    """Apply WDA_EXCLUDEFROMCAPTURE only to our top-level HWND, with verification."""
    if os.name != 'nt':
        return {'supported': False, 'enabled': False, 'detail': 'Только Windows'}
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    hwnd = int(window.native.Handle.ToInt64())
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    owner = wintypes.DWORD()
    if not hwnd or user32.GetAncestor(hwnd, 2) != hwnd or not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner)) or owner.value != kernel32.GetCurrentProcessId():
        raise RuntimeError('Не удалось подтвердить собственное окно Voxen.')
    value = wintypes.DWORD()
    user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowDisplayAffinity.restype = wintypes.BOOL
    enabled = bool(user32.SetWindowDisplayAffinity(hwnd, 0x11) and
                   user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(value)) and value.value == 0x11)
    return {'supported': enabled, 'enabled': enabled,
            'detail': 'Защита окна включена' if enabled else 'Windows не подтвердила защиту окна'}


class ScreenController:
    def __init__(self, window, interview_getter, temp_key='test'):
        self.window = window
        self.interview_getter = interview_getter
        self.lock = threading.RLock()
        self.closed = False
        self.phase = 'ready'
        self.region = None
        self.token = None
        self.message = ''
        self.result = ''
        self.error = ''
        self.worker = None
        self.selector_process = None
        self.cancel_event = threading.Event()
        self.protection = {'supported': False, 'enabled': False, 'detail': 'Окно ещё не готово'}
        self.hotkey = None
        self.hotkey_error = ''
        import hashlib
        from .storage import ROOT
        self.temp_dir = ROOT / 'temp' / 'captures' / hashlib.sha256(temp_key.encode()).hexdigest()[:12]
        self.temp_dir.mkdir(parents=True,exist_ok=True)
        for old in self.temp_dir.glob('voxen-capture-*.png'):
            old.unlink(missing_ok=True)

    def initialize(self):
        try:
            self.protection = protect_window(self.window)
        except Exception as exc:
            logging.exception('Window display affinity failed')
            self.protection = {'supported': False, 'enabled': False, 'detail': str(exc)[:200]}

    def register_hotkey(self):
        with self.lock:
            if self.closed:
                raise ValueError('Окно закрывается.')
            if self.hotkey and self.hotkey.registered:
                return self.snapshot()
            self.hotkey = GlobalHotkey(self.begin_selection, modifiers=MOD_CONTROL | MOD_ALT,
                                       key=VK_SPACE, hotkey_id=0x56A2)
            if not self.hotkey.start():
                self.hotkey_error = 'Ctrl+Alt+Space занято другой программой. Используйте кнопку «Выбрать область».'
                self.hotkey = None
            else:
                self.hotkey_error = ''
            return self.snapshot()

    def unregister_hotkey(self):
        with self.lock:
            if self.hotkey:
                self.hotkey.stop()
                self.hotkey = None
            return self.snapshot()

    def snapshot(self):
        with self.lock:
            return {'phase': self.phase, 'region': list(self.region) if self.region else None,
                    'token': self.token, 'message': self.message, 'result': self.result,
                    'error': self.error, 'protection': dict(self.protection),
                    'hotkey': bool(self.hotkey and self.hotkey.registered),
                    'hotkey_error': self.hotkey_error, 'virtual_screen': list(virtual_screen())}

    def begin_selection(self):
        with self.lock:
            if self.closed or self.phase in ('opening', 'selecting', 'processing') or (self.worker and self.worker.is_alive()):
                return self.snapshot()
            self.phase, self.region, self.token = 'opening', None, None
            self.error = self.result = ''
            self.message = 'Выделите область мышью. Esc отменяет выбор.'
            self.cancel_event = threading.Event()
            self.worker = threading.Thread(target=self._select, name='VoxenScreenSelection', daemon=True)
            self.worker.start()
            return self.snapshot()

    def _select(self):
        rect = None
        failure = None
        try:
            self.window.hide()
            process = subprocess.Popen([sys.executable, '-m', 'backend.selection_helper'],
                                       cwd=str(Path(__file__).resolve().parents[1]),
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            with self.lock:
                self.selector_process = process
                if self.cancel_event.is_set():process.terminate()
            ready = process.stdout.readline().strip()
            if ready != 'READY' and not self.cancel_event.is_set():
                errors = process.stderr.read()
                raise RuntimeError('Не удалось открыть выбор области: ' + (errors.strip().splitlines()[-1] if errors.strip() else ready))
            with self.lock:
                if not self.cancel_event.is_set():self.phase = 'selecting'
            output, errors = process.communicate()
            if process.returncode and not self.cancel_event.is_set():
                raise RuntimeError('Не удалось выбрать область: ' + (errors.strip().splitlines()[-1] if errors.strip() else 'ошибка оверлея'))
            rect = validate_region(json.loads(output.strip())) if output.strip() and output.strip() != 'null' else None
        except Exception as exc:
            logging.exception('Screen selection failed')
            failure = str(exc)[:300]
        finally:
            with self.lock:
                self.selector_process = None
            try:self.window.show()
            except Exception:logging.exception('Failed to restore Voxen window after selection')
            with self.lock:
                if self.closed or self.cancel_event.is_set() or (rect is None and failure is None):
                    self.phase, self.message = 'cancelled', 'Выбор отменён.'
                elif failure is not None:
                    self.phase, self.error = 'error', failure
                else:
                    self.region, self.token = rect, secrets.token_urlsafe(24)
                    self.phase, self.message = 'selected', 'Область выбрана. Подтвердите захват.'

    def cancel(self):
        with self.lock:
            if self.phase in ('opening', 'selecting'):
                self.cancel_event.set()
                if self.selector_process and self.selector_process.poll() is None:
                    self.selector_process.terminate()
            elif self.phase == 'selected':
                self.region = self.token = None
                self.phase, self.message = 'cancelled', 'Захват отменён.'
            elif self.phase == 'processing':
                raise ValueError('Обработка уже началась. Дождитесь результата.')
            return self.snapshot()

    def confirm(self, token, operation, allow_cloud=False):
        with self.lock:
            if self.phase != 'selected' or type(token) is not str or token != self.token:
                raise ValueError('Область не выбрана или подтверждение устарело.')
            if operation not in ('ocr', 'vision') or type(allow_cloud) is not bool:
                raise ValueError('Некорректная операция захвата.')
            engine = self.interview_getter() if operation == 'vision' else None
            if operation == 'vision':
                if engine is None or engine.phase not in ('starting', 'listening'):
                    raise ValueError('Для Vision сначала запустите интервью.')
                if getattr(engine, 'session_provider', 'local') == 'groq' and not allow_cloud:
                    raise ValueError('Для отправки снимка в Groq требуется явное согласие.')
            rect = validate_region(self.region)
            self.phase, self.message = 'processing', 'Обрабатываю выбранную область…'
            self.error = self.result = ''
            self.region = self.token = None
            self.worker = threading.Thread(target=self._process, args=(rect, operation, engine),
                                           name='VoxenScreenProcessing', daemon=True)
            self.worker.start()
            return self.snapshot()

    def _process(self, rect, operation, engine):
        path = None
        transferred = False
        try:
            with tempfile.NamedTemporaryFile(prefix='voxen-capture-', suffix='.png', dir=self.temp_dir, delete=False) as temp:
                path = Path(temp.name)
            self.window.hide()
            time.sleep(.15)
            screen_capture.capture_png(path, *rect)
            data = path.read_bytes()
            if len(data) > MAX_PNG or data[:8] != PNG_SIGNATURE or len(data) < 24:
                raise ValueError('Снимок слишком большой или имеет неверный формат PNG.')
            if operation == 'ocr':
                result = windows_ocr.extract(path)
                with self.lock:
                    self.phase, self.result, self.message = 'done', result[:12000], 'Текст распознан локально.'
            else:
                with engine._lock:
                    if engine.phase not in ('starting', 'listening'):
                        raise ValueError('Интервью завершилось до отправки снимка.')
                    engine.enqueue_question('Что изображено на выбранной области экрана?', engine.session_id,
                                            False, str(path))
                    transferred = True
                with self.lock:
                    self.phase, self.result, self.message = 'done', 'Снимок добавлен в очередь интервью.', 'Ответ появится в истории интервью.'
        except Exception as exc:
            logging.exception('Screen processing failed (image content is never logged)')
            with self.lock:
                self.phase, self.error = 'error', str(exc)[:300]
        finally:
            if path and not transferred:
                path.unlink(missing_ok=True)
            try:self.window.show()
            except Exception:logging.exception('Failed to restore Voxen window after capture')

    def window_action(self, action):
        if action == 'minimize':self.window.minimize()
        elif action == 'restore':self.window.restore(); self.window.show()
        elif action == 'show':self.window.show()
        elif action == 'hide':
            if not self.hotkey or not self.hotkey.registered:
                raise ValueError('Сначала включите Ctrl+Alt+Space для возврата к скрытому окну.')
            self.window.hide()
        else:raise ValueError('Неизвестное действие окна.')
        return self.snapshot()

    def shutdown(self):
        with self.lock:
            self.closed = True
            self.cancel_event.set()
            if self.selector_process and self.selector_process.poll() is None:
                self.selector_process.terminate()
            self.unregister_hotkey()
        worker = self.worker
        if worker and worker.is_alive() and worker is not threading.current_thread():worker.join(1)

    @property
    def active(self):
        with self.lock:
            return self.phase in ('opening', 'selecting', 'processing') or bool(self.worker and self.worker.is_alive())
