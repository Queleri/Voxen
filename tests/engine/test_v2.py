"""Owned regression migrated from the private baseline; current engine only."""
from tests.engine import _production
import sys
import time
import tempfile
import unittest
import threading
from pathlib import Path
from unittest.mock import patch
import numpy as np
import core
from session_local import Segmenter, Session


class V2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp.cleanup)
        self.store = core.Store(Path(self.temp.name) / 'profile.db')





    def test_session_transcript_consumer_detects_without_ui(self):
        sid = self.store.start_session('Test')
        out = []
        sess = Session(0, sid, self.store, lambda k, v: out.append((k, v)))
        sess.audio_queue.put((np.ones(16000, dtype=np.float32), True)); sess.captured.set()
        with patch('audio_local.transcribe', return_value='Расскажите об опыте.'), patch('session_local.detect_response_required', return_value='Расскажите об опыте.'):
            sess.consume()
        self.assertEqual(self.store.transcripts(sid)[0]['body'], 'Расскажите об опыте.')
        self.assertIn('session_question', [x[0] for x in out])
        self.assertIsNotNone(self.store.sessions()[0]['ended'])

    def test_segmenter_silence_boundaries_and_long_turn(self):
        frame = np.zeros(512, dtype=np.float32)
        s = Segmenter(pause=.3, max_seconds=.6)
        self.assertTrue(all(s.feed(frame, 0) is None for _ in range(50)))
        emitted = [s.feed(frame, .9) for _ in range(25)]
        emitted += [s.feed(frame, 0) for _ in range(20)]
        emitted = [x for x in emitted if x is not None]
        self.assertGreaterEqual(len(emitted), 2)
        self.assertTrue(emitted[-1][1])
        self.assertTrue(all(not x[1] for x in emitted[:-1]))

    def test_segmenter_keeps_preroll_postroll_and_reports_boundaries(self):
        frame=np.zeros(512,dtype=np.float32); starts=[]
        s=Segmenter(pause=.3,max_seconds=5,on_speech_start=lambda segment_id,at:starts.append((segment_id,at)))
        for _ in range(8):self.assertIsNone(s.feed(frame,0))
        result=None
        for _ in range(7):result=s.feed(frame,.9) or result
        for _ in range(10):result=s.feed(frame,0) or result
        self.assertIsNotNone(result); audio,final,meta=result
        self.assertTrue(final); self.assertEqual(len(starts),1)
        self.assertGreaterEqual(len(audio)/16000,.3+.2)
        self.assertGreaterEqual(meta['voiced_duration'],.2)
        self.assertGreater(meta['vad_end'],meta['vad_start'])

    def test_recovery_preserves_partial_answer(self):
        i = self.store.begin_answer('Вопрос')
        self.store.update_answer(i, 'Часть ответа', 'generating')
        self.store.recover_answers()
        self.assertEqual(self.store.history()[0]['state'], 'interrupted')
        self.assertEqual(self.store.history()[0]['answer'], 'Часть ответа')



if __name__ == '__main__': unittest.main(verbosity=2)
