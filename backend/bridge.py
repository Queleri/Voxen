"""Validated UI adapter. Interview runtime is loaded only on explicit use."""
from copy import deepcopy
from functools import wraps
import logging
from pathlib import Path
import threading
from .legacy import core
from .storage import DB, ROOT

core.ROOT = ROOT  # All filesystem helpers remain inside the portable application.

def endpoint(fn):
    @wraps(fn)
    def call(self, *args, **kwargs):
        try:
            with self._lock:
                if fn.__name__ in ('activate_profile', 'save_profile', 'save_profile_sources', 'delete_profile'):
                    if (self._interview is not None and self._interview.active) or (self._workspace is not None and self._workspace.active):
                        raise ValueError('Сначала завершите интервью. Профиль и материалы зафиксированы на время сессии.')
                if fn.__name__ in ('activate_profile','save_profile','save_profile_sources','delete_profile','start_interview','get_interview_setup'):
                    from .workspace import backup
                    backup(self._store)
                return {'ok': True, 'data': fn(self, *args, **kwargs)}
        except (ValueError, FileNotFoundError) as exc:
            return {'ok': False, 'error': str(exc)}
        except Exception:
            logging.exception('Bridge operation failed: %s', fn.__name__)
            return {'ok': False, 'error': 'Не удалось выполнить операцию. Изменения не подтверждены. Повторите попытку.'}
    return call

def ident(value):
    if type(value) is not int or value < 1:
        raise ValueError('Некорректный идентификатор.')
    return value

class Bridge:
    def __init__(self, path=DB):
        path = Path(path).resolve()
        if not path.is_relative_to(ROOT.resolve()) or not path.is_file():
            raise FileNotFoundError('Локальная база не найдена. Запустите Voxen.exe для инициализации.')
        from .workspace import backup
        from types import SimpleNamespace
        backup(SimpleNamespace(path=path))
        self._store = core.Store(path)
        self._lock = threading.RLock()
        self._interview = None
        self._screen = None
        self._workspace = None
        self._models = None

    def _model_manager(self):
        if self._models is None:
            from .model_manager import ModelManager
            self._models = ModelManager(self)
        return self._models

    @endpoint
    def models(self, action, payload):
        return self._model_manager().dispatch(action, payload)

    @endpoint
    def workspace(self, action, payload):
        if self._workspace is None:
            from .workspace import Workspace
            self._workspace = Workspace(self)
        return self._workspace.dispatch(action,payload)

    def _attach_window(self, window):
        from .screen import ScreenController
        if self._screen is not None:
            raise RuntimeError('Окно уже подключено.')
        self._screen = ScreenController(window, lambda: self._interview, str(self._store.path.relative_to(ROOT)))
        return self._screen

    def _screen_controller(self):
        if self._screen is None:
            raise ValueError('Оконные функции доступны только в desktop-версии.')
        return self._screen

    @endpoint
    def get_screen_state(self):
        result = self._screen_controller().snapshot()
        engine = self._interview
        result['vision_cloud'] = bool(engine and engine.phase in ('starting', 'listening') and
                                      getattr(engine, 'session_provider', 'local') == 'groq')
        return result

    @endpoint
    def select_screen_region(self):
        return self._screen_controller().begin_selection()

    @endpoint
    def cancel_screen_capture(self):
        return self._screen_controller().cancel()

    @endpoint
    def confirm_screen_capture(self, token, operation, allow_cloud=False):
        return self._screen_controller().confirm(token, operation, allow_cloud)

    @endpoint
    def register_screen_hotkey(self):
        if self._store.get('screen_hotkey','1')!='1':return self._screen_controller().snapshot()
        return self._screen_controller().register_hotkey()

    @endpoint
    def unregister_screen_hotkey(self):
        return self._screen_controller().unregister_hotkey()

    @endpoint
    def window_action(self, action):
        if type(action) is not str or action not in ('minimize', 'restore', 'show', 'hide'):
            raise ValueError('Неизвестное действие окна.')
        return self._screen_controller().window_action(action)

    def _engine(self):
        if self._models is not None and self._models.active:
            raise ValueError('Дождитесь завершения операции с моделями.')
        if self._interview is None:
            from .interview import Interview
            self._store.recover_answers()
            self._interview = Interview(self._store)
        return self._interview

    @endpoint
    def get_interview_setup(self):
        return self._engine().setup()

    @endpoint
    def check_interview_ready(self, profile_id):
        if self._engine().active:
            raise ValueError('Проверка доступна до запуска интервью.')
        return self._engine().check(self._profile(self._row(profile_id)))

    @endpoint
    def start_interview(self, payload):
        if self._workspace is not None and self._workspace.active:
            raise ValueError('Сначала завершите проверку ответа.')
        if not isinstance(payload, dict) or set(payload) != {'profile_id', 'scenario', 'device', 'mode'}:
            raise ValueError('Некорректные параметры интервью.')
        if any(not isinstance(payload[k], str) or len(payload[k]) > 200 for k in ('scenario', 'device', 'mode')):
            raise ValueError('Некорректные параметры интервью.')
        return self._engine().start(self._profile(self._row(payload['profile_id'])), payload['scenario'],
                                    payload['device'], payload['mode'])

    @endpoint
    def get_interview_state(self, revision=-1):
        if type(revision) is not int or revision < -1:
            raise ValueError('Некорректная версия состояния.')
        return self._engine().snapshot(revision)

    @endpoint
    def finish_interview(self):
        return self._engine().finish()

    @endpoint
    def interview_action(self, action):
        if not isinstance(action, str) or action not in ('answer', 'stop_answer', 'rescue', 'force'):
            raise ValueError('Неизвестное действие интервью.')
        return self._engine().command(action)

    @endpoint
    def acknowledge_answer_visible(self, answer_id):
        self._engine().acknowledge_visible(ident(answer_id))
        return None

    @endpoint
    def list_interview_history(self):
        # Fixed bound, no arbitrary SQL or hidden candidate transcripts to the UI.
        with self._store.connect() as db:
            return [dict(r) for r in db.execute('''SELECT s.id,s.started,s.ended,s.device,
                (SELECT count(*) FROM history h WHERE h.session_id=s.id) AS answers
                FROM sessions s ORDER BY s.started DESC,s.rowid DESC LIMIT 80''')]

    @endpoint
    def get_interview_history(self, session_id):
        if not isinstance(session_id, str) or not 1 <= len(session_id) <= 64:
            raise ValueError('Некорректная сессия.')
        with self._store.connect() as db:
            return [dict(r) for r in db.execute('''SELECT id,question,answer,state FROM history
                WHERE session_id=? ORDER BY id LIMIT 200''', (session_id,))]

    def _row(self, pid):
        pid = ident(pid)
        row = next((p for p in self._store.profiles() if p['id'] == pid), None)
        if row is None:
            raise ValueError('Профиль не найден.')
        return row

    def _profile(self, row):
        c = self._store.profile_config(row)
        style = c.get('answer_settings') or {}
        return dict(id=row['id'], name=row['name'], role=row['role'], company=row['company'], notes=row['notes'],
                    primary=c['primary_material_ids'], shared=c['shared_material_ids'],
                    folder=(c.get('knowledge_sources') or [self._store.active_folder_id()])[0],
                    model=(c.get('model_routing') or {}).get('mode', 'accurate'),
                    prompt=c.get('system_prompt', ''), terms=c.get('stt_terms') or [],
                    language=style.get('language', 'Русский'), length=style.get('length', 'Обычно'),
                    points=style.get('points', 'По необходимости'), template=style.get('template', ''))

    def _materials(self):
        # Whitelist: no original paths, settings, credentials, history or hidden config.
        return [dict(id=d['id'], name=d['title'], category=d['category'], folder=d.get('folder_id'),
                     characters=len(d.get('body') or '')) for d in self._store.all_docs()]

    def _snapshot(self):
        active = self._store.active_profile()
        return dict(profiles=[self._profile(p) for p in self._store.profiles()],
                    active_id=active['id'] if active else None, materials=self._materials(),
                    folders=[{'id': f['id'], 'name': f['name']} for f in self._store.folders()],
                    defaults=dict(prompt=core.DEFAULT_PROFILE_PROMPT, template=core.GENERIC_ANSWER_TEMPLATE))

    def _sources(self, primary, shared):
        existing = {d['id'] for d in self._store.all_docs()}
        for values in (primary, shared):
            if not isinstance(values, list) or len(values) > 10000:
                raise ValueError('Некорректный список материалов.')
            if any(ident(v) not in existing for v in values):
                raise ValueError('Материал не найден. Обновите список.')
        if set(primary) & set(shared):
            raise ValueError('Материал не может быть основным и дополнительным одновременно.')
        return list(dict.fromkeys(primary)), list(dict.fromkeys(shared))

    @endpoint
    def get_bootstrap(self):
        return self._snapshot()

    @endpoint
    def get_profile(self, profile_id):
        return self._profile(self._row(profile_id))

    @endpoint
    def list_materials(self):
        return self._materials()

    @endpoint
    def get_material(self, material_id):
        material_id = ident(material_id)
        doc = next((d for d in self._store.all_docs() if d['id'] == material_id), None)
        if doc is None:
            raise ValueError('Материал не найден.')
        return dict(id=doc['id'], name=doc['title'], category=doc['category'], body=doc.get('body') or '')

    @endpoint
    def activate_profile(self, profile_id):
        row = self._row(profile_id)
        self._store.activate_profile(row['id'])
        return self._snapshot()

    @endpoint
    def save_profile(self, payload):
        if not isinstance(payload, dict):
            raise ValueError('Некорректные данные профиля.')
        allowed = {'id', 'name', 'role', 'company', 'notes', 'primary', 'shared', 'folder', 'model',
                   'prompt', 'terms', 'language', 'length', 'points', 'template'}
        if set(payload) - allowed:
            raise ValueError('Неизвестные поля профиля.')
        pid = payload.get('id')
        old = self._row(pid) if pid is not None else None
        base = self._profile(old) if old else dict(name='', role='', company='', notes='', primary=[], shared=[],
                folder=self._store.active_folder_id(), model='accurate', prompt=core.DEFAULT_PROFILE_PROMPT,
                terms=[], language='Русский', length='Обычно', points='По необходимости', template=core.GENERIC_ANSWER_TEMPLATE)
        base.update(payload)
        for field, limit in [('name', 200), ('role', 500), ('company', 500), ('notes', 12000), ('prompt', core.PROMPT_LIMIT),
                             ('template', 12000), ('language', 100), ('length', 100), ('points', 100)]:
            value = base[field]
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError(f'Некорректное поле «{field}» (максимум {limit} символов).')
        if not base['name'].strip() or not base['role'].strip():
            raise ValueError('Укажите название и целевую роль.')
        if base['model'] not in ('accurate', 'fast', 'local'):
            raise ValueError('Неизвестный режим модели.')
        if ident(base['folder']) not in {f['id'] for f in self._store.folders()}:
            raise ValueError('Папка не найдена.')
        if not isinstance(base['terms'], list) or len(base['terms']) > 500 or any(not isinstance(v, str) or len(v) > 200 for v in base['terms']):
            raise ValueError('Некорректный словарь распознавания.')
        terms = []
        seen = set()
        for value in base['terms']:
            value = ' '.join(value.split())
            if value and value.casefold() not in seen:
                terms.append(value)
                seen.add(value.casefold())
        primary, shared = self._sources(base['primary'], base['shared'])
        config = deepcopy(self._store.profile_config(old)) if old else {'question_bank_ids': []}
        config.update(system_prompt=base['prompt'], stt_terms=terms, knowledge_sources=[base['folder']],
                      primary_material_ids=primary, selected_material_ids=primary, shared_material_ids=shared)
        config.setdefault('answer_settings', {}).update({k:base[k] for k in ('language','length','points','template')})
        config.setdefault('model_routing', {})['mode'] = base['model']
        saved = self._store.save_profile(base['name'], base['role'], base['company'], base['notes'], pid, config)
        if self._store.get('active_profile_id', '') == str(saved):
            self._store.activate_profile(saved)
        return dict(saved_id=saved, **self._snapshot())

    @endpoint
    def save_profile_sources(self, profile_id, primary, shared):
        row = self._row(profile_id)
        primary, shared = self._sources(primary, shared)
        config = deepcopy(self._store.profile_config(row))
        config.update(primary_material_ids=primary, selected_material_ids=primary, shared_material_ids=shared)
        self._store.save_profile(row['name'], row['role'], row['company'], row['notes'], row['id'], config)
        return self._snapshot()

    @endpoint
    def delete_profile(self, profile_id, confirmed):
        row = self._row(profile_id)
        if confirmed is not True:
            raise ValueError('Требуется подтверждение удаления.')
        self._store.delete_profile(row['id'])
        return self._snapshot()
