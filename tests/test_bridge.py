import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from backend.bridge import Bridge, core
from backend.storage import ROOT, DB, InstanceLock
from desktop import start_assets
from urllib.request import Request, urlopen
from urllib.error import HTTPError

class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / 'evidence')
        self.path = Path(self.temp.name) / 'copy.sqlite3'
        with closing(sqlite3.connect(DB)) as source, closing(sqlite3.connect(self.path)) as target:
            source.backup(target)
        self.api = Bridge(self.path)
        self.data = self.api.get_bootstrap()['data']

    def tearDown(self):
        self.temp.cleanup()

    def create(self):
        result = self.api.save_profile({'name': 'QA Python', 'role': 'Python Developer'})
        self.assertTrue(result['ok'], result)
        return result['data']['saved_id']

    def test_real_profiles_and_no_secret_settings(self):
        self.assertGreaterEqual(len(self.data['profiles']), 2)
        self.assertGreaterEqual(len(self.data['materials']), 7)
        self.api._store.set('groq_api_key', 'SECRET_SENTINEL')
        self.assertNotIn('SECRET_SENTINEL', json.dumps(self.api.get_bootstrap()))
        self.assertNotIn('settings', self.data)

    def test_new_profile_has_no_inherited_sources(self):
        pid = self.create()
        p = self.api.get_profile(pid)['data']
        self.assertEqual(p['primary'], [])
        self.assertEqual(p['shared'], [])
        self.api.activate_profile(pid)
        self.assertEqual(self.api._store.docs(), [])

    def test_crud_survives_reopen(self):
        pid = self.create()
        self.assertTrue(self.api.save_profile({'id':pid,'name':'Renamed','role':'QA'})['ok'])
        self.assertEqual(Bridge(self.path).get_profile(pid)['data']['name'], 'Renamed')
        self.assertFalse(self.api.delete_profile(pid, False)['ok'])
        self.assertTrue(self.api.delete_profile(pid, True)['ok'])
        self.assertFalse(Bridge(self.path).get_profile(pid)['ok'])

    def test_primary_shared_isolation_and_persistence(self):
        before = self.api.get_profile(self.data['profiles'][0]['id'])['data']
        pid = self.create()
        a,b = [d['id'] for d in self.data['materials'][:2]]
        self.assertTrue(self.api.save_profile_sources(pid,[a],[b])['ok'])
        api = Bridge(self.path)
        self.assertEqual(api.get_profile(pid)['data']['primary'],[a])
        self.assertEqual(api.get_profile(pid)['data']['shared'],[b])
        self.assertEqual(api.get_profile(before['id'])['data'],before)
        self.assertTrue(api.save_profile_sources(pid,[],[])['ok'])
        self.assertEqual(api.get_profile(pid)['data']['primary'],[])
        api.activate_profile(pid)
        self.assertEqual(api._store.docs(),[])

    def test_activation_and_removal_choose_existing_profile(self):
        pid = self.create()
        self.assertEqual(self.api.activate_profile(pid)['data']['active_id'],pid)
        self.assertNotEqual(self.api.delete_profile(pid,True)['data']['active_id'],pid)

    def test_unknown_fields_are_preserved_on_update(self):
        row = self.api._store.profiles()[0]
        cfg = self.api._store.profile_config(row)
        cfg['future_field']={'keep':True}
        cfg['model_routing']['future_routing']='preserve'
        self.api._store.save_profile(row['name'],row['role'],'Company','Notes',row['id'],cfg)
        self.assertTrue(self.api.save_profile({'id':row['id'],'name':'Updated'})['ok'])
        actual = self.api._store.profile_config(row['id'])
        self.assertEqual(actual['future_field'],{'keep':True})
        self.assertEqual(actual['model_routing']['future_routing'],'preserve')
        self.assertEqual(self.api.get_profile(row['id'])['data']['company'],'Company')

    def test_validation_no_partial_write(self):
        pid = self.create()
        before = self.api.get_profile(pid)
        bad = [{'name':''},{'role':' '},{'prompt':'x'*12001},{'model':'openai'},
               {'primary':[999999]},{'primary':[True]},{'primary':[1],'shared':[1]},
               {'folder':999999},{'terms':[1]},{'arbitrary_code':'print(1)'},{'notes':None}]
        for patch_ in bad:
            with self.subTest(patch=list(patch_)):
                self.assertFalse(self.api.save_profile(dict(id=pid,**patch_))['ok'])
                self.assertEqual(self.api.get_profile(pid),before)

    def test_invalid_ids_and_missing_material(self):
        for value in (None,True,'1',-1,0,999999):
            self.assertFalse(self.api.get_profile(value)['ok'])
            self.assertFalse(self.api.get_material(value)['ok'])

    def test_speech_terms_normalized_without_touching_pipeline(self):
        pid=self.create()
        self.assertTrue(self.api.save_profile({'id':pid,'terms':[' Python ', 'python','', 'общий   модуль']})['ok'])
        self.assertEqual(self.api.get_profile(pid)['data']['terms'],['Python','общий модуль'])

    def test_last_profile_cannot_be_removed(self):
        for p in self.api._store.profiles()[1:]:
            self.api.delete_profile(p['id'],True)
        pid = self.api._store.profiles()[0]['id']
        self.assertFalse(self.api.delete_profile(pid,True)['ok'])

    def test_missing_database_does_not_create_empty_storage(self):
        with self.assertRaises(FileNotFoundError):
            Bridge(Path(self.temp.name)/'absent.sqlite3')
        self.assertFalse((Path(self.temp.name)/'absent.sqlite3').exists())
        with self.assertRaises(FileNotFoundError):
            Bridge(ROOT.parent/'outside-voxen'/'profile.sqlite3')

    def test_preview_uses_saved_text_even_without_original(self):
        doc = self.api._store.all_docs()[0]
        with self.api._store.connect() as db:
            db.execute('UPDATE documents SET original_file=? WHERE id=?',('missing.docx',doc['id']))
        self.assertEqual(self.api.get_material(doc['id'])['data']['body'],doc['body'])

    def test_python_failure_safe_error_envelope(self):
        with patch.object(self.api._store,'all_docs',side_effect=RuntimeError('secret error')), self.assertLogs(level='ERROR'):
            result = self.api.list_materials()
        self.assertFalse(result['ok'])
        self.assertNotIn('secret error',result['error'])

    def test_single_instance_lock(self):
        with InstanceLock(self.path):
            with self.assertRaises(RuntimeError):
                with InstanceLock(self.path): pass

    def test_no_models_or_tk_loaded_by_bridge(self):
        import sys
        for name in ('tkinter','webview','torch','whisper','groq','audio_capture','retrieval'):
            self.assertNotIn(name,sys.modules)

class AssetSecurityTests(unittest.TestCase):
    def test_only_built_assets_are_exposed(self):
        server,url = start_assets()
        try:
            with urlopen(url) as r:
                html = r.read().decode()
                self.assertIn('assets/index-',html)
                self.assertNotIn('/src/main.tsx',html)
            for path in ('../data/profile.sqlite3','../../backend/bridge.py','js_api/arbitrary'):
                with self.assertRaises(HTTPError):urlopen(url.replace('index.html',path))
            with self.assertRaises(HTTPError):urlopen(Request(url,headers={'Origin':'https://evil.example'}))
            with self.assertRaises(HTTPError):urlopen(Request(url,headers={'Host':'evil.example'}))
            with self.assertRaises(HTTPError):urlopen(Request(url,data=b'{}',method='POST'))
        finally:
            server.shutdown();server.server_close()

if __name__=='__main__':unittest.main()
