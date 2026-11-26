"""Desktop adapters for the existing material, playground and reporting logic."""
from copy import deepcopy
from contextlib import closing
from pathlib import Path
import threading
import time
import sqlite3
import uuid

from .legacy import core


def backup(store):
    folder = store.path.parent / 'backups'
    folder.mkdir(exist_ok=True)
    target = folder / (time.strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:8] + '.sqlite3')
    with closing(sqlite3.connect(store.path.as_uri() + '?mode=ro', uri=True)) as source:
        with closing(sqlite3.connect(target)) as destination:
            source.backup(destination)
    return target


class Workspace:
    def __init__(self, bridge):
        self.bridge, self.store = bridge, bridge._store
        self.lock = threading.RLock()
        self.job = {'phase': 'idle', 'text': '', 'error': '', 'sources': []}
        self.cancel = threading.Event()
        self.thread = None
        self.index_thread = None
        self.index_cancel = threading.Event()
        self.index_job = {'phase': 'idle', 'documents': 0, 'changed': 0, 'error': ''}
        self.dialogue = []
        self.dialogue_profile = None

    @property
    def active(self):
        return any(thread is not None and thread.is_alive() for thread in (self.thread, self.index_thread))

    def _writable(self):
        if self.bridge._models is not None and self.bridge._models.active:
            raise ValueError('Дождитесь завершения операции с моделями.')
        if self.active or (self.bridge._interview and self.bridge._interview.active):
            raise ValueError('Дождитесь завершения ответа, интервью или обновления индекса.')

    def dispatch(self, action, payload):
        methods = {'overview': self.overview, 'save_document': self.save_document,
                   'import_documents': self.import_documents, 'export_history': self.export_history,
                   'settings': self.settings, 'save_settings': self.save_settings,
                   'ask': self.ask, 'job': self.snapshot, 'stop': self.stop,
                   'reset': self.reset, 'check_models': self.check_models,
                   'save_folder': self.save_folder, 'backup': self.make_backup,
                   'rename_folder':self.rename_folder,'delete_folder':self.delete_folder,
                   'delete_document':self.delete_document,'delete_session':self.delete_session,
                   'reindex': self.reindex, 'index_job': self.index_snapshot, 'open_folder':self.open_folder}
        if type(action) is not str or action not in methods or type(payload) is not dict:
            raise ValueError('Неизвестная операция рабочего пространства.')
        return methods[action](payload)

    def overview(self, _):
        with self.store.connect() as db:
            counts = {table: db.execute('SELECT count(*) FROM '+table).fetchone()[0]
                      for table in ('profiles', 'documents', 'sessions', 'history')}
            states = [dict(r) for r in db.execute('SELECT state,count(*) AS count FROM history GROUP BY state')]
        return {'counts': counts, 'states': states, 'sessions': self.store.sessions(),
                'categories': core.CATEGORIES, 'folders': self.store.folders()}

    def save_document(self, p):
        self._writable()
        if set(p) != {'id','title','category','body','folder'}:
            raise ValueError('Некорректные поля материала.')
        if any(type(p[k]) is not str for k in ('title','category','body')) or len(p['title']) > 300 or p['category'] not in core.CATEGORIES:
            raise ValueError('Некорректный материал.')
        if type(p['folder']) is not int or p['folder'] not in {f['id'] for f in self.store.folders()}:
            raise ValueError('Папка не найдена.')
        if p['id'] is not None and (type(p['id']) is not int or p['id'] not in {d['id'] for d in self.store.all_docs()}):
            raise ValueError('Материал не найден.')
        backup(self.store)
        return {'id': self.store.save_doc(p['category'], p['title'], p['body'], p['id'], p['folder'])}

    def save_folder(self, p):
        self._writable()
        if set(p) != {'name'} or type(p['name']) is not str or not 1 <= len(p['name'].strip()) <= 200:
            raise ValueError('Укажите название папки до 200 символов.')
        backup(self.store)
        return {'id': self.store.save_folder(p['name'].strip())}

    def _window(self):
        return self.bridge._screen_controller().window

    def import_documents(self, p):
        self._writable()
        if set(p) not in ({'category','folder'},{'category','folder','duplicates'}) or p['category'] not in core.CATEGORIES or type(p['folder']) is not int:
            raise ValueError('Некорректная категория или папка.')
        if p['folder'] not in {f['id'] for f in self.store.folders()}:
            raise ValueError('Папка не найдена.')
        policy=p.get('duplicates','skip')
        if policy not in ('skip','replace','copy'):raise ValueError('Неизвестный режим дубликатов.')
        import webview
        paths = self._window().create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True,
                     file_types=('Материалы (*.txt;*.md;*.pdf;*.docx)',))
        if not paths:
            return {'imported': [], 'skipped': [], 'cancelled': True}
        if isinstance(paths, str):
            paths = (paths,)
        backup(self.store)
        from .material_import import import_batch
        return import_batch(self.store, paths, p['category'], p['folder'], policy)

    def export_history(self, _):
        import webview
        from . import history_export
        from .storage import ROOT
        window = self._window()
        path = window.create_file_dialog(webview.FileDialog.SAVE, save_filename='Voxen-history.txt',
                                         file_types=('Текст (*.txt)',))
        if not path:
            return {'saved': False}
        if isinstance(path, (tuple, list)):
            path = path[0]
        try:
            target = history_export.destination(path, ROOT)
            expected = history_export.current_file(target)
        except OSError as error:
            raise ValueError('Каталог для экспорта недоступен. Проверьте путь и права доступа.') from error
        if expected is not None and not window.create_confirmation_dialog(
                'Замена файла экспорта', f'Заменить существующий файл «{target.name}»?'):
            return {'saved': False}
        text=('\n\n'+'—'*45+'\n\n').join((r['question'] or '')+'\n\n'+(r['answer'] or '') for r in reversed(self.store.history()))
        history_export.publish(target, text, expected)
        return {'saved': True}

    def settings(self, _):
        from .preferences import values
        from .storage import ROOT
        from .model_paths import directory
        folders={name:str(ROOT/name) for name in ('runtime','models','data','temp','logs')}
        folders['models']=str(directory())
        return {'values':values(self.store),'has_key':bool(self.store.get('groq_api_key','')),
                'paths':folders,
                'ocr':'Windows OCR · установленные языки Windows; русский, затем язык профиля Windows',
                'vision':core.VISION_MODEL}

    def save_settings(self, p):
        if set(p)!={'auto_scroll'}:self._writable()
        from .preferences import validate,apply_window
        validate(p)
        backup(self.store)
        with self.store.connect() as db:
            for k,v in p.items():
                if k not in ('key','clear_key'):db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(k,v))
            if p.get('clear_key'):db.execute("DELETE FROM settings WHERE key='groq_api_key'")
            elif p.get('key'):
                from .legacy import secret_store
                db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('groq_api_key',secret_store.protect(p['key'])))
        if self.bridge._screen:
            apply_window(self._window(),self.store,self.bridge._screen)
            if self.store.get('screen_hotkey','1')=='0':self.bridge._screen.unregister_hotkey()
        return self.settings({})

    def rename_folder(self,p):
        self._writable()
        if set(p)!={'id','name'} or type(p['id']) is not int or type(p['name']) is not str or not 1<=len(p['name'].strip())<=200:
            raise ValueError('Некорректная папка.')
        if p['id'] not in {f['id'] for f in self.store.folders()}:raise ValueError('Папка не найдена.')
        backup(self.store);self.store.rename_folder(p['id'],p['name']);return self.overview({})

    def delete_folder(self,p):
        self._writable()
        if set(p)!={'id','confirmed'} or type(p['id']) is not int or p['confirmed'] is not True:raise ValueError('Подтвердите удаление.')
        if len(self.store.folders())<=1:raise ValueError('Последнюю папку удалить нельзя.')
        backup(self.store)
        self.store.delete_folder(p['id'],False) # Populated and profile-owned folders remain protected.
        return self.overview({})

    def delete_document(self,p):
        self._writable()
        if set(p)!={'id','confirmed'} or type(p['id']) is not int or p['confirmed'] is not True:raise ValueError('Подтвердите удаление.')
        doc=next((d for d in self.store.all_docs() if d['id']==p['id']),None)
        if not doc:raise ValueError('Материал не найден.')
        backup(self.store)
        # Preserve imported originals, so the SQLite backup can restore the document.
        with self.store.connect() as db:db.execute("UPDATE documents SET original_file='' WHERE id=?",(p['id'],))
        self.store.delete(p['id']);return {'deleted':True}

    def delete_session(self,p):
        self._writable()
        if set(p)!={'id','confirmed'} or type(p['id']) is not str or not 1<=len(p['id'])<=64 or p['confirmed'] is not True:
            raise ValueError('Подтвердите удаление сессии.')
        if p['id'] not in {s['id'] for s in self.store.sessions()}:raise ValueError('Сессия не найдена.')
        backup(self.store);self.store.delete_session_history(p['id']);return {'deleted':True}

    def reindex(self, _):
        self._writable()
        self.index_cancel.clear()
        with self.lock:
            self.index_job = {'phase': 'running', 'documents': 0, 'changed': 0, 'error': ''}

        def run():
            import logging
            try:
                from .runtime import load
                load()
                import retrieval_local
                backup(self.store)
                documents = self.store.all_docs()
                count = retrieval_local.sync_index(self.store, documents, cancel=self.index_cancel)
                result = {'phase': 'done', 'documents': len(documents), 'changed': count}
            except InterruptedError:
                result = {'phase': 'cancelled'}
            except Exception as error:
                logging.exception('Manual index refresh failed')
                message = str(error) if isinstance(error, ValueError) else 'Не удалось обновить индекс. Повторите попытку и проверьте журнал.'
                result = {'phase': 'error', 'error': message}
            with self.lock:
                self.index_job.update(result)

        self.index_thread = threading.Thread(target=run, name='VoxenIndex', daemon=True)
        self.index_thread.start()
        return self.index_snapshot({})

    def index_snapshot(self, _):
        with self.lock:
            return dict(self.index_job)

    def open_folder(self,p):
        from .storage import ROOT
        import os
        if set(p)!={'name'} or p['name'] not in ('data','logs','models','docs'):raise ValueError('Неизвестная папка.')
        if p['name']=='models':
            from .model_paths import directory
            path=directory()
        else:path=ROOT/p['name']
        path.mkdir(parents=True,exist_ok=True);os.startfile(path)
        return {'opened':True}

    def make_backup(self, _):
        self._writable()
        return {'file': backup(self.store).name}

    def snapshot(self, _):
        with self.lock:return deepcopy(self.job)

    def stop(self, _):
        self.cancel.set()
        self.index_cancel.set()
        return self.snapshot({})

    def reset(self, _):
        if self.active:raise ValueError('Дождитесь ответа.')
        self.dialogue.clear()
        with self.lock:self.job={'phase':'idle','text':'','error':'','sources':[]}
        return self.snapshot({})

    def ask(self, p):
        if self.bridge._models is not None and self.bridge._models.active:
            raise ValueError('Дождитесь завершения операции с моделями.')
        if self.active:raise ValueError('Дождитесь ответа.')
        if set(p) != {'question'} or type(p['question']) is not str or not 1 <= len(p['question'].strip()) <= 12000:
            raise ValueError('Введите вопрос до 12000 символов.')
        from .runtime import load
        load()
        backup(self.store)
        profile=self.store.active_profile()
        if not profile:raise ValueError('Выберите профиль.')
        if self.dialogue_profile != profile['id']:
            self.dialogue.clear();self.dialogue_profile=profile['id']
        mode=self.store.profile_config(profile).get('model_routing',{}).get('mode','local')
        engine=self.bridge._interview
        if not (engine and engine.active):self.store.apply_model_mode(mode)
        provider=engine.session_provider if engine and engine.active else self.store.get('ai_provider','local')
        from . import model_paths
        local_model = model_paths.selected('llm')
        if provider == 'local' and not (local_model and model_paths.present(local_model)):
            raise ValueError('Установите и активируйте Qwen3 в разделе «Модели» либо выберите облачный профиль.')
        question=p['question'].strip()
        prior=list(self.dialogue[-8:])
        self.cancel=threading.Event()
        with self.lock:self.job={'phase':'running','text':'','error':'','sources':[]}
        def run():
            try:
                msgs,sources=core.messages(self.store,question,False,None,prior)
                with self.lock:self.job['sources']=sources
                def token(value):
                    with self.lock:self.job['text']+=value
                length={'Коротко':220,'Обычно':420,'Подробно':750}.get(self.store.get('length','Обычно'),420)
                answer,_,_=core.generate(msgs,self.cancel,token,length,self.store,provider)
                with self.lock:
                    self.job.update(phase='stopped' if self.cancel.is_set() else 'done',text=answer)
                    if not self.cancel.is_set():self.dialogue.append((question,answer))
            except Exception as exc:
                with self.lock:self.job.update(phase='error',error=str(exc)[:500])
        self.thread=threading.Thread(target=run,name='VoxenPlayground',daemon=True)
        self.thread.start()
        return self.snapshot({})

    def check_models(self, _):
        from .runtime import load
        load()
        import retrieval_local
        core.ensure_server()
        return {'qwen':core.ready(),'vision':core.vision_ready(),'embedding':retrieval_local.embedding_ready(),
                'reranker':retrieval_local.reranker_ready()}
