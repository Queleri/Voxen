"""Local model catalog and a single owned background installation worker."""
import ctypes
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import uuid

from . import model_download as transfer, model_paths as paths


def safe_path(base, relative):
    target = base / relative
    if not target.resolve().is_relative_to(base.resolve()):
        raise ValueError('Путь модели выходит за выбранный каталог.')
    cursor = target
    while cursor != base.parent:
        if cursor.is_symlink() or cursor.is_junction():
            raise ValueError('Ссылки в каталоге моделей не поддерживаются.')
        if cursor == base:
            break
        cursor = cursor.parent
    return target


def resources(base):
    class Memory(ctypes.Structure):
        _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong),
                    *[(name, ctypes.c_ulonglong) for name in ('total', 'available', 'page', 'free_page', 'virtual', 'free_virtual', 'extended')]]
    memory = Memory()
    memory.length = ctypes.sizeof(memory)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory))
    target = base
    while not target.exists():
        target = target.parent
    gpu = []
    smi = Path(os.environ['WINDIR']) / 'System32' / 'nvidia-smi.exe'
    if smi.is_file():
        try:
            result = subprocess.run([str(smi), '--query-gpu=name,memory.total,memory.free', '--format=csv,noheader,nounits'],
                                    capture_output=True, text=True, timeout=4, creationflags=subprocess.CREATE_NO_WINDOW)
            for line in result.stdout.splitlines():
                name, total, free = line.rsplit(',', 2)
                gpu.append({'name': name.strip(), 'total_mib': int(total), 'free_mib': int(free)})
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    return {'ram_total': memory.total, 'ram_available': memory.available,
            'free_disk': shutil.disk_usage(target).free, 'gpu': gpu,
            'cpu_count': os.cpu_count(), 'cpu_supported': True}


class ModelManager:
    def __init__(self, bridge, catalog=None):
        self.bridge = bridge
        self.catalog = catalog or paths.CATALOG
        self.by_id = {item['id']: item for item in self.catalog}
        self.lock = threading.RLock()
        self.thread = None
        self.stop = threading.Event()
        self.stop_phase = 'paused'
        self.jobs = {}
        self.verified = {}
        self.hardware = None
        self.closed = False
        self._read_jobs()

    @property
    def active(self):
        return bool(self.thread and self.thread.is_alive())

    @property
    def job_file(self):
        return self.bridge._store.path.parent / 'model-jobs.json'

    def _read_jobs(self):
        try:
            saved = json.loads(self.job_file.read_text(encoding='utf-8'))
            for ident, job in saved.items():
                if ident in self.by_id and isinstance(job, dict):
                    self.jobs[ident] = {'phase': 'paused', 'completed': 0, 'total': 0, 'speed': 0,
                                        'error': '', 'message': 'Прерванная задача. Нажмите «Продолжить».'}
        except (OSError, ValueError, AttributeError):
            pass

    def _persist_jobs(self):
        self.job_file.parent.mkdir(parents=True, exist_ok=True)
        temp = self.job_file.with_suffix('.tmp')
        with self.lock:
            pending = {key: value for key, value in self.jobs.items()
                       if value['phase'] in ('queued', 'downloading', 'verifying', 'paused', 'error', 'cancelled')}
            temp.write_text(json.dumps(pending, ensure_ascii=False), encoding='utf-8')
            os.replace(temp, self.job_file)

    def idle(self):
        if self.closed:
            raise ValueError('Окно закрывается.')
        if self.active:
            raise ValueError('Дождитесь завершения текущей задачи моделей.')
        if self.bridge._interview and self.bridge._interview.active:
            raise ValueError('Сначала завершите интервью.')
        if self.bridge._workspace and self.bridge._workspace.active:
            raise ValueError('Сначала завершите ответ или индексацию.')
        import sys
        retrieval = sys.modules.get('retrieval_local')
        if retrieval and retrieval._scheduled:
            raise ValueError('Дождитесь фоновой индексации материалов.')

    def _item(self, ident):
        if type(ident) is not str or ident not in self.by_id:
            raise ValueError('Неизвестная модель.')
        return self.by_id[ident]

    def status(self):
        from . import services
        config, config_error = paths.configuration()
        base = paths.directory()
        if self.hardware is None:
            self.hardware = resources(base)
        exe = paths.ROOT / 'runtime/ollama/ollama.exe'
        installed = 0
        rows = []
        for item in self.catalog:
            exists = paths.present(item, base)
            installed += int(exists)
            job = self.jobs.get(item['id'], {})
            row = {key: value for key, value in item.items() if key not in ('files', 'commit')}
            enough = self.hardware['ram_total'] >= item['ram_gib'] * 1024**3
            runtime_available = item['role'] == 'stt' or exe.is_file()
            warning = ''
            if not runtime_available:
                warning = 'Для этой модели восстановите включённый в сборку runtime Ollama.'
            elif not enough:
                warning = 'RAM меньше рекомендуемого объёма. CPU поддерживается, скорость и загрузка зависят от доступной памяти.'
            elif item['role'] in ('llm', 'vision', 'embedding') and self.hardware['gpu']:
                # Weight size is only a lower bound, before context and buffers.
                available_vram = max(gpu['free_mib'] for gpu in self.hardware['gpu']) * 1024**2
                if available_vram < sum(entry['size'] for entry in item['files']) + 1024**3:
                    warning = 'Свободной VRAM может не хватить для весов, контекста и буферов. Runtime может перенести часть вычислений на CPU.'
            row.update(size=sum(entry['size'] for entry in item['files']), installed=exists,
                       active=config['active'].get(item['role']) == item['id'],
                       verified=self.verified.get(item['id']),
                       compatible=bool(enough and runtime_available), job=dict(job), warning=warning)
            rows.append(row)
        return {'models': rows, 'directory': str(base), 'external': not base.is_relative_to(paths.ROOT),
                'config_error': config_error, 'first_run': not config['onboarding_done'] and installed == 0,
                'hardware': self.hardware, 'busy': self.active, 'cloud_model': config['cloud_model'],
                'service': {'available': exe.is_file(), 'running': bool(services._process and services._process.poll() is None),
                            'detail': 'Ollama входит в portable-сборку, запускается автоматически по необходимости.' if exe.is_file()
                            else 'Runtime Ollama отсутствует. Восстановите runtime/ollama из сборки Voxen.'}}

    def _update(self, ident, **values):
        with self.lock:
            self.jobs.setdefault(ident, {}).update(values)

    def start(self, identifiers, verify=False):
        self.idle()
        if not isinstance(identifiers, list) or not identifiers or len(identifiers) > len(self.catalog):
            raise ValueError('Выберите модели из каталога.')
        items = [self._item(ident) for ident in dict.fromkeys(identifiers)]
        base = paths.directory()
        safe_path(base, '.voxen-downloads')
        self.stop.clear()
        self.stop_phase = 'paused'
        for item in items:
            self._update(item['id'], phase='queued', completed=0, total=sum(f['size'] for f in item['files']),
                         speed=0, error='', message='')
        self._persist_jobs()
        self.thread = threading.Thread(target=self._run, args=(items, base, verify), name='VoxenModels', daemon=True)
        self.thread.start()
        return self.status()

    def _run(self, items, base, verify):
        try:
            for item in items:
                transfer.check_stop(self.stop)
                ident = item['id']
                if verify:
                    self._verify(item, base)
                else:
                    self._install(item, base)
                self._update(ident, phase='done', speed=0, message='Целостность подтверждена.' if verify else 'Модель установлена.')
        except transfer.TransferStopped:
            pass
        except Exception as error:
            logging.warning('Model operation failed: %s', type(error).__name__)
            message = str(error) if isinstance(error, ValueError) else 'Не удалось записать файлы модели. Проверьте доступ к каталогу и свободное место.'
            self._update(ident, phase='error', error=message, speed=0)
        finally:
            with self.lock:
                for job in self.jobs.values():
                    if job['phase'] in ('queued', 'downloading', 'verifying'):
                        job.update(phase=self.stop_phase, speed=0)
            try:
                self._persist_jobs()
            except OSError:
                logging.exception('Could not persist model task state')

    def _verify(self, item, base):
        self._update(item['id'], phase='verifying')
        try:
            for entry in item['files']:
                target = safe_path(base, entry['path'])
                if (not target.is_file() or target.stat().st_size != entry['size']
                        or transfer.digest(target, self.stop) != entry['sha256']):
                    raise ValueError('Файлы отсутствуют или SHA-256 не совпадает. Загрузите модель повторно.')
        except transfer.TransferStopped:
            raise
        except Exception:
            self.verified[item['id']] = False
            raise
        self.verified[item['id']] = True

    def _install(self, item, base):
        ident = item['id']
        self.verified.pop(ident, None)
        stage = safe_path(base, '.voxen-downloads/' + ident)
        stage.mkdir(parents=True, exist_ok=True)
        available = resources(base)['free_disk']
        # Reserve full replacement size. Existing damaged files cannot be used
        # as free space until all replacement content passes verification.
        required = sum(entry['size'] for entry in item['files'])
        if item['role'] == 'stt':
            required *= 2
        if available < required + 64 * 1024**2:
            raise ValueError('Недостаточно свободного места для загрузки и проверки модели.')
        completed = 0
        started = time.monotonic()
        downloaded = 0
        self._update(ident, phase='downloading')
        for entry in item['files']:
            transfer.check_stop(self.stop)
            target = safe_path(base, entry['path'])
            if (target.is_file() and target.stat().st_size == entry['size']
                    and transfer.digest(target, self.stop) == entry['sha256']):
                completed += entry['size']
                self._update(ident, completed=completed)
                continue
            part = safe_path(base, '.voxen-downloads/' + ident + '/' + entry['sha256'] + '.part')
            initial = part.stat().st_size if part.exists() else 0
            def progress(count):
                speed = max(0, downloaded + count - initial) / max(.1, time.monotonic() - started)
                self._update(ident, completed=completed + count, speed=round(speed))
            transfer.fetch(entry, part, self.stop, progress)
            completed += entry['size']
            downloaded += max(0, entry['size'] - initial)
        transfer.check_stop(self.stop)
        self._update(ident, phase='verifying')
        from . import services
        services.stop()
        import sys
        retrieval = sys.modules.get('retrieval_local')
        if retrieval:
            retrieval._stop_reranker()
        # All content is checked before publication. The manifest is last in
        # the pinned list, so Ollama never discovers a half-installed model.
        if item['role'] == 'stt':
            self._publish_whisper(item, base, stage)
        else:
            for entry in item['files']:
                part = stage / (entry['sha256'] + '.part')
                if part.exists():
                    target = safe_path(base, entry['path'])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(part, target)
        self.verified[ident] = True
        self._update(ident, completed=completed)
        paths.runtime_values()

    def _publish_whisper(self, item, base, stage):
        ready = stage / 'ready'
        ready.mkdir(exist_ok=True)
        for entry in item['files']:
            source = stage / (entry['sha256'] + '.part')
            if not source.exists():
                source = safe_path(base, entry['path'])
            target = ready / Path(entry['path']).name
            shutil.copyfile(source, target)
        target = safe_path(base, 'whisper-small')
        previous = stage / ('previous-' + uuid.uuid4().hex)
        if target.exists():
            target.rename(previous)
        try:
            ready.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
        for entry in item['files']:
            (stage / (entry['sha256'] + '.part')).unlink(missing_ok=True)
        # The previous copy is retained until a separately authorized cleanup.

    def halt(self, phase):
        if phase not in ('paused', 'cancelled'):
            raise ValueError('Некорректное состояние задачи.')
        self.stop_phase = phase
        self.stop.set()
        return self.status()

    def close(self):
        self.closed = True
        self.stop_phase = 'paused'
        self.stop.set()

    def choose(self, ident, active):
        self.idle()
        item = self._item(ident)
        if type(active) is not bool:
            raise ValueError('Некорректный выбор модели.')
        if active and not paths.present(item):
            raise ValueError('Сначала установите модель.')
        if active and self.verified.get(ident) is False:
            raise ValueError('Сначала восстановите файлы модели с неверной контрольной суммой.')
        config, _ = paths.configuration()
        config['active'][item['role']] = ident if active else None
        paths.save(config)
        paths.runtime_values()
        return self.status()

    def remove(self, ident, confirmed):
        self.idle()
        item = self._item(ident)
        config, _ = paths.configuration()
        if confirmed is not True:
            raise ValueError('Подтвердите удаление модели.')
        if config['active'].get(item['role']) == ident:
            raise ValueError('Сначала отключите активную модель.')
        base = paths.directory()
        from . import services
        services.stop()
        import sys
        retrieval = sys.modules.get('retrieval_local')
        if retrieval:
            retrieval._stop_reranker()
        if item['role'] == 'stt':
            target = safe_path(base, 'whisper-small')
            for entry in item['files']:
                safe_path(base, entry['path']).unlink(missing_ok=True)
            if target.exists() and not any(target.iterdir()):
                target.rmdir()
        else:
            manifest = safe_path(base, item['commit']['path'])
            referenced = set()
            for other in (base/'ollama/manifests').rglob('*'):
                if other.is_file() and other != manifest:
                    try:
                        data = json.loads(other.read_text(encoding='utf-8'))
                        referenced.update(layer['digest'] for layer in [data['config']] + data['layers'])
                    except (OSError, ValueError, KeyError, TypeError):
                        raise ValueError('Другой manifest повреждён. Удаление общих файлов отменено.')
            manifest.unlink(missing_ok=True)
            for entry in item['files']:
                if entry['path'].startswith('ollama/blobs/') and 'sha256:' + entry['sha256'] not in referenced:
                    safe_path(base, entry['path']).unlink(missing_ok=True)
        self.verified.pop(ident, None)
        self.jobs.pop(ident, None)
        self._persist_jobs()
        return self.status()

    def cloud_check(self):
        import urllib.request
        from .legacy import secret_store
        key = secret_store.unprotect(self.bridge._store.get('groq_api_key', ''))
        if not key:
            return {'ok': False, 'message': 'Добавьте ключ Groq в настройках.', 'models': []}
        try:
            request = urllib.request.Request('https://api.groq.com/openai/v1/models',
                                             headers={'Authorization': 'Bearer ' + key})
            with urllib.request.urlopen(request, timeout=5) as response:
                available = {row['id'] for row in json.load(response)['data']}
            return {'ok': True, 'message': 'API доступен. Проверка не выполняла генерацию.',
                    'models': [name for name in paths.CLOUD_MODELS[1:] if name in available]}
        except Exception:
            return {'ok': False, 'message': 'Groq недоступен. Проверьте сеть и ключ в настройках.', 'models': []}

    def change_directory(self, chosen):
        self.idle()
        if not isinstance(chosen, str) or not Path(chosen).is_absolute():
            raise ValueError('Выберите абсолютный путь к каталогу моделей.')
        original = Path(chosen)
        if original.is_symlink() or original.is_junction():
            raise ValueError('Выберите каталог без ссылок.')
        target = original.resolve()
        if target == paths.ROOT or target.is_relative_to(paths.ROOT / 'runtime') or target.is_relative_to(paths.ROOT / 'backend') or target.is_relative_to(paths.ROOT / 'data'):
            raise ValueError('Выберите отдельный каталог для моделей.')
        safe_path(target, '.voxen-downloads')
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ('.voxen-write-' + uuid.uuid4().hex)
        with probe.open('xb') as stream:
            stream.write(b'')
        probe.unlink()
        config, _ = paths.configuration()
        config['directory'] = str(target.relative_to(paths.ROOT)) if target.is_relative_to(paths.ROOT) else str(target)
        paths.save(config)
        from . import services
        services.stop()
        import sys
        retrieval = sys.modules.get('retrieval_local')
        if retrieval:
            retrieval._stop_reranker()
        self.hardware = None
        self.verified.clear()
        paths.runtime_values()
        return self.status()

    def dispatch(self, action, payload):
        if type(action) is not str or type(payload) is not dict:
            raise ValueError('Некорректная операция моделей.')
        if action == 'status' and not payload:
            return self.status()
        if action in ('download', 'verify') and set(payload) == {'ids'}:
            return self.start(payload['ids'], verify=action == 'verify')
        if action in ('pause', 'cancel') and not payload:
            return self.halt('paused' if action == 'pause' else 'cancelled')
        if action == 'choose' and set(payload) == {'id', 'active'}:
            return self.choose(payload['id'], payload['active'])
        if action == 'remove' and set(payload) == {'id', 'confirmed'}:
            return self.remove(payload['id'], payload['confirmed'])
        if action == 'directory' and not payload:
            import webview
            result = self.bridge._screen_controller().window.create_file_dialog(webview.FileDialog.FOLDER)
            return self.change_directory(result[0] if isinstance(result, (list, tuple)) else result) if result else self.status()
        if action == 'skip_setup' and not payload:
            config, _ = paths.configuration()
            config['onboarding_done'] = True
            paths.save(config)
            return self.status()
        if action == 'cloud_check' and not payload:
            return self.cloud_check()
        if action == 'cloud_model' and set(payload) == {'model'}:
            self.idle()
            if payload['model'] not in paths.CLOUD_MODELS:
                raise ValueError('Модель не поддерживается текущим адаптером Groq.')
            config, _ = paths.configuration()
            config['cloud_model'] = payload['model']
            paths.save(config)
            return self.status()
        raise ValueError('Неизвестная операция менеджера моделей.')
