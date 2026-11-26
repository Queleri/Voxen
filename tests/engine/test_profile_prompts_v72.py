"""Owned regression migrated from the private baseline; current engine only."""
from tests.engine import _production
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
import core


def config(prompt, language='Русский', points='До 2 пунктов', length='Обычно'):
    return {
        'system_prompt':prompt,
        'knowledge_sources':[],
        'question_bank_ids':[],
        'selected_material_ids':[],
        'stt_terms':[],
        'answer_settings':{
            'language':language,
            'points':points,
            'length':length,
            'template':core.DEFAULT_ANSWER_TEMPLATE,
        },
        'model_routing':{'mode':'accurate'},
    }


class ProfilePromptTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'profile.sqlite3'
        self.store=core.Store(self.path)

    def test_profiles_keep_independent_prompts_and_backend_switches(self):
        a=self.store.save_profile('A','Role A',config=config('PROMPT_A'))
        b=self.store.save_profile('B','Role B',config=config('PROMPT_B'))
        self.store.activate_profile(a)
        system_a=core.messages(self.store,'Question')[0][0]['content']
        self.assertIn('PROMPT_A',system_a); self.assertNotIn('PROMPT_B',system_a)
        self.store.activate_profile(b)
        system_b=core.messages(self.store,'Question')[0][0]['content']
        self.assertIn('PROMPT_B',system_b); self.assertNotIn('PROMPT_A',system_b)
        self.store.activate_profile(a)
        self.assertIn('PROMPT_A',core.messages(self.store,'Question')[0][0]['content'])

    def test_editing_b_does_not_change_a_and_restart_persists(self):
        a=self.store.save_profile('A','Role A',config=config('A_ORIGINAL'))
        b=self.store.save_profile('B','Role B',config=config('B_ORIGINAL'))
        self.store.activate_profile(b)
        self.store.update_active_profile_style('Английский','До 3 пунктов','Template B','B_EDITED','Подробно')
        self.assertEqual(self.store.profile_config(a)['system_prompt'],'A_ORIGINAL')
        reopened=core.Store(self.path)
        self.assertEqual(reopened.profile_config(a)['system_prompt'],'A_ORIGINAL')
        self.assertEqual(reopened.profile_config(b)['system_prompt'],'B_EDITED')
        self.assertEqual(reopened.profile_config(b)['answer_settings']['length'],'Подробно')

    def test_limit_and_new_profile_do_not_overwrite_existing(self):
        a=self.store.save_profile('A','Role A',config=config('A'*12000))
        self.store.activate_profile(a)
        self.store.update_active_profile_style('Русский','Без списка','T','Б'*12000)
        with self.assertRaisesRegex(ValueError,'12 000'):
            self.store.update_active_profile_style('Русский','Без списка','T','В'*12001)
        b=self.store.save_profile('New','Role B')
        self.assertEqual(self.store.profile_config(a)['system_prompt'],'Б'*12000)
        self.assertEqual(self.store.profile_config(b)['system_prompt'],core.DEFAULT_PROFILE_PROMPT)

    def test_legacy_global_prompt_migrates_once_to_oldest_profile(self):
        self.store.set('prompt','LEGACY_1C_PROMPT')
        first=self.store.save_profile('Основной профиль','Junior 1С',config=config('OLD_DEFAULT'))
        second=self.store.save_profile('Manager','Manager',config=config('MANAGER_PROMPT'))
        self.store.activate_profile(second)
        reopened=core.Store(self.path)
        self.assertEqual(reopened.profile_config(first)['system_prompt'],'LEGACY_1C_PROMPT')
        self.assertEqual(reopened.profile_config(second)['system_prompt'],'MANAGER_PROMPT')
        self.assertEqual(reopened.active_profile()['id'],second)
        reopened.set('prompt','CHANGED_LEGACY_SHOULD_BE_IGNORED')
        again=core.Store(self.path)
        self.assertEqual(again.profile_config(first)['system_prompt'],'LEGACY_1C_PROMPT')


class FileDialogTests(unittest.TestCase):
    def test_react_multi_file_dialog_uses_current_window(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from backend.workspace import Workspace
        import webview
        with tempfile.TemporaryDirectory() as folder:
            store=core.Store(Path(folder)/'test.sqlite3')
            window=Mock();window.create_file_dialog.return_value=('a.txt','b.txt')
            workspace=Workspace(SimpleNamespace(_store=store,_models=None,_interview=None,
                                _screen_controller=lambda:SimpleNamespace(window=window)))
            expected={'imported':[(1,'created')],'skipped':[]}
            with patch('backend.material_import.import_batch',return_value=expected) as batch:
                self.assertEqual(workspace.import_documents({'category':'Резюме','folder':store.active_folder_id()}),expected)
            window.create_file_dialog.assert_called_once_with(webview.FileDialog.OPEN,allow_multiple=True,
                          file_types=('Материалы (*.txt;*.md;*.pdf;*.docx)',))
            self.assertEqual(batch.call_args.args[1],('a.txt','b.txt'))

    def test_react_file_dialog_cancel_preserves_materials(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from backend.workspace import Workspace
        with tempfile.TemporaryDirectory() as folder:
            store=core.Store(Path(folder)/'test.sqlite3');store.save_doc('Резюме','Keep','KEEP')
            window=Mock();window.create_file_dialog.return_value=None
            workspace=Workspace(SimpleNamespace(_store=store,_models=None,_interview=None,
                                _screen_controller=lambda:SimpleNamespace(window=window)))
            with patch('backend.material_import.import_batch') as batch:
                self.assertTrue(workspace.import_documents({'category':'Резюме','folder':store.active_folder_id()})['cancelled'])
                batch.assert_not_called()
            self.assertEqual(store.all_docs()[0]['body'],'KEEP')
