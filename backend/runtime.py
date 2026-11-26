"""Bind the legacy engine to bundled portable resources without importing Tk."""
import hashlib
import importlib
import json
from pathlib import Path
import sys
import threading
from .storage import ROOT, LIVE
from .legacy import core

_lock = threading.Lock()
_loaded = False

def load():
    global _loaded
    with _lock:
        if _loaded:
            return
        # Bundled CPython packages; no external virtual environment.
        packages = ROOT / 'runtime' / 'python' / 'Lib' / 'site-packages'
        if packages.is_dir() and str(packages) not in sys.path:
            sys.path.append(str(packages))
        legacy = ROOT / 'backend' / 'legacy'
        if str(legacy) not in sys.path:
            sys.path.insert(0, str(legacy))
        if 'core' in sys.modules and sys.modules['core'] is not core:
            raise RuntimeError('Обнаружен несовместимый экземпляр движка Voxen.')
        sys.modules['core'] = core
        core.ROOT = ROOT
        core.ASSET_ROOT = LIVE
        from . import services
        services.configure(core)
        audio = importlib.import_module('audio_local')
        audio.ROOT = LIVE  # Bundled runtime; model selection is applied below.
        importlib.import_module('session_local')
        retrieval=importlib.import_module('retrieval_local')
        retrieval.RERANK_URL='http://127.0.0.1:'+str(services.port())
        from . import model_paths
        model_paths.runtime_values()
        _loaded = True


class AudioLease:
    """Share the original app's single-instance mutex for the capture lifetime."""
    def __init__(self):
        self.handle = None

    def acquire(self):
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.windll.kernel32
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel.CreateMutexW.restype = wintypes.HANDLE
        name = 'Local\\Voxen-' + hashlib.sha256(str(LIVE).lower().encode()).hexdigest()[:16]
        handle = kernel.CreateMutexW(None, False, name)
        if not handle:
            raise RuntimeError('Не удалось зарезервировать аудиосистему.')
        existed = kernel.GetLastError() == 183
        self.handle = handle
        if existed:
            self.release()
            raise ValueError('Закройте старую версию Voxen: она уже использует рабочий движок.')

    def release(self):
        if self.handle:
            import ctypes
            from ctypes import wintypes
            ctypes.windll.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            ctypes.windll.kernel32.CloseHandle(self.handle)
            self.handle = None


def components(store, mode):
    """Real readiness, not a guarantee of future cloud/network availability."""
    load()
    rows = []
    try:
        import numpy
        import pyaudiowpatch
        from faster_whisper.vad import get_vad_model
        get_vad_model()
        rows.append(dict(id='audio', label='Захват звука и VAD', ready=True, detail='Локальные компоненты доступны'))
    except Exception as exc:
        rows.append(dict(id='audio', label='Захват звука и VAD', ready=False, detail=str(exc)[:300]))
    from . import model_paths
    whisper_item = model_paths.selected('stt')
    whisper = bool(whisper_item and model_paths.present(whisper_item) and
                   (LIVE / 'models' / 'whisper-small' / 'model.bin').is_file()) if LIVE != ROOT else bool(
                       whisper_item and model_paths.present(whisper_item))
    rows.append(dict(id='whisper', label='Whisper Small', ready=whisper,
                     detail='Локальная модель установлена' if whisper else 'Установите Whisper Small в разделе «Модели».'))
    try:
        llm_item = model_paths.selected('llm')
        local = bool(llm_item and model_paths.present(llm_item) and core.ready())
        rows.append(dict(id='qwen', label='Локальная Qwen', ready=local,
                         detail=core.MODEL if local else 'Установите и активируйте Qwen3 в разделе «Модели» либо выберите облачный профиль.'))
    except Exception as exc:
        rows.append(dict(id='qwen', label='Локальная Qwen', ready=False, detail=str(exc)[:300]))
    if mode != 'local':
        import cloud_groq
        from urllib.request import Request, urlopen
        try:
            key = cloud_groq.api_key(store)
            if not key:
                raise ValueError('Добавьте Groq API-ключ или выберите локальный профиль.')
            # Connectivity/auth check only; no generation and no audio/documents sent.
            with urlopen(Request(cloud_groq.API + '/models', headers=cloud_groq.headers(key)), timeout=5) as response:
                available = {m['id'] for m in json.load(response).get('data', [])}
            model = 'openai/gpt-oss-120b' if mode == 'fast' else 'qwen/qwen3.6-27b'
            choice = model_paths.configuration()[0]['cloud_model']
            if choice != 'profile':
                model = choice
            stt = 'whisper-large-v3-turbo' if mode == 'fast' else 'whisper-large-v3'
            ready = model in available and stt in available
            rows.append(dict(id='groq', label='Groq · ' + model, ready=ready,
                             detail='API доступен, модели найдены' if ready else 'Выбранные модели не найдены; доступна резервная цепочка'))
        except Exception:
            rows.append(dict(id='groq', label='Groq', ready=False,
                             detail='API или ключ недоступен. Будет использован существующий локальный fallback.'))
    local_ready = all(r['ready'] for r in rows if r['id'] in ('audio', 'whisper', 'qwen'))
    cloud_ready = mode != 'local' and next((r['ready'] for r in rows if r['id'] == 'groq'), False)
    ready = next(r['ready'] for r in rows if r['id'] == 'audio') and (local_ready or cloud_ready)
    return dict(ready=ready, components=rows, fallback=mode != 'local' and not cloud_ready and local_ready)
