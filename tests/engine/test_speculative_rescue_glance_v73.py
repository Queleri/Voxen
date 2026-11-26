"""Owned regression migrated from the private baseline; current engine only."""
from tests.engine import _production
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
ROOT=Path(__file__).resolve().parents[1]
import core
import retrieval_local
import session_local
from global_hotkey import MOD_CONTROL,MOD_SHIFT,VK_R,VK_RETURN


class SpeculativeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store=core.Store(Path(self.temp.name)/'profile.sqlite3')
        profile=self.store.save_profile('P','Role'); self.store.activate_profile(profile)
        self.store.set('enhanced_retrieval','1')
        retrieval_local._speculative.clear(); retrieval_local._last_results.clear()

    def last_diagnostic(self):
        path=self.store.path.parent/'speculative-retrieval.log'
        return json.loads(path.read_text(encoding='utf-8').splitlines()[-1])

    @staticmethod
    def fake_result(query):
        return ('CTX:'+query,['Source'],{'retrieval_total_ms':80.0,'retrieval_mode':'FAST_PATH',
            'embedding_confident':True,'selected_chunk_ids':['1:0'],'selected_scores':[.8]})

    def test_close_partial_and_final_reuse(self):
        with patch('retrieval_local.retrieve',side_effect=lambda store,docs,query,*a,**k:self.fake_result(query)):
            self.assertTrue(retrieval_local.start_speculative(self.store,[],'чем проект отличается','u1',asynchronous=False))
            result=retrieval_local.consume_speculative(self.store,'чем проект отличается от процесса','u1')
        self.assertIsNotNone(result); self.assertEqual(result[2]['speculative_reused'],True)
        row=self.last_diagnostic()
        self.assertTrue(row['speculative_reused']); self.assertFalse(row['normal_retrieval_used'])

    def test_refined_final_discards_partial(self):
        with patch('retrieval_local.retrieve',side_effect=lambda store,docs,query,*a,**k:self.fake_result(query)):
            retrieval_local.start_speculative(self.store,[],'расскажите про требования','u2',asynchronous=False)
            result=retrieval_local.consume_speculative(self.store,'расскажите про техники сбора требований','u2')
        self.assertIsNone(result)
        row=self.last_diagnostic()
        self.assertEqual(row['discard_reason'],'final_query_changed'); self.assertTrue(row['normal_retrieval_used'])

    def test_speculation_never_calls_generation(self):
        with patch('retrieval_local.retrieve',side_effect=lambda store,docs,query,*a,**k:self.fake_result(query)), \
             patch('core.generate') as generate:
            retrieval_local.start_speculative(self.store,[],'что такое функциональные требования','u3',asynchronous=False)
        generate.assert_not_called()

    def test_short_followup_reuses_previous_evidence(self):
        key=retrieval_local._profile_key(self.store)
        retrieval_local._last_results[key]={'query':'треугольник ограничений сроки бюджет качество',
            'context':'QUALITY CONTEXT','sources':['Bank'],'meta':{'retrieval_mode':'FAST_PATH'},
            'time':__import__('time').monotonic()}
        result=retrieval_local.previous_followup_result(self.store,'А где здесь качество?',
            'Текущая тема: треугольник ограничений, сроки, бюджет и качество')
        self.assertIsNotNone(result); self.assertEqual(result[0],'QUALITY CONTEXT')
        self.assertEqual(result[2]['retrieval_mode'],'FOLLOWUP_CACHE')


class RescueTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store=core.Store(Path(self.temp.name)/'profile.sqlite3')
        profile=self.store.save_profile('P','Role'); self.store.activate_profile(profile)
        self.session_id=self.store.start_session('test')
        self.events=[]
        self.session=session_local.Session(0,self.session_id,self.store,
            lambda kind,value:self.events.append((kind,value)),.8)
        for _ in range(320):self.session.rolling_audio.append(np.ones(512,dtype=np.float32)*.02)

    @staticmethod
    def decision(text):
        return {'classification':'NO_RESPONSE_REQUIRED','relation':'NEW_TOPIC','topic_ids':[],
            'topic':text,'summary':text,'response_text':'','confidence':'medium','speaker_role':'INTERVIEWER',
            'completeness':'COMPLETE','request_parts':[],'recent_entities':[],'recent_subtopics':[]}

    def questions(self):return [event for event in self.events if event[0]=='session_question']

    def test_rescue_audio_uses_accurate_stt_and_enqueues_once(self):
        with patch('session_local.audio_local.transcribe',return_value='Что такое проект?'), \
             patch('session_local.detect_response_required',side_effect=lambda text,*a,**k:self.decision(text)):
            self.assertTrue(self.session._rescue_audio_worker())
        self.assertEqual(len(self.questions()),1)
        self.assertEqual(self.questions()[0][1][1]['text'],'Что такое проект?')

    def test_rescue_duplicate_does_not_generate_second_answer(self):
        with patch('session_local.audio_local.transcribe',return_value='Что такое проект?'), \
             patch('session_local.detect_response_required',side_effect=lambda text,*a,**k:self.decision(text)):
            self.session._rescue_audio_worker(); self.assertFalse(self.session._rescue_audio_worker())
        self.assertEqual(len(self.questions()),1)
        self.assertTrue(any('уже обработан' in value[1] for kind,value in self.events if kind=='session_status'))

    def test_force_last_transcript_bypasses_false_classifier(self):
        self.session.last_normalized_transcript='Расскажите про риски проекта'
        with patch('session_local.detect_response_required',side_effect=lambda text,*a,**k:self.decision(text)):
            self.assertTrue(self.session._force_resolved_turn(self.session.last_normalized_transcript,'last_transcript'))
        self.assertEqual(len(self.questions()),1)
        self.assertEqual(self.questions()[0][1][1]['classification'],'RESPONSE_REQUIRED')

    def test_hotkey_constants_are_distinct(self):
        self.assertEqual(VK_R,0x52); self.assertEqual(VK_RETURN,0x0D)
        self.assertEqual(MOD_CONTROL|MOD_SHIFT,0x0006)


class GlanceContractTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.store=core.Store(Path(self.temp.name)/'profile.sqlite3')
        p=self.store.save_profile('P','Role');self.store.activate_profile(p)

    def system(self,question='Что такое требование?',resolved=''):
        return core.messages(self.store,question,resolved_context=resolved)[0][0]['content']

    def test_definition_starts_with_direct_answer_rule(self):
        value=self.system()
        self.assertIn('первая смысловая строка всегда сразу даёт прямой ответ',value)
        self.assertIn('не превращай обычное определение в список',value)

    def test_comparison_and_situation_have_glance_rules(self):
        value=self.system('Чем проект отличается от процесса?')
        self.assertIn('Сравниваемые объекты выноси в отдельные строки',value)
        self.assertIn('нумерованные шаги',value)

    def test_followup_does_not_repeat_previous_answer(self):
        value=self.system('А подробнее?','Текущая тема: требования')
        self.assertIn('пиши только новую часть',value)

    def test_markdown_is_bounded(self):
        value=self.system()
        self.assertIn('не более 1–3 ключевых фрагментов',value)
        self.assertIn('Не используй Markdown-заголовки, таблицы и блоки кода',value)


if __name__=='__main__':unittest.main(verbosity=2)

