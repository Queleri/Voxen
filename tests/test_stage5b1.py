import ctypes
from ctypes import wintypes
import errno
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from backend import history_export, runtime
from backend.bridge import Bridge, core
from backend.storage import ROOT


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=ROOT/'evidence')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        path = self.root/'cases.sqlite3'
        core.Store(path)
        self.bridge = Bridge(path)
        self.store = self.bridge._store
        self.folder = self.store.folders()[0]['id']

    def write(self, name, data):
        path = self.root/name
        path.write_bytes(data)
        return path

    def batch(self, paths, policy='skip'):
        window = Mock()
        window.create_file_dialog.return_value = tuple(map(str, paths))
        with patch.object(self.bridge, '_screen_controller', return_value=Mock(window=window)):
            return self.bridge.workspace('import_documents', {
                'category': 'Другие материалы', 'folder': self.folder, 'duplicates': policy,
            })

    def test_parse_failure_reverts_insert_replacement_and_new_originals(self):
        existing = self.write('existing.txt', b'Before replacement')
        self.assertTrue(self.batch([existing])['ok'])
        documents = self.store.all_docs()
        old_files = set((self.root/'originals').iterdir())
        existing.write_text('Updated', encoding='utf-8')
        fresh = self.write('new.txt', b'New material')
        broken = self.write('bad.pdf', b'not a PDF')
        self.store.set('enhanced_retrieval', '1')
        runtime.load()
        import retrieval_local
        with patch.object(retrieval_local, 'schedule_sync') as schedule:
            result = self.batch([existing, fresh, broken], 'replace')
        self.assertFalse(result['ok'])
        self.assertIn('bad.pdf', result['error'])
        self.assertEqual(self.store.all_docs(), documents)
        self.assertEqual(set((self.root/'originals').iterdir()), old_files)
        schedule.assert_not_called()

    def test_second_sqlite_insert_failure_cleans_owned_originals(self):
        first = self.write('first.txt', b'First material')
        second = self.write('second.txt', b'Second material')
        with self.store.connect() as db:
            db.executescript("""
                CREATE TRIGGER block_second BEFORE INSERT ON documents
                WHEN NEW.file_name='second.txt'
                BEGIN SELECT RAISE(ABORT,'QA transaction failure'); END;
            """)
        self.assertFalse(self.batch([first, second])['ok'])
        self.assertEqual(self.store.all_docs(), [])
        self.assertEqual(list((self.root/'originals').iterdir()), [])

    def test_unsupported_skip_and_duplicate_seen_inside_transaction(self):
        first = self.write('first.txt', b'Identical content')
        duplicate = self.write('duplicate.md', b'Identical content')
        unsupported = self.write('ignore.bin', b'Unsupported')
        result = self.batch([first, unsupported, duplicate])
        self.assertTrue(result['ok'], result)
        self.assertEqual(len(result['data']['imported']), 1)
        self.assertEqual(len(result['data']['skipped']), 2)
        self.assertEqual(len(self.store.all_docs()), 1)
        self.assertTrue(self.batch([duplicate], 'copy')['ok'])
        self.assertEqual(len(self.store.all_docs()), 2)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=ROOT.parent)
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.target = self.root/'history.txt'
        self.target.write_bytes(b'old report')
        self.expected = history_export.current_file(self.target)

    def test_publish_confirmed_complete_utf8_with_bom(self):
        history_export.publish(self.target, 'Ответ', self.expected)
        self.assertEqual(self.target.read_text(encoding='utf-8-sig'), 'Ответ')
        self.assertTrue(self.target.read_bytes().startswith(b'\xef\xbb\xbf'))

    def test_existing_file_after_initial_absence_and_changed_file_are_preserved(self):
        for expected in (None, self.expected):
            with self.subTest(expected=expected):
                self.target.write_bytes(b'Changed after confirmation')
                with self.assertRaises(ValueError):
                    history_export.publish(self.target, 'replacement', expected)
                self.assertEqual(self.target.read_bytes(), b'Changed after confirmation')
                self.assertEqual(list(self.root.glob('.voxen-export-*')), [])

    def test_windows_locked_file_keeps_complete_previous_report(self):
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                           ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        create.restype = wintypes.HANDLE
        handle = create(str(self.target), 0x80000000, 1, None, 3, 0x80, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        close = kernel.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        try:
            with self.assertRaisesRegex(ValueError, 'закройте файл'):
                history_export.publish(self.target, 'new', self.expected)
        finally:
            close(handle)
        self.assertEqual(self.target.read_bytes(), b'old report')
        self.assertEqual(list(self.root.glob('.voxen-export-*')), [])

    def test_permission_error_has_actionable_message(self):
        with patch.object(history_export.tempfile, 'NamedTemporaryFile',
                          side_effect=PermissionError(errno.EACCES, 'QA denied')):
            with self.assertRaisesRegex(ValueError, 'права доступа'):
                history_export.publish(self.target, 'new', self.expected)
        self.assertEqual(self.target.read_bytes(), b'old report')

    def test_interruption_and_disk_full_remove_temp_and_preserve_old_report(self):
        for error, expected_error in ((InterruptedError(), ValueError), (KeyboardInterrupt(), KeyboardInterrupt),
                                      (OSError(errno.ENOSPC, 'QA full'), ValueError)):
            with self.subTest(error=error):
                def partial(stream, content):
                    stream.write(b'unfinished bytes')
                    raise error
                with patch.object(history_export, '_write', side_effect=partial):
                    with self.assertRaises(expected_error) as caught:
                        history_export.publish(self.target, 'new', self.expected)
                if getattr(error,'errno',None)==errno.ENOSPC:
                    self.assertIn('свободного места', str(caught.exception))
                self.assertEqual(self.target.read_bytes(), b'old report')
                self.assertEqual(list(self.root.glob('.voxen-export-*')), [])

    def test_missing_directory_and_protected_destination(self):
        with self.assertRaises(FileNotFoundError):
            history_export.destination(self.root/'absent'/'report.txt', ROOT)
        for target in (ROOT/'report.txt', Path('relative.txt'), self.root/'report.txt:stream',
                       self.root/'report.sqlite3'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                history_export.destination(target, ROOT)


class IndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime.load()
        import retrieval_local
        cls.retrieval = retrieval_local

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=ROOT/'evidence')
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        path = self.root/'index.sqlite3'
        core.Store(path)
        self.bridge = Bridge(path)
        self.store = self.bridge._store

    @staticmethod
    def response():
        return io.BytesIO(json.dumps({'embeddings': [[1,1]]}).encode())

    def test_connection_reset_retries_only_safe_embedding_request(self):
        with patch.object(core, 'ensure_server') as ensure, patch.object(
                self.retrieval, '_request', side_effect=[ConnectionResetError(), self.response()]) as request, patch.object(
                self.retrieval.time, 'sleep') as sleep:
            self.assertEqual(len(self.retrieval._embed(['test'])), 1)
        self.assertEqual(ensure.call_count, 2)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(request.call_args.kwargs['timeout'], 45)
        sleep.assert_called_once_with(.4)

    def test_unavailable_server_is_bounded_and_permanent_http_is_not_retried(self):
        result = URLError(ConnectionRefusedError())
        with patch.object(core, 'ensure_server'), patch.object(
                self.retrieval, '_request', side_effect=result) as request, patch.object(self.retrieval.time, 'sleep') as sleep:
            with self.assertRaisesRegex(ValueError, 'Ollama недоступен'):
                self.retrieval._embed(['test'])
        self.assertEqual(request.call_count, 3)
        self.assertEqual([x.args[0] for x in sleep.call_args_list], [.4,.8])
        with patch.object(core, 'ensure_server'), patch.object(
                self.retrieval, '_request', side_effect=HTTPError('local', 404, 'not installed', {}, None)) as request:
            with self.assertRaisesRegex(ValueError, 'HTTP 404'):
                self.retrieval._embed(['test'])
        request.assert_called_once()

    def test_transport_timeout_and_cancellation_between_attempts(self):
        cancel = threading.Event()
        def stalled(*args, **kwargs):
            cancel.set()
            raise TimeoutError('QA timeout')
        with patch.object(core, 'ensure_server'), patch.object(self.retrieval, '_request', side_effect=stalled) as request:
            with self.assertRaises(InterruptedError):
                self.retrieval._embed(['test'],cancel=cancel)
        request.assert_called_once()

    def test_failed_index_rolls_back_vectors_and_status_then_resumes(self):
        folder = self.store.folders()[0]['id']
        first = self.store.save_doc('Другие материалы', 'One', 'Synthetic first', folder_id=folder)
        second = self.store.save_doc('Другие материалы', 'Two', 'Synthetic second', folder_id=folder)
        with self.store.connect() as connection:
            connection.execute("UPDATE documents SET index_status='pending'")
        from numpy import array
        vector = array([1,0],dtype='float32')
        with patch.object(self.retrieval, '_embed', side_effect=[[vector], ConnectionResetError()]):
            with self.assertRaises(ConnectionResetError):
                self.retrieval.sync_index(self.store)
        with closing(sqlite3.connect(self.root/'retrieval.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM chunks').fetchone()[0], 0)
        self.assertEqual({d['index_status'] for d in self.store.all_docs()}, {'pending'})
        with patch.object(self.retrieval, '_embed', return_value=[vector]) as embed:
            self.assertEqual(self.retrieval.sync_index(self.store), 2)
            self.assertEqual(self.retrieval.sync_index(self.store), 0)
            self.assertEqual(embed.call_count, 2)
        with closing(sqlite3.connect(self.root/'retrieval.sqlite3')) as db:
            rows = db.execute('SELECT document_id FROM chunks ORDER BY document_id').fetchall()
            self.assertEqual(rows, [(first,), (second,)])

    def test_background_index_releases_bridge_and_reports_cancellation(self):
        started = threading.Event()
        def index(store, docs, *, cancel):
            started.set()
            if not cancel.wait(5):
                raise AssertionError('QA cancellation not signalled')
            raise InterruptedError()
        with patch.object(self.retrieval, 'sync_index', side_effect=index):
            self.assertEqual(self.bridge.workspace('reindex', {})['data']['phase'], 'running')
            self.assertTrue(started.wait(3))
            try:
                self.assertTrue(self.bridge.get_bootstrap()['ok'])
                self.assertFalse(self.bridge.workspace('reindex', {})['ok'])
            finally:
                self.bridge.workspace('stop', {})
                self.bridge._workspace.index_thread.join(5)
            self.assertEqual(self.bridge.workspace('index_job', {})['data']['phase'], 'cancelled')
