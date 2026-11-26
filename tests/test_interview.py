"""Adapter regressions with deterministic engines; no live microphone or API here."""
from contextlib import closing
import ast
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from backend.bridge import Bridge
from backend.storage import ROOT, DB
from backend.interview import Interview, SCENARIOS, core

def until(predicate, timeout=4):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if predicate(): return
        time.sleep(.02)
    raise AssertionError('Timed out waiting for adapter state')

class Lease:
    def __init__(self): self.held=False
    def acquire(self): self.held=True
    def release(self): self.held=False

class FakeSession:
    def __init__(self, device, sid, store, emit, pause):
        from session_local import DialogMemory
        self.session_id=sid; self.store=store; self.emit=emit
        self.stopped=threading.Event(); self.dialog_memory=DialogMemory(8)
        self.capture_thread=None; self.consumer_thread=None
    def start(self):
        def capture(): self.stopped.wait()
        def consume():
            self.emit('session_status',(self.session_id,'listening'))
            self.stopped.wait(); self.emit('session_finished',(self.session_id,None))
        self.capture_thread=threading.Thread(target=capture,daemon=True)
        self.consumer_thread=threading.Thread(target=consume,daemon=True)
        self.capture_thread.start(); self.consumer_thread.start()
    def stop(self): self.stopped.set()

class InterviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'evidence')
        self.path=Path(self.temp.name)/'copy.sqlite3'
        with closing(sqlite3.connect(DB)) as src,closing(sqlite3.connect(self.path)) as dst: src.backup(dst)
        self.api=Bridge(self.path)
        self.engine=Interview(self.api._store,FakeSession,Lease); self.api._interview=self.engine
        self.profile=self.api.get_bootstrap()['data']['profiles'][0]
        self.setup_patch=patch.object(self.engine,'setup',return_value={'devices':[{'id':'default_loopback','label':'Test loopback'}]})
        self.ready_patch=patch.object(self.engine,'check',return_value={'ready':True})
        self.pa_patch=patch('pyaudiowpatch.PyAudio')
        self.resolve_patch=patch('audio_local.resolve_device',return_value={'maxInputChannels':2})
        self.hotkey_patch=patch.object(self.engine,'_register_hotkeys')
        self.messages_patch=patch.object(core,'messages',return_value=([{'role':'user','content':'test'}],['test material']))
        for p in (self.setup_patch,self.ready_patch,self.pa_patch,self.resolve_patch,self.hotkey_patch,self.messages_patch): p.start()
        self.release=threading.Event()
    def tearDown(self):
        self.release.set(); self.engine.finish()
        until(lambda:not self.engine.active and not self.engine.busy)
        self.engine.dispose(); patch.stopall(); self.temp.cleanup()
    def start(self,mode='Авто'):
        value=self.api.start_interview(dict(profile_id=self.profile['id'],scenario=SCENARIOS[0],device='default_loopback',mode=mode))
        self.assertTrue(value['ok'],value); until(lambda:self.engine.phase=='listening')
    def generate(self,msgs,cancel,token,length,store,provider=None):
        token('Первая часть. ')
        self.release.wait(2)
        text='Первая часть. '
        if not cancel.is_set(): token('Продолжение.'); text+='Продолжение.'
        return text,.01,.2
    def question(self,text='Что такое структура?',**extra):
        self.engine.events.put(('session_question',(self.engine.session_id,dict(text=text,**extra))))
    def test_literal_legacy_handlers_preserved(self):
        manifest=json.loads((ROOT/'tests/fixtures/interview-handlers.json').read_text())
        text=(ROOT/'backend/legacy/interview_methods.py').read_text(encoding='utf-8')
        lines=text.splitlines(); cls=next(n for n in ast.parse(text).body if isinstance(n,ast.ClassDef))
        for node in cls.body:
            if isinstance(node,ast.FunctionDef):
                original=next(v for k,v in manifest.items() if k.endswith(':'+node.name))
                self.assertEqual(hashlib.sha256('\n'.join(lines[node.lineno-1:node.end_lineno]).encode()).hexdigest(),original)
    def test_validated_start_and_duplicate_start(self):
        self.start()
        self.assertFalse(self.api.start_interview(dict(profile_id=self.profile['id'],scenario=SCENARIOS[0],device='default_loopback',mode='Авто'))['ok'])
        self.assertFalse(self.api.start_interview({'device':'bad'})['ok'])
    def test_profile_and_sources_locked_during_session(self):
        self.start()
        self.assertFalse(self.api.activate_profile(self.profile['id'])['ok'])
        self.assertFalse(self.api.save_profile({'name':'Blocked','role':'QA'})['ok'])
        self.assertFalse(self.api.delete_profile(self.profile['id'],True)['ok'])
    def test_stream_appears_before_complete_and_final_is_identical(self):
        with patch.object(core,'generate',side_effect=self.generate):
            self.start(); self.question()
            until(lambda:bool(self.engine.rows and self.engine.rows[0]['answer']))
            row=self.engine.rows[0]; self.assertEqual(row['answer'],'Первая часть. ')
            self.assertTrue(self.engine.busy)
            self.release.set(); until(lambda:not self.engine.busy)
            self.assertEqual(row['answer'],'Первая часть. Продолжение.')
            self.assertEqual(row['state'],'complete')
            self.assertEqual(self.api.get_interview_history(self.engine.session_id)['data'][0]['answer'],row['answer'])
    def test_multiple_questions_do_not_mix_streams(self):
        with patch.object(core,'generate',side_effect=self.generate):
            self.start(); self.question('Первый?'); self.question('Второй?')
            until(lambda:len(self.engine.rows)==2)
            self.engine.events.put(('token',(-1,'STALE')))
            self.release.set(); until(lambda:not self.engine.busy and not self.engine.pending)
            self.assertEqual(len(self.engine.rows),2)
            self.assertTrue(all(r['answer']=='Первая часть. Продолжение.' for r in self.engine.rows))
    def test_manual_accumulates_and_uses_same_generator(self):
        with patch.object(core,'generate',side_effect=self.generate) as generation:
            self.start('По клавишам'); self.question('Первый?'); self.question('Второй?')
            until(lambda:len(self.engine.manual_questions)==2)
            self.assertFalse(generation.called); self.assertFalse(self.engine.rows)
            self.engine.command('answer'); self.release.set()
            until(lambda:generation.call_count==2 and not self.engine.busy)
            self.assertEqual(len(self.engine.rows),2)
    def test_automatic_duplicate_creates_one_answer(self):
        with patch.object(core,'generate',side_effect=self.generate) as generation:
            self.start(); self.question(); self.question(); self.release.set()
            until(lambda:generation.called and not self.engine.busy)
            self.assertEqual(len(self.engine.rows),1)
    def test_resolved_context_and_memory_reach_existing_builder(self):
        with patch.object(core,'generate',side_effect=self.generate),patch.object(core,'messages',return_value=([],[])) as builder:
            self.start(); self.question('Почему?',resolved_context='Оптимизация отчёта: временные таблицы',topic_id=1)
            until(lambda:builder.called); self.release.set(); until(lambda:not self.engine.busy)
            self.assertIn('временные таблицы',builder.call_args.kwargs['resolved_context'])
    def test_finish_waits_for_generation_and_releases_audio(self):
        with patch.object(core,'generate',side_effect=self.generate):
            self.start(); lease=self.engine._lease; self.question()
            until(lambda:self.engine.busy and bool(self.engine.rows[0]['answer']))
            self.engine.finish(); self.assertEqual(self.engine.phase,'stopping'); self.assertTrue(lease.held)
            self.release.set(); until(lambda:self.engine.phase=='finished')
            self.assertFalse(lease.held); self.assertFalse(self.engine.session)
            self.assertIsNotNone(self.api.list_interview_history()['data'][0]['ended'])
    def test_device_error_stops_and_remains_visible(self):
        self.start(); self.engine.events.put(('session_error',(self.engine.session_id,'Device disconnected')))
        until(lambda:self.engine.phase=='finished')
        self.assertIn('Device disconnected',self.engine.snapshot()['errors'])
    def test_stale_session_events_ignored(self):
        self.start(); self.engine.events.put(('session_question',('old',{'text':'stale'})))
        time.sleep(.15); self.assertFalse(self.engine.rows)
    def test_new_session_clears_previous_context(self):
        self.start('По клавишам'); old=self.engine.session.dialog_memory
        self.question(); until(lambda:bool(self.engine.manual_questions))
        self.engine.finish(); until(lambda:self.engine.phase=='finished')
        self.start(); self.assertIsNot(self.engine.session.dialog_memory,old)
        self.assertFalse(self.engine.manual_questions); self.assertFalse(self.engine.transcripts)
    def test_hidden_candidate_status_does_not_create_answer_or_transcript(self):
        self.start(); self.engine.events.put(('session_status',(self.engine.session_id,'Уточнение кандидата учтено.')))
        time.sleep(.15); self.assertFalse(self.engine.rows); self.assertFalse(self.engine.transcripts)
    def test_revision_suppresses_unchanged_payload_and_validates(self):
        self.assertTrue(self.engine.snapshot(self.engine.revision)['unchanged'])
        self.assertFalse(self.api.get_interview_state('bad')['ok'])
        self.assertFalse(self.api.interview_action('arbitrary')['ok'])
    def test_not_ready_does_not_start_or_acquire(self):
        self.ready_patch.stop()
        with patch.object(self.engine,'check',return_value={'ready':False}):
            with self.assertRaises(ValueError): self.engine.start(self.profile,SCENARIOS[0],'default_loopback','Авто')
        self.assertFalse(self.engine.active); self.assertIsNone(self.engine._lease)

class CaptureStopTests(unittest.TestCase):
    def test_idle_loopback_stops_without_waiting_for_another_playback(self):
        from types import SimpleNamespace
        import session_local
        events=[]
        session=session_local.Session('default_loopback',1,SimpleNamespace(get=lambda key,default:default),
                                      lambda kind,value:events.append((kind,value)))
        stream=Mock()
        stream.get_read_available.return_value=0
        with patch('pyaudiowpatch.PyAudio') as audio, patch.object(session_local,'StreamingVAD'), \
                patch('audio_local.resolve_device',return_value={
                    'index':0,'name':'QA idle loopback','defaultSampleRate':48000,
                    'maxInputChannels':2,'isLoopbackDevice':True}):
            audio.return_value.__enter__.return_value.open.return_value.__enter__.return_value=stream
            thread=threading.Thread(target=session.capture,daemon=True)
            thread.start()
            try:
                until(lambda:stream.get_read_available.called)
            finally:
                session.stop()
                thread.join(1)
        self.assertFalse(thread.is_alive())
        self.assertTrue(session.captured.is_set())
        stream.read.assert_not_called()
        self.assertFalse(any(kind=='session_error' for kind,value in events),events)

if __name__=='__main__': unittest.main()
