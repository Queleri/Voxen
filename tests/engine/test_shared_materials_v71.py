"""Owned regression migrated from the private baseline; current engine only."""
from tests.engine import _production
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
import core
import retrieval_local
from types import SimpleNamespace


class SharedMaterialLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name)
        self.store=core.Store(self.root/'data'/'profile.sqlite3')
        self.folder=self.store.active_folder_id()

    def tearDown(self):self.temp.cleanup()

    def profile(self,name,ids,prompt='PROMPT',terms=None):
        return self.store.save_profile(name,name,config={
            'system_prompt':prompt,'knowledge_sources':[self.folder],'question_bank_ids':[],
            'selected_material_ids':list(ids),'stt_terms':terms or [],
            'answer_settings':{'language':'Русский','points':'Без списка','template':'T','length':'Коротко'},
            'model_routing':{'mode':'local'}})

    def test_01_material_survives_restart(self):
        material=self.store.save_doc('Резюме','Resume','FACT')
        reopened=core.Store(self.store.path)
        self.assertEqual([row['id'] for row in reopened.all_docs()],[material])

    def test_02_profile_uses_selected_material(self):
        material=self.store.save_doc('Опыт работы','Experience','ONLY_A')
        profile=self.profile('A',[material]); self.store.activate_profile(profile)
        self.assertEqual([row['id'] for row in self.store.docs()],[material])

    def test_03_one_material_is_shared_without_copy(self):
        material=self.store.save_doc('Резюме','Shared','ONE_COPY')
        self.profile('A',[material]); self.profile('B',[material])
        self.assertEqual(len(self.store.all_docs()),1)
        self.assertEqual({row['name'] for row in self.store.profiles_using_material(material)},{'A','B'})

    def test_04_detach_from_b_keeps_a(self):
        material=self.store.save_doc('Резюме','Shared','ONE_COPY')
        a=self.profile('A',[material]); b=self.profile('B',[material])
        self.store.set_profile_materials(b,[])
        self.assertEqual([row['name'] for row in self.store.profiles_using_material(material)],['A'])
        self.store.activate_profile(a); self.assertEqual([row['id'] for row in self.store.docs()],[material])

    def test_05_profile_switch_isolates_retrieval_documents(self):
        first=self.store.save_doc('Технический банк','Tech','TECH'); second=self.store.save_doc('HR-банк','HR','HR')
        a=self.profile('A',[first]); b=self.profile('B',[second])
        self.store.activate_profile(a); self.assertEqual([row['id'] for row in self.store.docs()],[first])
        self.store.activate_profile(b); self.assertEqual([row['id'] for row in self.store.docs()],[second])

    def test_06_prompt_switches_with_profile(self):
        a=self.profile('A',[],'PROMPT_A'); b=self.profile('B',[],'PROMPT_B')
        self.store.activate_profile(a); self.assertIn('PROMPT_A',core.messages(self.store,'Q')[0][0]['content'])
        self.store.activate_profile(b); system=core.messages(self.store,'Q')[0][0]['content']
        self.assertIn('PROMPT_B',system); self.assertNotIn('PROMPT_A',system)

    def test_07_stt_terms_switch_with_profile(self):
        a=self.profile('A',[],terms=['TERM_A']); b=self.profile('B',[],terms=['TERM_B'])
        self.store.activate_profile(a); self.assertIn('TERM_A',core.transcription_prompt(self.store))
        self.store.activate_profile(b); prompt=core.transcription_prompt(self.store)
        self.assertIn('TERM_B',prompt); self.assertNotIn('TERM_A',prompt)

    def test_08_delete_removes_chunks_and_profile_links(self):
        material=self.store.save_doc('Другие материалы','Delete','TEXT'); a=self.profile('A',[material]); b=self.profile('B',[material])
        with retrieval_local._connect(self.store) as db:
            db.execute('INSERT INTO chunks VALUES (?,?,?,?,?,?,?)',(material,0,'test','hash','text','{}',np.ones(2,dtype=np.float32).tobytes()))
        self.store.delete(material)
        self.assertFalse(self.store.all_docs())
        self.assertFalse(self.store.profile_config(a)['selected_material_ids']); self.assertFalse(self.store.profile_config(b)['selected_material_ids'])
        with retrieval_local._connect(self.store) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM chunks').fetchone()[0],0)

    def test_09_duplicate_is_detected_by_name_or_hash(self):
        first=self.root/'same.txt'; first.write_text('CONTENT',encoding='utf-8')
        with patch('retrieval_local.schedule_sync'):
            material,_=self.store.import_or_replace_document(first,'Резюме')
        same_content=self.root/'copy.md'; same_content.write_text('CONTENT',encoding='utf-8')
        self.assertEqual(self.store.find_duplicate_document(first)['id'],material)
        self.assertEqual(self.store.find_duplicate_document(same_content)['id'],material)
        self.assertEqual(len(self.store.all_docs()),1)

    def test_10_legacy_config_migrates_and_persists_selected_ids(self):
        regular=self.store.save_doc('Опыт работы','Experience','FACT'); bank=self.store.save_doc('Вопросы и ответы','Bank','Q A')
        profile=self.store.save_profile('Legacy','Role',config={'system_prompt':'OLD','knowledge_sources':[self.folder],
            'question_bank_ids':[bank],'stt_terms':['LEGACY'],'answer_settings':{},'model_routing':{'mode':'local'}})
        reopened=core.Store(self.store.path); config=reopened.profile_config(profile)
        self.assertEqual(set(config['selected_material_ids']),{regular,bank})
        raw=next(row for row in reopened.profiles() if row['id']==profile)['config']
        self.assertIn('selected_material_ids',json.loads(raw))

    def test_11_same_filename_can_be_kept_separate_for_two_profiles(self):
        first=self.root/'candidate_a'/'resume.txt'; second=self.root/'candidate_b'/'resume.txt'
        first.parent.mkdir(); second.parent.mkdir()
        first.write_text('CANDIDATE A RESUME',encoding='utf-8')
        second.write_text('CANDIDATE B RESUME',encoding='utf-8')
        with patch('retrieval_local.schedule_sync'):
            first_id,state=self.store.import_or_replace_document(first,'Резюме')
            profile_a=self.profile('A',[first_id]); profile_b=self.profile('B',[])
            from backend.material_import import import_batch
            imported=import_batch(self.store,[second],'Резюме',self.folder,'copy')
            second_id=imported['imported'][0][0]
            self.store.attach_materials_to_profile(profile_b,[second_id])
        self.assertNotEqual(first_id,second_id)
        self.assertEqual(self.store.find_duplicate_document(second)['id'],second_id)
        self.store.activate_profile(profile_a)
        self.assertEqual(self.store.docs()[0]['body'],'CANDIDATE A RESUME')
        self.store.activate_profile(profile_b)
        self.assertEqual(self.store.docs()[0]['body'],'CANDIDATE B RESUME')

    def test_12_react_import_policy_can_replace_or_skip(self):
        from backend.material_import import import_batch
        path=self.root/'resume.txt';path.write_text('EXISTING RESUME',encoding='utf-8')
        doc_id,_=self.store.import_or_replace_document(path,'Резюме')
        path.write_text('UPDATED RESUME',encoding='utf-8')
        skipped=import_batch(self.store,[path],'Резюме',self.folder,'skip')
        self.assertTrue(skipped['skipped']);self.assertEqual(self.store.all_docs()[0]['body'],'EXISTING RESUME')
        replaced=import_batch(self.store,[path],'Резюме',self.folder,'replace')
        self.assertEqual(replaced['imported'],[(doc_id,'updated')])
        self.assertEqual(len(self.store.all_docs()),1)
        self.assertEqual(self.store.all_docs()[0]['body'],'UPDATED RESUME')


if __name__=='__main__':unittest.main()
