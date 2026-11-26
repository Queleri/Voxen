"""Owned regression migrated from the private baseline; current engine only."""
from tests.engine import _production
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch


import core
import audio_local
import session_local
from session_local import (DialogMemory, Session, is_recent_duplicate,
                           apply_short_question_guard, short_question_kind,
                           parse_decision_json, rescue_classifier_failure)


def decision(relation, text, topic='', topic_ids=None, confidence='high', classification='RESPONSE_REQUIRED'):
    return {'classification': classification, 'relation': relation, 'topic_ids': topic_ids or [],
            'topic': topic, 'summary': topic or text, 'response_text': text, 'confidence': confidence}


class DialogMemoryTests(unittest.TestCase):
    def setUp(self):
        self.memory=DialogMemory(8)

    def add(self,topic,text=None):
        return self.memory.apply(decision('NEW_TOPIC',text or topic,topic),text or topic)

    def test_generic_followup_uses_latest_json_excel_topic(self):
        first=self.add('Структура и Соответствие в 1С')
        self.memory.attach_answer(first['topic_id'],'Структура подходит для известных полей.')
        second=self.add('Работа с JSON и Excel')
        turn=self.memory.apply(decision('FOLLOW_UP_CURRENT','Расскажите подробнее'), 'Расскажите подробнее')
        self.assertEqual(turn['topic_id'],second['topic_id'])
        self.assertIn('JSON и Excel',turn['resolved_context'])
        self.assertNotIn('Структура и Соответствие',turn['resolved_context'])

    def test_explicit_semantic_reference_restores_older_topic(self):
        first=self.add('Структура и Соответствие в 1С')
        self.add('Работа с JSON и Excel')
        turn=self.memory.apply(decision('FOLLOW_UP_TOPIC','Расскажите подробнее про соответствие',
                                        topic_ids=[first['topic_id']]),
                               'Вы до этого говорили про соответствие, расскажите подробнее')
        self.assertEqual(turn['topic_id'],first['topic_id'])
        self.assertIn('Структура и Соответствие',turn['resolved_context'])

    def test_generic_followup_after_three_topics_uses_topic_c(self):
        self.add('Тема A'); self.add('Тема B'); third=self.add('Тема C')
        turn=self.memory.apply(decision('FOLLOW_UP_CURRENT','Расскажите подробнее'),'Расскажите подробнее')
        self.assertEqual(turn['topic_id'],third['topic_id'])
        self.assertIn('Тема C',turn['resolved_context'])

    def test_reference_to_first_example_selects_topic_a(self):
        first=self.add('Тема A'); self.add('Тема B')
        turn=self.memory.apply(decision('FOLLOW_UP_TOPIC','Вернёмся к первому примеру',
                                        topic_ids=[first['topic_id']]),'Вернёмся к первому примеру')
        self.assertEqual(turn['topic_id'],first['topic_id'])

    def test_low_confidence_uses_current_and_at_most_one_relevant_old_topic(self):
        first=self.add('Тема A'); self.add('Тема B'); current=self.add('Тема C')
        turn=self.memory.apply(decision('FOLLOW_UP_TOPIC','Раскройте тот момент',
                                        topic_ids=[first['topic_id']],confidence='low'),
                               'Раскройте тот момент')
        self.assertEqual(turn['topic_id'],current['topic_id'])
        self.assertIn('Тема C',turn['resolved_context'])
        self.assertIn('Тема A',turn['resolved_context'])
        self.assertNotIn('Тема B',turn['resolved_context'])

    def test_memory_is_bounded_to_eight_compact_topics(self):
        for number in range(12):self.add(f'Тема {number}')
        topics=self.memory.snapshot()
        self.assertEqual(len(topics),8)
        self.assertEqual(topics[0]['topic'],'Тема 4')
        self.assertLess(len(str(topics)),10000)

    def test_followup_keeps_nearest_answer_subtopics(self):
        turn=self.add('Оптимизация отчёта')
        self.memory.attach_answer(turn['topic_id'],'Использовал временные таблицы. Изменил соединения и текст запроса.')
        follow=self.memory.apply(decision('FOLLOW_UP_CURRENT','А почему именно так?'),'А почему именно так?')
        self.assertIn('временные таблицы',follow['resolved_context'].lower())
        self.assertIn('соединения',follow['resolved_context'].lower())

    def test_two_and_three_semantic_request_parts_are_preserved(self):
        two=decision('NEW_TOPIC','JSON и Excel','Интеграции')
        two['request_parts']=['Рассказать про JSON','Объяснить загрузку Excel']
        result=self.memory.apply(two,two['response_text'])
        self.assertEqual(len(result['request_parts']),2)
        self.assertIn('Объяснить загрузку Excel',result['resolved_context'])
        three=decision('NEW_TOPIC','Три задания','Работа с данными')
        three['request_parts']=['Сравнить форматы','Привести пример','Объяснить проверку ошибок']
        result=self.memory.apply(three,three['response_text'])
        self.assertEqual(len(result['request_parts']),3)

    def test_correction_replaces_wrong_context(self):
        self.add('Регистр накопления')
        fix=decision('CORRECTION','Нет, речь о регистре сведений','Регистр сведений')
        result=self.memory.apply(fix,fix['response_text'])
        self.assertIn('Регистр сведений',result['resolved_context'])
        self.assertNotIn('Регистр накопления',result['resolved_context'])

    def test_new_semantic_entity_corrects_overbroad_followup_label(self):
        current=self.add('Регистр сведений')
        next_turn=decision('FOLLOW_UP_CURRENT','Приведите пример обработки проведения документа','Регистр сведений',
                           topic_ids=[current['topic_id']])
        next_turn['summary']='Обработка проведения документа'
        next_turn['recent_entities']=['обработка проведения документа']
        result=self.memory.apply(next_turn,next_turn['response_text'])
        self.assertNotEqual(result['topic_id'],current['topic_id'])
        self.assertIn('Обработка проведения документа',result['resolved_context'])

    def test_duplicate_transcription_is_suppressed_but_distinct_question_is_not(self):
        recent=[('Что такое регистр накопления?',100.0)]
        self.assertTrue(is_recent_duplicate('Что такое регистр накопления',recent,101.0))
        self.assertFalse(is_recent_duplicate('Какие виды регистра накопления существуют?',recent,101.0))

    def test_short_completed_questions_override_classifier_false_negative(self):
        questions=['Что такое структура?','Что такое массив?','Для чего нужны серии?',
                   'Почему?','Как именно?','А регистр?']
        for question in questions:
            with self.subTest(question=question):
                rejected=decision('NO_TOPIC_CHANGE',question,classification='NO_RESPONSE_REQUIRED')
                rejected.update(completeness='INCOMPLETE',speaker_role='INTERVIEWER',request_parts=[])
                fixed=apply_short_question_guard(question,rejected,has_context=True)
                self.assertEqual(fixed['classification'],'RESPONSE_REQUIRED')
                self.assertEqual(fixed['completeness'],'COMPLETE')
                self.assertEqual(fixed['request_parts'],[question])

    def test_short_questions_work_without_whisper_question_mark(self):
        for question in ['Что такое запрос','Для чего нужны серии','Зачем нужны роли','Чем отличаются']:
            with self.subTest(question=question):self.assertTrue(short_question_kind(question,True))

    def test_short_fillers_remain_rejected(self):
        for filler in ['ээ','эм','ну','ага']:
            with self.subTest(filler=filler):
                self.assertEqual(short_question_kind(filler,True),'')
                rejected=decision('NO_TOPIC_CHANGE',filler,classification='NO_RESPONSE_REQUIRED')
                rejected.update(completeness='COMPLETE',speaker_role='INTERVIEWER')
                self.assertEqual(apply_short_question_guard(filler,rejected,True)['classification'],
                                 'NO_RESPONSE_REQUIRED')

    def test_short_question_guard_never_promotes_candidate_speech(self):
        candidate=decision('NO_TOPIC_CHANGE','Почему?',classification='NO_RESPONSE_REQUIRED')
        candidate.update(completeness='COMPLETE',speaker_role='CANDIDATE')
        self.assertEqual(apply_short_question_guard('Почему?',candidate,True)['classification'],
                         'NO_RESPONSE_REQUIRED')

    def test_loopback_question_can_override_wrong_candidate_role(self):
        wrong=decision('FOLLOW_UP_CURRENT','А документ?',classification='NO_RESPONSE_REQUIRED')
        wrong.update(completeness='COMPLETE',speaker_role='CANDIDATE')
        fixed=apply_short_question_guard('А документ?',wrong,True,allow_candidate_override=True)
        self.assertEqual(fixed['speaker_role'],'INTERVIEWER')
        self.assertEqual(fixed['classification'],'RESPONSE_REQUIRED')
        self.assertTrue(fixed['followup_rescue'])

    def test_classifier_failure_rescue_is_conservative(self):
        rescued=rescue_classifier_failure('Что такое модуль формы?')
        self.assertEqual(rescued['classification'],'RESPONSE_REQUIRED')
        self.assertIsNone(rescue_classifier_failure('Я понял.'))
        self.assertIsNone(rescue_classifier_failure('ага'))

    def test_classifier_json_repairs_trailing_comma_only(self):
        value=parse_decision_json('```json\n{"classification":"RESPONSE_REQUIRED",}\n```')
        self.assertEqual(value['classification'],'RESPONSE_REQUIRED')

    def test_incomplete_turn_waits_and_combines_continuation(self):
        with tempfile.TemporaryDirectory() as folder:
            store=core.Store(Path(folder)/'test.db'); sid=store.start_session('test'); events=[]
            session=Session(0,sid,store,lambda kind,value:events.append((kind,value)),pause=.8)
            session.audio_queue.put((object(),True)); session.audio_queue.put((object(),True)); session.captured.set()
            incomplete=decision('NEW_TOPIC','Расскажите, как вы...','Опыт'); incomplete['completeness']='INCOMPLETE'
            complete=decision('NEW_TOPIC','Расскажите, как вы оптимизировали отчёт','Оптимизация отчёта')
            with patch('audio_local.transcribe',side_effect=['Расскажите, как вы...','оптимизировали отчёт']), \
                 patch('session_local.detect_response_required',side_effect=[incomplete,complete]) as detect:
                session.consume()
            self.assertEqual(sum(kind=='session_question' for kind,_ in events),1)
            self.assertIn('Расскажите, как вы... оптимизировали отчёт',detect.call_args_list[1].args[0])

    def test_speech_start_holds_incomplete_until_neighbor_segment_finishes(self):
        with tempfile.TemporaryDirectory() as folder:
            store=core.Store(Path(folder)/'test.db'); sid=store.start_session('test'); events=[]
            session=Session(0,sid,store,lambda kind,value:events.append((kind,value)),pause=.8)
            incomplete=decision('NEW_TOPIC','Чем отличается','Сравнение'); incomplete['completeness']='INCOMPLETE'
            complete=decision('NEW_TOPIC','Чем отличается справочник от документа','Справочник и документ')
            with patch('audio_local.transcribe',side_effect=['Чем отличается','справочник от документа']), \
                 patch('session_local.detect_response_required',side_effect=[incomplete,complete]) as detect:
                worker=threading.Thread(target=session.consume); worker.start()
                session.audio_queue.put((object(),True,{'segment_id':1,'vad_start':time.monotonic()-1,'vad_end':time.monotonic()}))
                deadline=time.monotonic()+1
                while detect.call_count<1 and time.monotonic()<deadline:time.sleep(.01)
                session.audio_queue.put({'event':'speech_start','segment_id':2,'vad_start':time.monotonic()})
                time.sleep(.85)
                self.assertEqual(sum(kind=='session_question' for kind,_ in events),0)
                session.audio_queue.put((object(),True,{'segment_id':2,'vad_start':time.monotonic()-.8,'vad_end':time.monotonic()}))
                session.captured.set(); worker.join(3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(sum(kind=='session_question' for kind,_ in events),1)
            self.assertEqual(detect.call_count,2)
            self.assertIn('Чем отличается справочник от документа',detect.call_args_list[1].args[0])

    def test_low_confidence_noise_from_whisper_is_dropped(self):
        from tests.engine import model_fixture
        model_fixture(self)
        class Segment:
            text='случайный шум'; no_speech_prob=.93; avg_logprob=-2.1
        class Model:
            def transcribe(self,*args,**kwargs):return iter([Segment()]),object()
        import numpy as np
        with patch.object(audio_local,'_model',Model()):
            self.assertEqual(audio_local.transcribe(np.ones(8000,dtype=np.float32)*.02),'')

    def test_standalone_speech_fillers_are_removed_after_stt(self):
        examples={
            'Что может быть эээээ ключом в структуре?':'Что может быть ключом в структуре?',
            'Что эээ такое структура?':'Что такое структура?',
            'Для чего эммммм нужны серии?':'Для чего нужны серии?',
            'А чем эээээээ структура отличается от соответствия?':'А чем структура отличается от соответствия?',
            'Эээ расскажите про регистры накопления':'Расскажите про регистры накопления',
            'Расскажите мммм про запросы':'Расскажите про запросы'}
        for raw,expected in examples.items():
            with self.subTest(raw=raw):self.assertEqual(audio_local.normalize_speech_fillers(raw)[0],expected)

    def test_all_supported_filler_lengths_and_punctuation(self):
        for filler in ['э','ээ','эээ','ээээээээээ','эм','эмммммм','мм','мммммм','м-м','эээ,','эм...','мм,']:
            with self.subTest(filler=filler):
                normalized,removed=audio_local.normalize_speech_fillers(f'Что {filler} такое запрос?')
                self.assertEqual(normalized,'Что такое запрос?'); self.assertTrue(removed)

    def test_filler_cleanup_does_not_change_normal_words(self):
        values=['Элемент массива хранит значение.','Эмаль и металл — обычные слова.','СКД и БСП использовались в проекте.']
        for value in values:
            with self.subTest(value=value):self.assertEqual(audio_local.normalize_speech_fillers(value),(value,[]))

    def test_stt_diagnostic_keeps_raw_and_normalized_transcript(self):
        from tests.engine import model_fixture
        model_fixture(self)
        class Segment:
            text=' что может быть эээээ ключом в структуре '; no_speech_prob=.05; avg_logprob=-.1
        class Model:
            def transcribe(self,*args,**kwargs):return iter([Segment()]),object()
        import numpy as np
        events=[]
        with patch.object(audio_local,'_model',Model()):
            value=audio_local.transcribe(np.ones(8000,dtype=np.float32)*.02,
                                         diagnostics=lambda reason,duration,extra=None:events.append((reason,extra)))
        self.assertEqual(value,'что может быть ключом в структуре')
        cleanup=[extra for reason,extra in events if reason=='filler_cleanup'][0]
        self.assertEqual(cleanup['raw_transcript'],'что может быть эээээ ключом в структуре')
        self.assertEqual(cleanup['normalized_transcript'],value)
        self.assertEqual(cleanup['fillers_removed'],['эээээ'])

    def test_selective_stt_retry_recovers_suspicious_long_fragment(self):
        from tests.engine import model_fixture
        model_fixture(self)
        class Segment:
            no_speech_prob=.5; avg_logprob=-.9
            def __init__(self,text):self.text=text
        class BetterSegment(Segment):
            no_speech_prob=.05; avg_logprob=-.2
        class Model:
            def __init__(self):self.calls=0
            def transcribe(self,*args,**kwargs):
                self.calls+=1
                return (iter([Segment(' лучше ')]) if self.calls==1 else
                        iter([BetterSegment(' что может быть ключом в структуре ')])),object()
        import numpy as np
        model=Model(); events=[]
        with patch.object(audio_local,'_model',model):
            value=audio_local.transcribe(np.ones(52000,dtype=np.float32)*.02,
                                         diagnostics=lambda reason,duration,extra=None:events.append((reason,extra)))
        self.assertEqual(value,'что может быть ключом в структуре')
        self.assertEqual(model.calls,2)
        result=[extra for reason,extra in events if reason=='stt_result'][0]
        self.assertTrue(result['stt_retry_used']); self.assertEqual(result['stt_retry_reason'],'short_transcript_for_audio')

    def test_normal_stt_path_does_not_retry(self):
        from tests.engine import model_fixture
        model_fixture(self)
        class Segment:
            text=' Что такое модуль формы? '; no_speech_prob=.02; avg_logprob=-.1
        class Model:
            def __init__(self):self.calls=0
            def transcribe(self,*args,**kwargs):self.calls+=1; return iter([Segment()]),object()
        import numpy as np
        model=Model()
        with patch.object(audio_local,'_model',model):
            self.assertEqual(audio_local.transcribe(np.ones(32000,dtype=np.float32)*.02),'Что такое модуль формы?')
        self.assertEqual(model.calls,1)

    def test_recent_generated_answer_is_recognized_as_echo(self):
        turn=self.add('Регистр сведений')
        answer='Регистр сведений хранит данные, которые не обязательно связаны с документами и движениями.'
        self.memory.attach_answer(turn['topic_id'],answer)
        self.assertTrue(self.memory.is_recent_answer_echo(answer))
        self.assertFalse(self.memory.is_recent_answer_echo('А почему именно так?'))

    def test_candidate_speech_does_not_request_answer_and_updates_current_context(self):
        topic=self.add('Оптимизация отчёта')
        candidate=decision('NO_TOPIC_CHANGE','Я уточню: это было на стажировке',classification='NO_RESPONSE_REQUIRED')
        candidate['speaker_role']='CANDIDATE'; candidate['candidate_context']='Работа выполнялась на стажировке'
        result=self.memory.apply(candidate,candidate['response_text'])
        self.assertEqual(result['classification'],'NO_RESPONSE_REQUIRED')
        follow=self.memory.apply(decision('FOLLOW_UP_CURRENT','А подробнее?'),'А подробнее?')
        self.assertEqual(follow['topic_id'],topic['topic_id'])
        self.assertIn('Работа выполнялась на стажировке',follow['resolved_context'])

    def test_candidate_speech_is_hidden_from_main_transcript_events(self):
        with tempfile.TemporaryDirectory() as folder:
            store=core.Store(Path(folder)/'test.db'); sid=store.start_session('test'); events=[]
            session=Session(0,sid,store,lambda kind,value:events.append((kind,value)))
            session.audio_queue.put((object(),True)); session.captured.set()
            candidate=decision('NO_TOPIC_CHANGE','Я делал это на стажировке',classification='NO_RESPONSE_REQUIRED')
            candidate['speaker_role']='CANDIDATE'; candidate['candidate_context']='Делал это на стажировке'
            with patch('audio_local.transcribe',return_value='Я делал это на стажировке'), \
                 patch('session_local.detect_response_required',return_value=candidate):session.consume()
            kinds=[kind for kind,_ in events]
            self.assertNotIn('session_question',kinds)
            self.assertNotIn('session_transcript',kinds)
            self.assertEqual(store.transcripts(sid)[0]['body'],'Я делал это на стажировке')

    def test_local_failure_sends_compact_partial_knowledge_to_groq(self):
        with tempfile.TemporaryDirectory() as folder:
            store=core.Store(Path(folder)/'test.db')
            store.save_doc('Опыт работы','Импорт Excel','Загружал строки Excel и проверял обязательные поля.')
            msgs,_=core.messages(store,'Как загружали Excel?',resolved_context='ТЕМА #1: Импорт Excel')
            captured=[]
            def cloud(store,messages,cancel,on_token,length):
                captured.extend(messages); on_token('Ответ'); return 'Ответ',.1,.2
            visible=[]
            with patch('core.request',side_effect=RuntimeError('local unavailable')), \
                 patch('cloud_groq.api_key',return_value='gsk_test'),patch('cloud_groq.generate',side_effect=cloud):
                answer,_,_=core.generate(msgs,threading.Event(),visible.append,160,store,'local')
            self.assertEqual(answer,'Ответ')
            self.assertEqual(visible,['Ответ'])
            payload='\n'.join(message['content'] for message in captured)
            self.assertIn('FALLBACK_CONTEXT',payload)
            self.assertIn('Загружал строки Excel',payload)
            self.assertIn('ТЕМА #1: Импорт Excel',payload)

    def test_resolved_context_prevents_unfiltered_history_from_being_added(self):
        with tempfile.TemporaryDirectory() as folder:
            store=core.Store(Path(folder)/'test.db')
            sid=store.start_session('test')
            old=store.begin_answer('Старая тема A',sid)
            store.update_answer(old,'Старый подробный ответ A','complete')
            messages,_=core.messages(store,'Расскажите подробнее',True,sid,
                                     resolved_context='ТЕМА #2: Новая тема B\nКраткий контекст: JSON и Excel')
            joined='\n'.join(message['content'] for message in messages)
            self.assertIn('Новая тема B',joined)
            self.assertNotIn('Старый подробный ответ A',joined)


if __name__=='__main__':unittest.main()
