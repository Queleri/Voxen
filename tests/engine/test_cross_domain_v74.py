"""Owned regression migrated from the private baseline; current engine only."""
from tests.engine import _production
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT=Path(__file__).resolve().parent/'app'
import core
import retrieval_local


class CrossDomainRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=core.Store(Path(self.tmp.name)/'profile.sqlite3')
        folder=self.store.active_folder_id()
        self.manager=self.store.save_doc('Технический банк','Manager Technical',
            'Вопрос: Что такое валидация требований?\nОтвет: Проверка требований.\n\n'
            'Вопрос: Что такое проект?\nОтвет: Временная деятельность с уникальным результатом.\n\n'
            'Вопрос: Что такое регистр накопления?\nОтвет: Общее упоминание в manager bank.',folder_id=folder)
        self.onec=self.store.save_doc('Технический банк','1C Technical',
            'Вопрос: Что такое Соответствие?\nОтвет: Коллекция пар ключ — значение во встроенном языке 1С.\n\n'
            'Вопрос: Что такое регистр накопления?\nОтвет: Объект для хранения показателей в разрезе измерений.',folder_id=folder)
        self.experience=self.store.save_doc('Опыт работы','Опыт кандидата',
            'На работе использовал регистр накопления для остатков товаров.',folder_id=folder)
        self.onec_profile=self.store.save_profile('1С','Разработчик',config={
            'primary_material_ids':[self.onec,self.experience],'shared_material_ids':[],
            'selected_material_ids':[self.onec,self.experience],
            'stt_terms':['Соответствие','регистр накопления'],'knowledge_sources':[folder],
            'answer_settings':{},'model_routing':{'mode':'local'}})
        self.manager_profile=self.store.save_profile('Менеджер','Менеджер по внедрению',config={
            'primary_material_ids':[self.manager,self.experience],'shared_material_ids':[self.onec],
            'selected_material_ids':[self.manager,self.experience],
            'stt_terms':[],'knowledge_sources':[folder],
            'answer_settings':{},'model_routing':{'mode':'local'}})
        self.store.activate_profile(self.manager_profile,apply_style=False)
        self._seed_index()

    def tearDown(self):self.tmp.cleanup()

    def _seed_index(self):
        chunks={
            self.manager:[
                'Вопрос: Что такое валидация требований?\nОтвет: Проверка требований.',
                'Вопрос: Что такое проект?\nОтвет: Временная деятельность с уникальным результатом.',
                'Вопрос: Что такое регистр накопления?\nОтвет: Общее упоминание в manager bank.'],
            self.onec:[
                'Вопрос: Что такое Соответствие?\nОтвет: Коллекция пар ключ — значение во встроенном языке 1С.',
                'Вопрос: Что такое регистр накопления?\nОтвет: Объект для хранения показателей в разрезе измерений.'],
            self.experience:['На работе использовал регистр накопления для остатков товаров.']}
        with retrieval_local._connect(self.store) as db:
            for doc_id,values in chunks.items():
                doc=next(row for row in self.store.all_docs() if row['id']==doc_id)
                for index,text in enumerate(values):
                    vector=np.asarray([1.0,0.0],dtype=np.float32)
                    meta={'source_type':doc['category'],'source_name':doc['title'],'file_id':doc_id,
                          'chunk_id':index,'folder_id':doc['folder_id']}
                    db.execute('INSERT OR REPLACE INTO chunks VALUES (?,?,?,?,?,?,?)',
                        (doc_id,index,retrieval_local.EMBED_MODEL,str(index),text,json.dumps(meta,ensure_ascii=False),vector.tobytes()))

    def retrieve(self,question,intent='THEORY'):
        with mock.patch.object(retrieval_local,'embedding_ready',return_value=True), \
             mock.patch.object(retrieval_local,'reranker_ready',return_value=False), \
             mock.patch.object(retrieval_local,'sync_index',return_value=0), \
             mock.patch.object(retrieval_local,'_query_vector',return_value=(np.asarray([1.0,0.0],dtype=np.float32),True)):
            return retrieval_local.retrieve(self.store,self.store.docs(),question,4000,intent,
                force_mode='embedding',shared_docs=self.store.shared_docs())

    def test_profile_stores_primary_and_shared_without_copy(self):
        config=self.store.profile_config(self.manager_profile)
        self.assertEqual(config['primary_material_ids'],[self.manager,self.experience])
        self.assertEqual(config['selected_material_ids'],config['primary_material_ids'])
        self.assertEqual(config['shared_material_ids'],[self.onec])
        self.assertEqual(len(self.store.all_docs()),3)
        self.assertEqual({row['id'] for row in self.store.retrieval_docs()},
                         {self.manager,self.onec,self.experience})

    def test_onec_correspondence_uses_shared_bank(self):
        context,sources,meta=self.retrieve('Что такое соответствие?')
        self.assertIn('ключ — значение',context)
        self.assertEqual(sources[0],'Технический банк / 1C Technical')
        self.assertTrue(meta['shared_fallback_used'])
        self.assertTrue(meta['shared_exact_override'])

    def test_manager_validation_stays_primary(self):
        context,sources,meta=self.retrieve('Что такое валидация требований?')
        self.assertIn('Проверка требований',context)
        self.assertEqual(sources[0],'Технический банк / Manager Technical')
        self.assertFalse(meta['shared_fallback_used'])

    def test_project_stays_primary(self):
        context,sources,meta=self.retrieve('Что такое проект?')
        self.assertIn('уникальным результатом',context)
        self.assertEqual(sources[0],'Технический банк / Manager Technical')
        self.assertFalse(meta['shared_fallback_used'])

    def test_accumulation_register_uses_shared_bank(self):
        context,sources,meta=self.retrieve('Что такое регистр накопления?')
        self.assertIn('показателей в разрезе измерений',context)
        self.assertEqual(sources[0],'Технический банк / 1C Technical')
        self.assertTrue(meta['shared_fallback_used'])

    def test_experience_never_uses_shared_bank_as_evidence(self):
        context,sources,meta=self.retrieve('Вы использовали регистр накопления на работе?','EXPERIENCE')
        self.assertIn('остатков товаров',context)
        self.assertNotIn('1C Technical',sources)
        self.assertFalse(meta['shared_fallback_used'])
        self.assertEqual(meta['shared_fallback_reason'],'experience_guard')

    def test_unrelated_manager_question_does_not_open_shared(self):
        context,sources,meta=self.retrieve('Как проверить требования перед согласованием?')
        self.assertFalse(meta['shared_fallback_used'])
        self.assertNotIn('1C Technical',sources)

    def test_lexical_fallback_is_also_controlled(self):
        theory=retrieval_local.lexical_fallback_docs(self.store,self.store.docs(),self.store.shared_docs(),
                                                     'Что такое соответствие?','THEORY')
        experience=retrieval_local.lexical_fallback_docs(self.store,self.store.docs(),self.store.shared_docs(),
                                                         'Вы использовали соответствие на работе?','EXPERIENCE')
        self.assertIn(self.onec,{row['id'] for row in theory})
        self.assertNotIn(self.onec,{row['id'] for row in experience})

    def test_numbered_question_bank_keeps_question_and_answer_together(self):
        doc={'category':'Технический банк','body':'1. Что такое проект?\nОтвет про проект.\n\n2. Что такое Соответствие?\nКлюч и значение.'}
        chunks=retrieval_local.document_chunks(doc)
        self.assertEqual(len(chunks),2)
        self.assertIn('Ответ про проект',chunks[0])
        self.assertIn('Ключ и значение',chunks[1])


if __name__=='__main__':unittest.main(verbosity=2)

