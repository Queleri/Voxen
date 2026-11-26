"""Owned regression migrated from the private baseline; current engine only."""
from tests.engine import _production
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

APP = Path(__file__).resolve().parents[1] / 'outputs' / 'Voxen'

import audio_local
import core
import session_local


class BalancedRecognitionAndProfilesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = core.Store(Path(self.temp.name) / 'profile.sqlite3')

    def test_profile_vocabulary_uses_only_linked_documents(self):
        with patch('retrieval_local.schedule_sync'):
            first = self.store.save_doc('Резюме', 'Резюме Python',
                                        'Мария Петрова работала с Kubernetes и Pandas.')
            second = self.store.save_doc('Резюме', 'Резюме 1С',
                                         'Иван Ушаков работал с СКД и БСП.')
        python_id = self.store.save_profile('Python', 'Python Developer', config={
            'primary_material_ids': [first], 'stt_terms': ['FastAPI'],
            'model_routing': {'mode': 'local'}})
        one_c_id = self.store.save_profile('1С', '1С-разработчик', config={
            'primary_material_ids': [second], 'stt_terms': ['РегистрНакопления'],
            'model_routing': {'mode': 'local'}})
        self.store.activate_profile(python_id)
        prompt = core.transcription_prompt(self.store)
        self.assertIn('FastAPI', prompt)
        self.assertIn('Мария Петрова', prompt)
        self.assertNotIn('СКД', prompt)
        self.store.activate_profile(one_c_id)
        prompt = core.transcription_prompt(self.store)
        self.assertIn('РегистрНакопления', prompt)
        self.assertNotIn('FastAPI', prompt)

    def test_oversized_term_does_not_hide_later_vocabulary(self):
        profile = self.store.save_profile('P', 'Developer', config={
            'primary_material_ids': [], 'stt_terms': ['X' * 1000, 'Kubernetes']})
        self.store.activate_profile(profile)
        self.assertIn('Kubernetes', core.transcription_prompt(self.store))

    def test_attached_resume_stays_with_one_profile(self):
        with patch('retrieval_local.schedule_sync'):
            resume = self.store.save_doc('Резюме', 'Python', 'Работал с Python.')
        a = self.store.save_profile('Python', 'Python Developer')
        b = self.store.save_profile('1С', '1С-разработчик')
        self.store.attach_materials_to_profile(a, [resume])
        self.store.activate_profile(a)
        self.assertEqual([row['id'] for row in self.store.docs()], [resume])
        self.store.activate_profile(b)
        self.assertEqual(self.store.docs(), [])
        self.assertEqual(core.Store(self.store.path).profile_config(a)['primary_material_ids'], [resume])

    def test_legacy_profile_prompt_follows_role(self):
        generic = self.store.save_profile('Old Python', 'Python Developer')
        one_c = self.store.save_profile('Old 1С', 'Junior 1С-разработчик')
        with self.store.connect() as db:
            db.execute("UPDATE profiles SET config='' WHERE id IN (?, ?)", (generic, one_c))
        reopened = core.Store(self.store.path)
        self.assertEqual(reopened.profile_config(generic)['system_prompt'], core.DEFAULT_PROFILE_PROMPT)
        self.assertEqual(reopened.profile_config(one_c)['system_prompt'], core.DEFAULT_1C_PROFILE_PROMPT)

    def test_adaptive_vad_rescues_borderline_speech_but_not_noise(self):
        gate = session_local.Segmenter(pause=.16)
        speech = np.full(512, .03, dtype=np.float32)
        quiet = np.full(512, .001, dtype=np.float32)
        results = [gate.feed(speech, .45) for _ in range(8)]
        results.extend(gate.feed(quiet, .05) for _ in range(6))
        segments = [item for item in results if item is not None]
        self.assertEqual(len(segments), 1)
        self.assertGreater(segments[0][2]['adaptive_vad_rescues'], 0)
        noise_gate = session_local.Segmenter(pause=.16)
        self.assertTrue(all(noise_gate.feed(speech, .10) is None for _ in range(20)))

    def test_cloud_second_opinion_runs_only_for_suspicious_text(self):
        from tests.engine import model_fixture
        model_fixture(self)
        class FakeWhisper:
            def __init__(self): self.calls = []
            def transcribe(self, audio, **kwargs):
                self.calls.append(kwargs['beam_size'])
                return iter([SimpleNamespace(text='Что такое структура?', avg_logprob=-.2,
                                             no_speech_prob=.05)]), None

        self.store.save_profile('P', 'Developer', config={'stt_terms': ['структура']})
        self.store.activate_profile(self.store.profiles()[0]['id'])
        self.store.apply_model_mode('accurate')
        model = FakeWhisper()
        diagnostics = []
        with patch.object(audio_local, '_model', model), \
             patch('cloud_groq.api_key', return_value='test'), \
             patch('cloud_groq.transcribe', return_value='Структура'):
            result = audio_local.transcribe(np.full(56000, .03, dtype=np.float32), self.store,
                                            lambda reason, duration, extra=None: diagnostics.append((reason, extra)))
        self.assertEqual(result, 'Что такое структура?')
        self.assertEqual(model.calls, [2])
        self.assertEqual(diagnostics[-1][1]['stt_source'], 'local_second_opinion')
        self.assertFalse(audio_local._cloud_retry_reason('Что такое структура?', 2.0))


if __name__ == '__main__':
    unittest.main()
