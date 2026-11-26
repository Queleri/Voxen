"""Unmodified methods extracted from SessionApp / CopilotApp. See snapshot manifest."""

import time
import threading
from pathlib import Path
import core

class InterviewMethods:

    def enqueue_question(self, question, session_id='', automatic=False, image_path=None,
                         resolved_context='', topic_id=None, dialog_memory=None, utterance_ended_at=0,
                         utterance_id='',utterance_finalized_at=0):
        normalized = ' '.join(question.lower().split())
        if automatic and normalized == self.last_question[0] and time.monotonic() - self.last_question[1] < 12: return
        self.last_question = normalized, time.monotonic()
        answer_id = self.store.begin_answer(question, session_id)
        self.generation_utterance_end[answer_id]=float(utterance_ended_at or 0)
        self.generation_utterance_id[answer_id]=str(utterance_id or '')
        self.generation_session_id[answer_id]=str(session_id or '')
        self.generation_finalized_at[answer_id]=float(utterance_finalized_at or 0)
        self.add_card({'id': answer_id, 'question': question, 'answer': '', 'state': 'queued'})
        self.pending.append((answer_id, question, session_id, image_path,
                             resolved_context, topic_id, dialog_memory, utterance_ended_at))
        self.refresh_history(); self.process_next()

    def process_next(self):
        if self.busy or not self.pending or self.closed: return
        answer_id, question, sid, image_path, resolved_context, topic_id, dialog_memory, utterance_ended_at = self.pending.popleft()
        self.busy = True; self.active_answer = answer_id; self.cancel = threading.Event()
        cancel = self.cancel
        length = {'Коротко': 220, 'Обычно': 420, 'Подробно': 750}[self.length.get()]
        followup = self.followup.get()
        self.status.set(f'Готовлю ответ · в очереди ещё {len(self.pending)}')
        def run():
            text, state, sources = '', 'generating', []
            saved_at = time.monotonic(); final = 'Ответ сохранён.'; first_received=None; request_started=None
            request_started_wall=''
            try:
                msgs, sources = core.messages(self.store, question, followup, sid or None,
                                              resolved_context=resolved_context,
                                              utterance_id=self.generation_utterance_id.get(answer_id,''),
                                              utterance_ended_at=utterance_ended_at)
                if image_path:sources=['Снимок выбранной области']+sources
                self.store.update_answer(answer_id, '', state, sources)
                def on_token(token):
                    nonlocal text, saved_at, first_received
                    text += token; self.events.put(('token', (answer_id, token)))
                    if first_received is None:
                        first_received=time.monotonic()
                        self.store.set('last_model_request_started_at',request_started_wall)
                        self.store.set('last_first_chunk_at',time.strftime('%Y-%m-%dT%H:%M:%S'))
                        self.store.set('last_request_to_first_chunk_ms',str(round((first_received-request_started)*1000)))
                        if utterance_ended_at:
                            self.store.set('last_utterance_to_first_chunk_ms',str(round((first_received-utterance_ended_at)*1000)))
                        trace_id=self.generation_utterance_id.get(answer_id,'')
                        if trace_id:
                            import session_local
                            session_local.log_utterance_drop(self.store,question,0,'first_answer_chunk',True,True,
                                stage='generation',extra={'session_id':sid,'utterance_id':trace_id,
                                'latency':{'request_start_to_first_answer_chunk_ms':round((first_received-request_started)*1000,2)}})
                    if time.monotonic() - saved_at > .5:
                        self.store.update_answer(answer_id, text, 'generating'); saved_at = time.monotonic()
                selected_provider=getattr(self,'session_provider',None)
                request_started=time.monotonic(); request_started_wall=time.strftime('%Y-%m-%dT%H:%M:%S')
                self.generation_request_started[answer_id]=request_started
                trace_id=self.generation_utterance_id.get(answer_id,'')
                if trace_id:
                    import session_local
                    session_local.log_utterance_drop(self.store,question,0,'generation_request_started',
                        True,True,stage='generation',extra={'session_id':sid,'utterance_id':trace_id,
                        'resolved_request':resolved_context or question,
                        'latency':{'finalized_to_request_start_ms':round(
                            (request_started-self.generation_finalized_at.get(answer_id))*1000,2)
                            if self.generation_finalized_at.get(answer_id) else None}})
                if image_path:
                    answer,first,total=(core.generate_vision(msgs,image_path,cancel,on_token,length,self.store,selected_provider)
                                        if selected_provider else core.generate_vision(msgs,image_path,cancel,on_token,length,self.store))
                else:
                    answer,first,total=(core.generate(msgs,cancel,on_token,length,self.store,selected_provider)
                                        if selected_provider else core.generate(msgs,cancel,on_token,length,self.store))
                text = answer; state = 'stopped' if cancel.is_set() else 'complete'
                if state=='complete' and dialog_memory and topic_id:
                    dialog_memory.attach_answer(topic_id,text)
                if not text and state == 'complete': state = 'error'; text = 'Модель вернула пустой ответ.'
                cloud_error = self.store.get('last_cloud_error', '')
                final = 'Ответ остановлен; полученный текст сохранён.' if cancel.is_set() else f'Ответ сохранён · {total:.1f} с'
                self.store.set('last_generation_total_ms',str(round((time.monotonic()-request_started)*1000)))
                self.store.set('last_generation_finished_at',time.strftime('%Y-%m-%dT%H:%M:%S'))
                provider=self.store.get('ai_provider','local')
                if cloud_error and provider=='groq':
                    final += ' · Groq недоступен, использована локальная модель: ' + cloud_error
            except Exception as e:
                state = 'error'; note = '\n[Ошибка: ' + str(e) + ']'
                text += note; self.events.put(('token', (answer_id, note))); final = 'Ошибка ответа. Текст сохранён в истории.'
            finally:
                self.store.update_answer(answer_id, text, state, sources)
                trace_id=self.generation_utterance_id.get(answer_id,'')
                if trace_id and request_started:
                    import session_local
                    session_local.log_utterance_drop(self.store,question,0,'generation_complete',True,True,
                        stage='generation',extra={'session_id':sid,'utterance_id':trace_id,
                        'latency':{'request_start_to_generation_complete_ms':round((time.monotonic()-request_started)*1000,2)}})
                self.events.put(('done', (answer_id, final)))
                if image_path:
                    try:Path(image_path).unlink(missing_ok=True)
                    except OSError:pass
        self.worker(run)

    def stop(self):
        self.cancel.set()
        while self.pending:
            answer_id, _, _, image_path, _, _, _, _ = self.pending.popleft()
            self.store.update_answer(answer_id, '', 'stopped'); self.append_token(answer_id, '[Ответ отменён]')
            if image_path:
                try:Path(image_path).unlink(missing_ok=True)
                except OSError:pass
        self.status.set('Останавливаю ответы. Прослушивание управляется кнопкой сессии.'); self.refresh_history()

    def on_detected_question(self, value, sid):
        turn=value if isinstance(value,dict) else {'text':str(value)}
        question=str(turn.get('text','')).strip()
        if not question:return
        self.latest_utterance = question
        self.latest_question = question
        context={'resolved_context':str(turn.get('resolved_context','')),
                 'topic_id':turn.get('topic_id'),
                 'dialog_memory':getattr(self.session,'dialog_memory',None),
                 'utterance_ended_at':turn.get('utterance_ended_at',0),
                 'utterance_id':turn.get('utterance_id',''),
                 'utterance_finalized_at':turn.get('utterance_finalized_at',0)}
        if self.mode.get() == 'Авто':
            if context['resolved_context'] or context['topic_id'] is not None:
                self.enqueue_question(question, sid, True, None, **context)
            else:self.enqueue_question(question, sid, True)
        else:
            normalized=' '.join(question.lower().split())
            if normalized and all(' '.join(question.lower().split())!=normalized for question in self.manual_questions):
                self.manual_questions.append(question); self.manual_contexts.append(context)
            self.update_manual_queue()
            count=len(self.manual_questions)
            note=f'Ожидают ответа: {count}. Нажмите Ctrl+Shift+Space или «Выдать ответы».'
            self.status.set(note); self.session_status.set(note)

    def answer_on_hotkey(self):
        if not self.session or self.mode.get()=='Авто':return
        questions=list(self.manual_questions)
        contexts=list(self.manual_contexts)
        if not questions and self.latest_utterance:
            normalized=' '.join(self.latest_utterance.lower().split())
            if normalized!=self.manual_last_submitted:
                questions=[self.latest_utterance]; contexts=[{}]
        if not questions:
            note='Новых вопросов пока нет. Продолжаю слушать.'
            self.status.set(note); self.session_status.set(note); return
        self.manual_questions.clear(); self.manual_contexts.clear()
        self.manual_last_submitted=' '.join(questions[-1].lower().split()); self.update_manual_queue()
        for index,question in enumerate(questions):
            context=contexts[index] if index<len(contexts) else {}
            if context.get('resolved_context') or context.get('topic_id') is not None:
                self.enqueue_question(question,self.session_id,False,None,**context)
            else:self.enqueue_question(question,self.session_id,False)
        note=f'Отправлено вопросов: {len(questions)}. Прослушивание продолжается.'
        self.status.set(note); self.session_status.set(note)

    def rescue_audio_hotkey(self):
        if not self.session:
            self.status.set('Сначала запустите интервью.'); return
        self.session.rescue_last_audio()

    def force_answer_hotkey(self):
        if not self.session:
            self.status.set('Сначала запустите интервью.'); return
        self.session.force_last_transcript()
