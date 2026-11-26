"""Owned regression migrated from the private baseline; current engine only."""
from tests.engine import _production
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import core
import retrieval_local


def vector_for(text):
    text=text.lower(); values=np.zeros(12,dtype=np.float32)
    groups=(('структур','соответств'),('json','excel','загруз'),('регистр','остат','оборот'),
            ('опыт','работал','провер'),('вакан','требован'),('временн','таблиц','отч'))
    for index,words in enumerate(groups):
        values[index]=sum(word in text for word in words)
    if not values.any():values[10]=1
    values[11]=.05
    return values/np.linalg.norm(values)


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.store=core.Store(Path(self.temp.name)/'profile.db')
        self.embed=patch('retrieval_local._embed',side_effect=lambda texts,query=False:[vector_for(text) for text in texts])
        self.ready=patch('retrieval_local.embedding_ready',return_value=True)
        self.embed.start(); self.ready.start()

    def tearDown(self):
        self.embed.stop(); self.ready.stop(); self.temp.cleanup()

    def test_question_answer_pair_is_one_semantic_unit(self):
        doc={'category':'Вопросы и ответы','body':'Вопрос: Что такое Структура?\nОтвет: Коллекция ключей.\n\nВопрос: Что такое регистр?\nОтвет: Объект учёта.'}
        chunks=retrieval_local.document_chunks(doc)
        self.assertEqual(len(chunks),2); self.assertIn('Ответ: Коллекция',chunks[0])

    def test_incremental_index_updates_only_changed_document_and_deletes_removed(self):
        first=self.store.save_doc('Другие заметки','A','JSON и Excel')
        second=self.store.save_doc('Другие заметки','B','Регистры накопления')
        self.assertEqual(retrieval_local.sync_index(self.store),2)
        self.assertEqual(retrieval_local.sync_index(self.store),0)
        self.store.save_doc('Другие заметки','A','JSON и Excel с проверкой дублей',first)
        self.assertEqual(retrieval_local.sync_index(self.store),1)
        self.store.delete(second)
        with retrieval_local._connect(self.store) as db:
            ids={row[0] for row in db.execute('SELECT DISTINCT document_id FROM chunks')}
        self.assertEqual(ids,{first})

    def test_experience_priority_beats_general_theory(self):
        self.store.save_doc('Вопросы и ответы','Теория Excel','Вопрос: Как загружать Excel?\nОтвет: Использовать табличный документ.')
        self.store.save_doc('Опыт работы','Мой опыт','Я загружал Excel, проверял обязательные поля и дубли.')
        with patch('retrieval_local.reranker_ready',return_value=False):
            context,sources,meta=retrieval_local.retrieve(self.store,self.store.docs(),'Как вы проверяли данные Excel?',intent='EXPERIENCE')
        self.assertEqual(sources[0],'Опыт работы / Мой опыт'); self.assertIn('проверял обязательные поля',context)

    def test_fast_path_skips_reranker(self):
        self.store.set('retrieval_fast_min','0.4'); self.store.set('retrieval_fast_margin','0.05')
        self.store.save_doc('Вопросы и ответы','Структура','Вопрос: Структура и Соответствие?\nОтвет: Разные коллекции.')
        self.store.save_doc('Другие заметки','Вакансия','Требования вакансии Python.')
        with patch('retrieval_local.reranker_ready',return_value=True), patch('retrieval_local._reranker_scores') as rerank:
            _,_,meta=retrieval_local.retrieve(self.store,self.store.docs(),'Чем Структура отличается от Соответствия?',intent='THEORY')
        rerank.assert_not_called(); self.assertEqual(meta['retrieval_mode'],'FAST_PATH')

    def test_ambiguous_path_reranks_only_candidates(self):
        self.store.set('retrieval_fast_min','2')
        for index,text in enumerate(('JSON и Excel','JSON загрузка','Excel импорт','Регистры','Вакансия','Опыт')):
            self.store.save_doc('Другие заметки',str(index),text)
        with patch('retrieval_local.reranker_ready',return_value=True), patch(
                'retrieval_local._reranker_scores',side_effect=lambda query,texts:[1 if text=='Excel импорт' else .1 for text in texts]) as rerank:
            context,_,meta=retrieval_local.retrieve(self.store,self.store.docs(),'Как импортировали Excel?',force_mode='reranked')
        rerank.assert_called_once(); self.assertLessEqual(len(rerank.call_args.args[1]),8)
        self.assertIn('Excel импорт',context); self.assertEqual(meta['retrieval_mode'],'RERANKED')

    def test_reranker_failure_keeps_embedding_results(self):
        self.store.save_doc('Другие заметки','JSON','JSON и Excel')
        with patch('retrieval_local.reranker_ready',return_value=True), patch('retrieval_local._reranker_scores',side_effect=MemoryError('oom')):
            context,_,meta=retrieval_local.retrieve(self.store,self.store.docs(),'JSON',force_mode='reranked')
        self.assertIn('JSON',context); self.assertEqual(meta['retrieval_mode'],'EMBEDDING_FALLBACK')

    def test_embedding_failure_uses_existing_lexical_retrieval(self):
        self.store.save_doc('Другие заметки','JSON','Работа с JSON и Excel')
        self.store.set('enhanced_retrieval','1')
        with patch('retrieval_local.embedding_ready',return_value=False):
            messages,sources=core.messages(self.store,'Расскажите про JSON')
        self.assertIn('Другие заметки / JSON',sources); self.assertEqual(self.store.get('retrieval_mode'),'LEXICAL_FALLBACK')

    def test_profile_switch_does_not_mix_documents(self):
        folder_a=self.store.save_folder('A'); folder_b=self.store.save_folder('B')
        self.store.set_active_folder(folder_a); doc_a=self.store.save_doc('Другие заметки','A','JSON опыт профиля A')
        self.store.set_active_folder(folder_b); doc_b=self.store.save_doc('Другие заметки','B','Excel опыт профиля B')
        p1=self.store.save_profile('Профиль A','','','',config={'knowledge_sources':[folder_a],'question_bank_ids':[]})
        p2=self.store.save_profile('Профиль B','','','',config={'knowledge_sources':[folder_b],'question_bank_ids':[]})
        self.store.activate_profile(p1); self.assertEqual({d['id'] for d in self.store.docs()},{doc_a})
        self.store.activate_profile(p2); self.assertEqual({d['id'] for d in self.store.docs()},{doc_b})

    def test_new_empty_profile_excludes_indexed_library_documents(self):
        secret=self.store.save_doc('Резюме','Private resume','PRIVATE_PROFILE_ONLY')
        selected=self.store.save_doc('Технический банк','Selected bank','SELECTED_PROFILE_ONLY')
        self.assertEqual(retrieval_local.sync_index(self.store),2)
        empty=self.store.save_profile('Empty','Other role',config={
            'knowledge_sources':[self.store.active_folder_id()],
            'selected_material_ids':[],'primary_material_ids':[],'shared_material_ids':[]})
        self.store.activate_profile(empty)
        self.assertEqual(self.store.docs(),[])
        self.assertEqual(self.store.shared_docs(),[])
        self.store.set('enhanced_retrieval','1')
        messages,sources=core.messages(self.store,'PRIVATE_PROFILE_ONLY')
        self.assertEqual(sources,[])
        self.assertNotIn('PRIVATE_PROFILE_ONLY',messages[0]['content'])
        self.assertEqual(self.store.get('retrieval_mode'),'NO_MATERIALS')
        self.assertNotIn('Private resume',core.transcription_prompt(self.store))

        self.store.set_profile_materials(empty,[selected])
        with patch('retrieval_local.reranker_ready',return_value=False):
            messages,sources=core.messages(self.store,'What is in the selected bank?')
        system=messages[0]['content']
        self.assertIn('SELECTED_PROFILE_ONLY',system)
        self.assertNotIn('PRIVATE_PROFILE_ONLY',system)
        self.assertEqual(sources,['Технический банк / Selected bank'])


if __name__=='__main__':unittest.main()
