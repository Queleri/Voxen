import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from unittest.mock import patch
from backend.bridge import Bridge
from backend.storage import ROOT,DB

class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'evidence')
        self.path=Path(self.temp.name)/'qa.sqlite3'
        with closing(sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(self.path)) as dst:src.backup(dst)
        self.api=Bridge(self.path)
    def tearDown(self):self.temp.cleanup()
    def op(self,action,payload=None):
        r=self.api.workspace(action,payload or {});self.assertTrue(r['ok'],r);return r['data']
    def test_material_edit_restart_and_backup(self):
        folder=self.op('save_folder',{'name':'Stage4 isolated folder'})['id']
        doc={'id':None,'title':'QA text','category':'Другие материалы','body':'First text','folder':folder}
        doc['id']=self.op('save_document',doc)['id'];doc['body']='Edited text'
        self.op('save_document',doc)
        other=Bridge(self.path)
        self.assertEqual(other.get_material(doc['id'])['data']['body'],'Edited text')
        self.assertTrue(list((self.path.parent/'backups').glob('*.sqlite3')))
        self.assertFalse(self.api.workspace('delete_document',{'id':doc['id'],'confirmed':False})['ok'])
        self.op('delete_document',{'id':doc['id'],'confirmed':True})
        self.op('rename_folder',{'id':folder,'name':'Renamed QA'})
        self.op('delete_folder',{'id':folder,'confirmed':True})
    def test_settings_persistence_secret_redaction_and_validation(self):
        self.op('save_settings',{'pause':'1.7','session_opacity':'0.85','screen_hotkey':'0','auto_scroll':'0','key':'gsk_QA_NOT_A_REAL_KEY'})
        other=Bridge(self.path).workspace('settings',{})['data']
        self.assertEqual(other['values']['pause'],'1.7');self.assertTrue(other['has_key'])
        self.assertNotIn('gsk_',json.dumps(other))
        for p in ({'pause':'nan'},{'pause':'6'},{'session_opacity':'0'},{'audio_device':'../../x'},{'unexpected':'1'}):
            self.assertFalse(self.api.workspace('save_settings',p)['ok'])
        self.op('save_settings',{'clear_key':True});self.assertFalse(self.op('settings')['has_key'])
    def test_custom_model_directory_is_shared_by_settings_and_folder_button(self):
        directory=Path(self.temp.name)/'custom-models'
        with patch('backend.model_paths.directory',return_value=directory),patch('os.startfile') as explorer:
            self.assertEqual(self.op('settings')['paths']['models'],str(directory))
            self.op('open_folder',{'name':'models'})
        explorer.assert_called_once_with(directory)
        self.assertTrue(directory.is_dir())
    def test_chat_second_turn_uses_real_engine_conversation_format(self):
        from backend.legacy import core
        pid=self.api.save_profile({'name':'QA local','role':'QA','model':'local'})['data']['saved_id'];self.api.activate_profile(pid)
        conversations=[]
        original=core.messages
        def messages(*args):
            conversations.append(args[4]);return original(*args)
        with patch('backend.model_paths.present',return_value=True),patch.object(core,'messages',side_effect=messages),patch.object(core,'generate',return_value=('QA answer',[],{})):
            for question in ('First question','Second question'):
                self.op('ask',{'question':question})
                self.api._workspace.thread.join(10)
                self.assertEqual(self.op('job')['phase'],'done')
        self.assertEqual(conversations[1],[('First question','QA answer')])
    def test_arbitrary_actions_and_import_paths_rejected(self):
        for action,p in [('__dict__',{}),('open_folder',{'name':ROOT.anchor}),('save_document',{})]:
            self.assertFalse(self.api.workspace(action,p)['ok'])
    def test_import_replace_and_delete_preserve_originals_for_restore(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        fixture=self.path.parent/'roundtrip.txt';fixture.write_text('First imported version',encoding='utf-8')
        window=SimpleNamespace(create_file_dialog=Mock(return_value=(str(fixture),)))
        folder=self.api._store.folders()[0]['id']
        with patch.object(self.api,'_screen_controller',return_value=SimpleNamespace(window=window)):
            first=self.op('import_documents',{'category':'Другие материалы','folder':folder,'duplicates':'skip'})['imported'][0][0]
            old=next(d for d in self.api._store.all_docs() if d['id']==first)['original_file']
            fixture.write_text('Replacement version',encoding='utf-8')
            second=self.op('import_documents',{'category':'Другие материалы','folder':folder,'duplicates':'replace'})['imported'][0][0]
        self.assertEqual(first,second)
        current=next(d for d in self.api._store.all_docs() if d['id']==first)
        self.assertEqual(current['body'],'Replacement version')
        self.assertTrue((self.path.parent/'originals'/old).is_file())
        self.op('delete_document',{'id':first,'confirmed':True})
        self.assertTrue((self.path.parent/'originals'/current['original_file']).is_file())
    def test_session_delete_is_confirmed_and_recoverable(self):
        sid=self.api._store.start_session('QA isolated history')
        aid=self.api._store.begin_answer('QA question',sid)
        self.api._store.update_answer(aid,'QA answer','complete');self.api._store.finish_session(sid)
        self.assertFalse(self.api.workspace('delete_session',{'id':sid,'confirmed':False})['ok'])
        self.op('delete_session',{'id':sid,'confirmed':True})
        self.assertEqual(self.api.get_interview_history(sid)['data'],[])
        restored=False
        for path in (self.path.parent/'backups').glob('*.sqlite3'):
            with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
                if db.execute('SELECT 1 FROM history WHERE session_id=?',(sid,)).fetchone():restored=True
        self.assertTrue(restored)
    def test_orphan_capture_cleanup_is_scoped(self):
        from backend.screen import ScreenController
        c=ScreenController(None,lambda:None,'stage4-qa-cleanup')
        orphan=c.temp_dir/'voxen-capture-orphan.png';safe=c.temp_dir/'user-document.txt'
        orphan.write_bytes(b'QA');safe.write_text('keep')
        ScreenController(None,lambda:None,'stage4-qa-cleanup')
        self.assertFalse(orphan.exists());self.assertTrue(safe.exists());safe.unlink()
    def test_clean_first_run_has_no_user_data(self):
        from backend import storage
        path=self.path.parent/'clean.sqlite3'
        with patch.object(storage,'DB',path),patch.object(storage,'DATA',self.path.parent):storage.initialize()
        clean=Bridge(path)
        self.assertEqual(clean.list_materials()['data'],[])
        self.assertEqual(len(clean.get_bootstrap()['data']['profiles']),1)
        self.assertFalse(clean.workspace('settings',{})['data']['has_key'])

if __name__=='__main__':unittest.main()
