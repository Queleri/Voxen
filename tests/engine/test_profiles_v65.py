"""Owned regression migrated from the private baseline; current engine only."""
from tests.engine import _production
import json
import sys
import tempfile
import unittest
from pathlib import Path


import core
import cloud_groq
import audio_local


class ActiveProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=core.Store(Path(self.temp.name)/'profile.sqlite3')
        self.one_folder=self.store.active_folder_id()
        self.store.save_doc('Другие заметки','Только 1С','Факт профиля 1С')
        self.bank_one=self.store.save_doc('Вопросы и ответы','Банк 1С','Вопросы 1С')
        self.two_folder=self.store.save_folder('Python')
        self.store.set_active_folder(self.two_folder)
        self.store.save_doc('Другие заметки','Только Python','Факт профиля Python')
        self.bank_two=self.store.save_doc('Вопросы и ответы','Банк Python','Вопросы Python')

    def tearDown(self):
        self.temp.cleanup()

    def config(self,prompt,folder,bank,term,language='Русский',mode='local'):
        return {'system_prompt':prompt,'knowledge_sources':[folder],'question_bank_ids':[bank],
                'stt_terms':[term],
                'answer_settings':{'language':language,'points':'Без списка','template':core.GENERIC_ANSWER_TEMPLATE},
                'model_routing':{'mode':mode}}

    def test_switching_profile_changes_all_central_sources_and_restores_first(self):
        one=self.store.save_profile('Junior 1С','Junior 1С-разработчик',config=self.config(
            'Профильная роль 1С',self.one_folder,self.bank_one,'РегистрНакопления','Русский','accurate'))
        two=self.store.save_profile('Python Developer','Python Developer',config=self.config(
            'Профильная роль Python',self.two_folder,self.bank_two,'FastAPI','Английский','local'))

        first=self.store.activate_profile(one)
        self.assertEqual(first['knowledge_sources'],[self.one_folder])
        self.assertEqual({d['title'] for d in self.store.docs()},{'Только 1С','Банк 1С'})
        self.assertIn('Профильная роль 1С',core.messages(self.store,'Вопрос')[0][0]['content'])
        self.assertIn('РегистрНакопления',cloud_groq.transcription_prompt(self.store))

        second=self.store.activate_profile(two)
        self.assertEqual(second['model_routing']['mode'],'local')
        self.assertEqual(self.store.get('answer_language'),'Английский')
        self.assertEqual({d['title'] for d in self.store.docs()},{'Только Python','Банк Python'})
        system=core.messages(self.store,'Question')[0][0]['content']
        self.assertIn('Профильная роль Python',system)
        self.assertNotIn('Профильная роль 1С',system)
        stt=cloud_groq.transcription_prompt(self.store)
        self.assertIn('FastAPI',stt); self.assertNotIn('РегистрНакопления',stt)

        self.store.activate_profile(one)
        self.assertEqual({d['title'] for d in self.store.docs()},{'Только 1С','Банк 1С'})
        self.assertEqual(self.store.get('answer_language'),'Русский')

    def test_multiple_banks_can_be_connected_without_copying_files(self):
        profile=self.store.save_profile('Смешанный','Developer',config={
            **self.config('Универсальная роль',self.one_folder,self.bank_one,'API'),
            'question_bank_ids':[self.bank_one,self.bank_two]})
        self.store.activate_profile(profile)
        docs=self.store.docs()
        self.assertEqual({d['title'] for d in docs},{'Только 1С','Банк 1С','Банк Python'})
        self.assertEqual(len(self.store.all_docs()),4)

    def test_new_bank_is_attached_only_to_active_explicit_profile(self):
        one=self.store.save_profile('Один','Role 1',config=self.config('One',self.one_folder,self.bank_one,'One'))
        two=self.store.save_profile('Два','Role 2',config=self.config('Two',self.two_folder,self.bank_two,'Two'))
        self.store.activate_profile(one); self.store.set_active_folder(self.one_folder)
        new_bank=self.store.save_doc('Вопросы и ответы','Новый банк','Новые вопросы')
        self.store.attach_question_banks([new_bank])
        self.assertIn(new_bank,self.store.profile_config(one)['question_bank_ids'])
        self.assertNotIn(new_bank,self.store.profile_config(two)['question_bank_ids'])

    def test_session_history_does_not_modify_profile_config(self):
        profile=self.store.save_profile('Python','Python Developer',config=self.config(
            'Python role',self.two_folder,self.bank_two,'pytest'))
        self.store.activate_profile(profile)
        before=self.store.profile_config(profile)
        session=self.store.start_session('Устройство')
        self.store.add_transcript(session,'Текст конкретного интервью')
        answer=self.store.begin_answer('Вопрос',session)
        self.store.update_answer(answer,'Ответ','complete',[])
        self.assertEqual(self.store.profile_config(profile),before)

    def test_legacy_profile_settings_are_migrated_without_data_loss(self):
        profile=self.store.save_profile('Старый','Junior 1С-разработчик')
        with self.store.connect() as db:db.execute("UPDATE profiles SET config='' WHERE id=?",(profile,))
        self.store.set(f'profile_folder_{profile}',str(self.one_folder))
        self.store.set(f'profile_provider_{profile}','accurate')
        reopened=core.Store(self.store.path)
        config=reopened.profile_config(profile)
        self.assertEqual(config['knowledge_sources'],[self.one_folder])
        self.assertIsNone(config['question_bank_ids'])
        self.assertEqual(config['model_routing']['mode'],'accurate')
        self.assertIn('СКД',config['stt_terms'])
        self.assertIn('1С',config['system_prompt'])

    def test_legacy_openai_profile_and_settings_are_normalized_without_deleting_history(self):
        session=self.store.start_session('Старое устройство')
        answer=self.store.begin_answer('Старый вопрос',session); self.store.update_answer(answer,'Старый ответ','complete',[])
        profile=self.store.save_profile('Старый OpenAI профиль','Developer',config={
            **self.config('Role',self.one_folder,self.bank_one,'API'),'model_routing':{'mode':'openai'}})
        self.store.set('ai_provider','chatgpt'); self.store.set('openai_api_key','deprecated-value')
        reopened=core.Store(self.store.path)
        self.assertEqual(reopened.get('ai_provider'),'local')
        self.assertEqual(reopened.profile_config(profile)['model_routing']['mode'],'accurate')
        self.assertEqual(reopened.get('openai_api_key'),'deprecated-value')
        self.assertEqual(reopened.history(session_id=session)[0]['answer'],'Старый ответ')

    def test_style_screen_updates_only_active_profile_style(self):
        one=self.store.save_profile('Один','Role 1',config=self.config('One',self.one_folder,self.bank_one,'One'))
        two=self.store.save_profile('Два','Role 2',config=self.config('Two',self.two_folder,self.bank_two,'Two'))
        self.store.activate_profile(one)
        self.store.update_active_profile_style('Английский','До 3 пунктов','Custom')
        self.assertEqual(self.store.profile_config(one)['answer_settings']['template'],'Custom')
        self.assertNotEqual(self.store.profile_config(two)['answer_settings']['template'],'Custom')

    def test_active_profile_prompt_is_the_only_system_prompt_source(self):
        profile=self.store.save_profile('Python','Python Developer',config=self.config(
            'BASE PROFILE PROMPT',self.two_folder,self.bank_two,'FastAPI'))
        self.store.activate_profile(profile); self.store.set('prompt','USER STYLE PROMPT')
        system=core.messages(self.store,'А подробнее?',resolved_context='RESOLVED SESSION CONTEXT')[0][0]['content']
        self.assertIn('BASE PROFILE PROMPT',system)
        self.assertNotIn('USER STYLE PROMPT',system)
        self.assertLess(system.index('BASE PROFILE PROMPT'),system.index('RESOLVED SESSION CONTEXT'))

    def test_local_stt_receives_active_profile_dictionary(self):
        from tests.engine import model_fixture
        model_fixture(self)
        import numpy as np
        profile=self.store.save_profile('Python','Python Developer',config=self.config(
            'Python role',self.two_folder,self.bank_two,'Pydantic'))
        self.store.activate_profile(profile); captured={}
        class Model:
            def transcribe(self,audio,**kwargs):captured.update(kwargs); return [],None
        from unittest.mock import patch
        with patch.object(audio_local,'_model',Model()):
            self.assertEqual(audio_local.transcribe(np.ones(8000,dtype=np.float32)*.02,self.store),'')
        self.assertIn('Pydantic',captured['initial_prompt'])
        self.assertIn('Python Developer',captured['initial_prompt'])


if __name__=='__main__':unittest.main()
