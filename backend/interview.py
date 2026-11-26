"""UI adapter for the existing Session and extracted Tk-independent handlers."""
from collections import deque
from copy import deepcopy
import logging
import queue
import threading
import time
from .runtime import load, AudioLease, components
from .legacy import core

load()
import audio_local
import session_local
from global_hotkey import GlobalHotkey, VK_R, VK_RETURN
from interview_methods import InterviewMethods

SCENARIOS = ['Полное интервью', 'Техническое интервью', 'HR-интервью', 'Рабочая встреча']

class Value:
    """Small replacement for StringVar/BooleanVar, with no GUI dependency."""
    def __init__(self, value, changed=lambda: None):
        self.value, self.changed = value, changed
    def get(self):
        return self.value
    def set(self, value):
        self.value = value
        self.changed()


class Interview(InterviewMethods):
    def __init__(self, store, session_factory=session_local.Session, lease_factory=AudioLease):
        self.store = store
        self._factory, self._lease_factory = session_factory, lease_factory
        self._lock = threading.RLock()
        self._lease = None
        self._threads = []
        self._hotkeys = []
        self.events = queue.Queue(maxsize=2048)
        self.pending = deque()
        self.closed = False
        self.busy = False
        self.active_answer = None
        self.cancel = threading.Event()
        self.session = None
        self.session_id = ''
        self.phase = 'idle'
        self.revision = 0
        self.started = 0
        self.ended = 0
        self.source = ''
        self.profile_name = ''
        self.errors = deque(maxlen=20)
        self.rows = deque(maxlen=80)
        self.transcripts = deque(maxlen=40)
        self.visible_ids = set()
        self.last_question = ('', 0)
        self.latest_utterance = self.latest_question = ''
        self.manual_questions = []
        self.manual_contexts = []
        self.manual_last_submitted = ''
        self.generation_utterance_end = {}
        self.generation_utterance_id = {}
        self.generation_session_id = {}
        self.generation_finalized_at = {}
        self.generation_request_started = {}
        self.status = Value('Интервью ещё не запущено', self._touch)
        self.session_status = Value('Прослушивание выключено', self._touch)
        self.length = Value('Обычно')
        self.followup = Value(True)
        self.mode = Value('Авто')
        self._shutdown = threading.Event()
        self._pump = threading.Thread(target=self._poll, name='VoxenDesktopEvents', daemon=True)
        self._pump.start()

    def _touch(self):
        with self._lock:
            self.revision += 1

    @property
    def active(self):
        return self.phase in ('starting', 'listening', 'stopping')

    def setup(self):
        items, error = [], ''
        try:
            items = [dict(id=str(device), label=label) for label, device in audio_local.devices()]
        except Exception as exc:
            error = 'Не удалось получить устройства: ' + str(exc)[:300]
        return dict(scenarios=SCENARIOS, devices=items, device_error=error,
                    scenario=self.store.get('domain', SCENARIOS[0]),
                    response_mode=self.store.get('response_mode', 'Авто'),
                    unavailable=[],device=self.store.get('audio_device','default_loopback'),auto_scroll=self.store.get('auto_scroll','1')=='1')

    def check(self, profile):
        return components(self.store, profile['model'])

    def start(self, profile, scenario, device, mode):
        with self._lock:
            if self.active or self.busy:
                raise ValueError('Интервью уже запущено или ещё завершается.')
            if scenario not in SCENARIOS or mode not in ('Авто', 'По клавишам'):
                raise ValueError('Некорректный сценарий или режим ответа.')
            items = self.setup()['devices']
            item = next((d for d in items if d['id'] == device), None)
            if item is None:
                raise ValueError('Источник звука недоступен. Обновите список устройств.')
            # Uses the same device resolver as Session; no second capture stream.
            import pyaudiowpatch as p
            device_id = device if device == 'default_loopback' else int(device)
            with p.PyAudio() as pa:
                info = audio_local.resolve_device(pa, device_id)
                if int(info['maxInputChannels']) < 1:
                    raise ValueError('Устройство не поддерживает захват звука.')
            readiness = self.check(profile)
            if not readiness['ready']:
                raise ValueError('Компоненты не готовы. Выполните проверку перед запуском.')
            lease = self._lease_factory()
            lease.acquire()
            self._lease = lease
            try:
                self.store.activate_profile(profile['id'])
                self.store.apply_model_mode(profile['model'])
                self.store.set('domain', scenario)
                self.store.set('response_mode', mode)
                self.store.set('audio_device',device)
                self.session_provider = self.store.get('ai_provider', 'local')
                length = self.store.get('length', 'Обычно')
                self.length.set(length if length in ('Коротко', 'Обычно', 'Подробно') else 'Обычно')
                self.mode.set(mode)
                self.manual_questions.clear(); self.manual_contexts.clear()
                self.manual_last_submitted = self.latest_utterance = self.latest_question = ''
                self.last_question = ('', 0)
                self.rows.clear(); self.transcripts.clear(); self.errors.clear(); self.visible_ids.clear()
                for values in (self.generation_utterance_end, self.generation_utterance_id,
                               self.generation_session_id, self.generation_finalized_at, self.generation_request_started):
                    values.clear()
                self.session_id = self.store.start_session(item['label'])
                self.source, self.profile_name = item['label'], profile['name']
                self.started, self.ended = time.time(), 0
                self.phase = 'starting'
                self.status.set('Запускаю интервью…')
                self.session_status.set('Открываю источник звука…')
                pause = max(.3, min(5., float(self.store.get('pause', '1.2'))))
                self.session = self._factory(device_id, self.session_id, self.store,
                    lambda kind, value: self.events.put((kind, value)), pause)
                self.session.start()
                self._register_hotkeys()
                self._touch()
                return self.snapshot()
            except Exception:
                if self.session:
                    self.session.stop()
                    self.phase = 'stopping'
                else:
                    if self.session_id:
                        self.store.finish_session(self.session_id)
                    self.phase = 'finished'
                    lease.release(); self._lease = None
                raise

    def _register_hotkeys(self):
        if self.store.get('hotkeys_enabled','1')!='1':return
        sid = self.session_id
        entries = [('rescue', VK_R, 0x56A3), ('force', VK_RETURN, 0x56A4)]
        if self.mode.get() == 'По клавишам':
            entries.append(('answer', 0x20, 0x56A1))
        for action, key, ident in entries:
            hotkey = GlobalHotkey(lambda a=action: self.events.put(('command', (sid, a))), key=key, hotkey_id=ident)
            self._hotkeys.append(hotkey)
            if not hotkey.start():
                self.errors.append('Горячая клавиша занята: ' + action + '. Используйте кнопку в окне.')

    def _stop_hotkeys(self):
        for hotkey in self._hotkeys:
            hotkey.stop()
        self._hotkeys.clear()

    def finish(self):
        with self._lock:
            if self.active:
                self.phase = 'stopping'
                if self.session:
                    self.session.stop()
                self.stop()
                self._stop_hotkeys()
                self.manual_questions.clear(); self.manual_contexts.clear()
                self.status.set('Завершаю обработку и сохраняю историю…')
            return self.snapshot()

    def command(self, action):
        with self._lock:
            if self.phase not in ('starting', 'listening'):
                raise ValueError('Сначала запустите интервью.')
            if action == 'answer':
                self.answer_on_hotkey()
            elif action == 'stop_answer':
                self.stop()
            elif action in ('rescue', 'force'):
                if any(t.is_alive() and t.name in ('VoxenRescueSTT', 'VoxenForceAnswer') for t in self._threads):
                    raise ValueError('Повторная обработка уже выполняется.')
                # Existing helpers spawn their own workers; retain their handles so
                # the profile remains locked until they have really terminated.
                before = set(threading.enumerate())
                (self.rescue_audio_hotkey if action == 'rescue' else self.force_answer_hotkey)()
                self._threads.extend(t for t in threading.enumerate() if t not in before and
                                     t.name in ('VoxenRescueSTT', 'VoxenForceAnswer'))
            else:
                raise ValueError('Неизвестное действие интервью.')
            self._touch()
            return self.snapshot()

    def worker(self, fn):
        answer_id = self.active_answer
        def guarded():
            try:
                fn()
            except Exception:
                logging.exception('Generation worker failed outside its legacy handler')
                self.events.put(('worker_error', answer_id))
        thread = threading.Thread(target=guarded, name='VoxenDesktopGeneration', daemon=True)
        self._threads.append(thread)
        thread.start()

    def add_card(self, row):
        self.rows.append(dict(row))
        self._touch()

    def append_token(self, answer_id, token):
        row = next((r for r in self.rows if r['id'] == answer_id), None)
        if row:
            row['answer'] += token
            row['state'] = 'generating'
            self._touch()

    def refresh_history(self):
        # The cancelled queue has no done event in the legacy handler.
        if self.cancel.is_set():
            queued = [r for r in self.rows if r['state'] in ('queued', 'generating') and r['id'] != self.active_answer]
            if queued:
                with self.store.connect() as db:
                    for row in queued:
                        saved = db.execute('SELECT answer,state FROM history WHERE id=?', (row['id'],)).fetchone()
                        if saved:
                            row.update(answer=saved['answer'], state=saved['state'])
        self._touch()

    def update_manual_queue(self):
        self._touch()

    def _handle(self, kind, data):
        if kind == 'worker_error':
            if data == self.active_answer:
                self.busy = False; self.active_answer = None
                self.errors.append('Не удалось сохранить ответ. Проверьте доступ к локальной базе и журнал ошибок.')
                self.finish()
        elif kind == 'token':
            ident, token = data
            if ident == self.active_answer:
                self.append_token(ident, token)
        elif kind == 'done':
            ident, message = data
            if ident != self.active_answer:
                return
            with self.store.connect() as db:
                saved = db.execute('SELECT answer,state FROM history WHERE id=?', (ident,)).fetchone()
            row = next((r for r in self.rows if r['id'] == ident), None)
            if row and saved:
                row.update(answer=saved['answer'], state=saved['state'])
            self.busy = False; self.active_answer = None
            self.status.set(message)
            if self.phase != 'stopping':
                self.process_next()
        elif kind.startswith('session_'):
            sid, value = data
            if sid != self.session_id:
                return
            if kind == 'session_error':
                self.errors.append(str(value)[:1000])
                self.finish()
                self.session_status.set(str(value)[:1000])
            elif self.phase != 'stopping':
                if kind == 'session_status':
                    self.phase = 'listening'
                    self.session_status.set(value)
                elif kind == 'session_notice':
                    self.errors.append(str(value)[:1000]); self.status.set(value)
                elif kind == 'session_transcript':
                    self.latest_utterance = value
                    self.transcripts.append(str(value)[:3000])
                elif kind == 'session_question':
                    self.on_detected_question(value, sid)
            if kind == 'session_finished' and self.phase != 'stopping':
                self.finish()
        elif kind == 'command':
            sid, action = data
            if sid == self.session_id and self.phase in ('starting', 'listening'):
                self.command(action)
        self._touch()

    def _settle(self):
        self._threads = [t for t in self._threads if t.is_alive()]
        audio_threads = [getattr(self.session, attr, None) for attr in ('capture_thread', 'consumer_thread')]
        if self.phase == 'stopping' and not self._threads and not self.busy and not any(t and t.is_alive() for t in audio_threads):
            self.store.finish_session(self.session_id)
            self.session = None
            self.ended = time.time()
            self.phase = 'finished'
            self.session_status.set('Прослушивание выключено')
            self.status.set('Интервью завершено. История сохранена.')
            if self._lease:
                self._lease.release(); self._lease = None

    def _poll(self):
        while not self._shutdown.is_set():
            try:
                event = self.events.get(timeout=.08)
                with self._lock:
                    self._handle(*event)
            except queue.Empty:
                pass
            except Exception:
                logging.exception('Interview event adapter failed')
                with self._lock:
                    self.errors.append('Ошибка передачи события. Завершите интервью и проверьте журнал.')
                    self.finish()
            with self._lock:
                self._settle()

    def snapshot(self, revision=-1):
        with self._lock:
            if revision == self.revision:
                return dict(revision=self.revision, unchanged=True)
            return dict(revision=self.revision, phase=self.phase, session_id=self.session_id,
                        started=self.started, ended=self.ended, source=self.source, profile=self.profile_name,
                        status=self.status.get(), speech_status=self.session_status.get(), mode=self.mode.get(),
                        busy=self.busy, active_answer=self.active_answer, manual_count=len(self.manual_questions),
                        answers=deepcopy(list(self.rows)), transcript=list(self.transcripts), errors=list(self.errors))

    def acknowledge_visible(self, answer_id):
        with self._lock:
            if answer_id in self.visible_ids or answer_id not in self.generation_request_started:
                return
            self.visible_ids.add(answer_id)
            now = time.monotonic()
            elapsed = now - self.generation_request_started[answer_id]
            self.store.set('last_request_to_first_visible_ms', str(round(elapsed * 1000)))
            ended = self.generation_utterance_end.get(answer_id)
            if ended:
                self.store.set('last_utterance_to_first_visible_ms', str(round((now - ended) * 1000)))
            logging.info('first_chunk_rendered answer_id=%s request_to_visible_ms=%.1f', answer_id, elapsed * 1000)

    def dispose(self):
        if self.active:
            raise RuntimeError('Нельзя закрыть движок до завершения интервью.')
        self.closed = True
        self._shutdown.set()
        self._pump.join(1)
