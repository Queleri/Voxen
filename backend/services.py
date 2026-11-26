"""Own the bundled local inference services; never reuse an external daemon."""
import atexit
import logging
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

ROOT=Path(__file__).resolve().parents[1]
_lock=threading.RLock()
_process=None

def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]

def configure(core):
    core.URL='http://127.0.0.1:'+str(port())
    core.ensure_server=ensure

def ensure():
    global _process
    from .legacy import core
    from .processes import own
    with _lock:
        if _process:
            code = _process.poll()
            if code is None:
                return
            logging.warning('Restarting exited Ollama: pid=%s, code=%s', _process.pid, code)
        home=ROOT/'temp'/'ollama-home';home.mkdir(parents=True,exist_ok=True)
        from .model_paths import directory
        env=dict(os.environ,USERPROFILE=str(home),HOME=str(home),
                 LOCALAPPDATA=str(home/'AppData'/'Local'),APPDATA=str(home/'AppData'/'Roaming'),
                 OLLAMA_HOST=core.URL.removeprefix('http://'),OLLAMA_MODELS=str(directory()/'ollama'),
                 OLLAMA_NO_CLOUD='1',OLLAMA_NOPRUNE='1',OLLAMA_CONTEXT_LENGTH='8192',
                 OLLAMA_NUM_PARALLEL='1',OLLAMA_MAX_LOADED_MODELS='3')
        (ROOT/'logs').mkdir(exist_ok=True)
        with (ROOT/'logs'/'ollama.log').open('ab') as log:
            _process=subprocess.Popen([str(ROOT/'runtime'/'ollama'/'ollama.exe'),'serve'],env=env,stdout=log,stderr=log,
                                       creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        own(_process)
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            code = _process.poll()
            if code is not None:
                logging.warning('Ollama exited during startup: pid=%s, code=%s', _process.pid, code)
                raise RuntimeError('Ollama завершился при запуске. Проверьте logs/ollama.log.')
            try:
                with core.request('/api/version',timeout=.5):return
            except Exception:time.sleep(.2)
        stop()
        raise RuntimeError('Локальный Ollama не ответил за 25 секунд. Проверьте logs/ollama.log.')

def stop():
    global _process
    with _lock:
        if _process and _process.poll() is None:
            _process.terminate()
            try:_process.wait(5)
            except subprocess.TimeoutExpired:_process.kill();_process.wait(3)
        _process=None

atexit.register(stop)
