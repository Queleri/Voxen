import {useEffect,useRef,useState} from 'react';
import {Play,Square,RefreshCw,Copy,Check} from 'lucide-react';
import {Button,Modal} from './components';
import {WorkspacePage} from './Workspace';
import {Choice} from './Choice';
import {PageHeader,Field,Section,Empty} from './forms';
import {call,interviewApi,screenApi,type ScreenState,type Answer,type InterviewState,type InterviewSetup,type Readiness,type Snapshot,type SessionHistory} from './api';

const phases={idle:'До начала',starting:'Запуск',listening:'В эфире',stopping:'Завершение',finished:'Завершено'};
const states:Record<string,string>={queued:'В очереди',generating:'Формируется ответ',complete:'Сохранено',stopped:'Остановлено',error:'Ошибка',interrupted:'Прервано'};
function RichAnswer({text}:{text:string}){
 return <>{text.split(/(```[\s\S]*?```|\*\*[^*]+\*\*|`[^`]+`)/g).map((part,index)=>part.startsWith('```')&&part.endsWith('```')?<code className="answer-code" key={index}>{part.slice(3,-3).replace(/^\w*\n/,'')}</code>:part.startsWith('**')&&part.endsWith('**')?<strong key={index}>{part.slice(2,-2)}</strong>:part.startsWith('`')&&part.endsWith('`')?<code key={index}>{part.slice(1,-1)}</code>:part)}</>;
}
function AnswerList({answers}:{answers:Answer[]}){
 const [copied,setCopied]=useState<number|null>(null),[copyError,setCopyError]=useState('');
 return <>{copyError&&<p role="alert">{copyError}</p>}{answers.map(a=><article className="interview-answer" key={a.id} data-answer-id={a.id}>
  <header><h2>{a.question}</h2><span className="muted">{states[a.state]??a.state}</span>{a.answer&&<Button aria-label="Копировать ответ" onClick={()=>{void navigator.clipboard.writeText(a.answer).then(()=>{setCopied(a.id);setCopyError('')}).catch(()=>setCopyError('Не удалось скопировать. Выделите текст ответа.'))}}>{copied===a.id?<Check size={14}/>:<Copy size={14}/>}</Button>}</header>
  <div className="answer-text"><RichAnswer text={a.answer||'Ожидаю текст модели…'}/></div>
 </article>)}</>;
}
function ScreenTools({interviewActive}:{interviewActive:boolean}){
 const [screen,setScreen]=useState<ScreenState|null>(null),[error,setError]=useState(''),[allowCloud,setAllowCloud]=useState(false);
 const [pending,setPending]=useState(false);
 useEffect(()=>{let stopped=false,timer:ReturnType<typeof setTimeout>;
  const poll=async()=>{try{const next=await screenApi.state();if(!stopped)setScreen(next)}catch(e){if(!stopped)setError(e instanceof Error?e.message:'Оконные функции недоступны')}finally{if(!stopped)timer=setTimeout(poll,300)}};
  let registered=false;
  const registration=setTimeout(()=>{registered=true;void screenApi.hotkey(true).then(next=>{if(!stopped)setScreen(next);else void screenApi.hotkey(false).catch(()=>{})}).catch(e=>{if(!stopped)setError(e instanceof Error?e.message:'Не удалось включить сочетание')})},50);
  void poll();return()=>{stopped=true;clearTimeout(timer);clearTimeout(registration);if(registered)void screenApi.hotkey(false).catch(()=>{})};
 },[]);
 const action=async(fn:()=>Promise<ScreenState>)=>{if(pending)return;setPending(true);setError('');try{setScreen(await fn())}catch(e){setError(e instanceof Error?e.message:'Ошибка захвата')}finally{setPending(false)}};
 const selected=screen?.phase==='selected'&&!!screen.token;
 return <section className="screen-tools" aria-label="Работа с экраном">
  <div className="screen-tools-head"><strong>Экран</strong><span className="muted">{screen?.protection.detail??'Проверяю окно…'}</span></div>
  <div className="screen-tools-actions"><Button disabled={pending||screen?.phase==='opening'||screen?.phase==='selecting'||screen?.phase==='processing'} onClick={()=>void action(screenApi.select)}>Выбрать область <kbd>Ctrl+Alt+Space</kbd></Button>
   <Button disabled={pending||!screen} onClick={()=>void action(()=>screenApi.hotkey(!screen!.hotkey))}>{screen?.hotkey?'Отключить сочетание':'Включить сочетание'}</Button>
   <Button disabled={pending} onClick={()=>void action(()=>screenApi.window('minimize'))}>Свернуть</Button>
  </div>
  {screen?.hotkey_error&&<p role="status">{screen.hotkey_error}</p>}
  {(screen?.phase==='opening'||screen?.phase==='selecting')&&<p role="status">{screen.phase==='opening'?'Открываю выбор области…':'Выделите область мышью. Esc отменяет выбор.'}</p>}
  {selected&&<><p>Область: {screen.region?.[2]} × {screen.region?.[3]} пикселей. Снимок ещё не сделан.</p>
   {screen.vision_cloud&&interviewActive&&<label className="follow-control"><input type="checkbox" checked={allowCloud} onChange={e=>setAllowCloud(e.target.checked)}/>Разрешаю отправить этот снимок в Groq для Vision</label>}
   <div className="screen-tools-actions"><Button primary disabled={pending} onClick={()=>void action(()=>screenApi.confirm(screen.token!,'ocr',false))}>Распознать текст</Button>
    <Button disabled={pending||!interviewActive||(screen.vision_cloud&&!allowCloud)} onClick={()=>void action(()=>screenApi.confirm(screen.token!,'vision',allowCloud))}>Ответ по снимку</Button>
    <Button disabled={pending} onClick={()=>void action(screenApi.cancel)}>Отмена</Button></div></>}
  {screen?.phase==='processing'&&<p role="status">{screen.message}</p>}
  {screen?.phase==='done'&&<p role="status" className="screen-result">{screen.result}</p>}
  {screen?.phase==='cancelled'&&<p role="status">{screen.message}</p>}
  {(error||screen?.error)&&<p role="alert">{error||screen?.error}</p>}
 </section>;
}
export function InterviewPage({data,onActive,onStarted}:{data:Snapshot;onActive:(v:boolean)=>void;onStarted:()=>void}){
 const [chat,setChat]=useState(false);
 const [setup,setSetup]=useState<InterviewSetup|null>(null),[state,setState]=useState<InterviewState|null>(null),[ready,setReady]=useState<Readiness|null>(null);
 const [profileId,setProfileId]=useState(String(data.active_id)),[scenario,setScenario]=useState('Полное интервью'),[device,setDevice]=useState('default_loopback'),[mode,setMode]=useState('Авто');
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[clock,setClock]=useState(Date.now()),[follow,setFollow]=useState(true);
 const revision=useRef(-1),pending=useRef(false),seen=useRef(new Set<number>()),feed=useRef<HTMLDivElement>(null),activeCallback=useRef(onActive);activeCallback.current=onActive;
 const profile=data.profiles.find(p=>p.id===Number(profileId));
 const active=!!state&&['starting','listening','stopping'].includes(state.phase);
 const apply=(next:InterviewState)=>{if(next.revision<revision.current)return;revision.current=next.revision;setState(next);activeCallback.current(['starting','listening','stopping'].includes(next.phase))};
 const run=async(fn:()=>Promise<void>)=>{if(pending.current)return;pending.current=true;setBusy(true);setError('');try{await fn()}catch(e){setError(e instanceof Error?e.message:'Ошибка связи с Python')}finally{pending.current=false;setBusy(false)}};
 const refresh=()=>run(async()=>{const s=await interviewApi.setup();setSetup(s);setDevice(s.device);setFollow(s.auto_scroll);setScenario(s.scenarios.includes(s.scenario)?s.scenario:s.scenarios[0]);setMode(s.response_mode==='По клавишам'?'По клавишам':'Авто');setReady(null)});
 useEffect(()=>{void refresh();let stopped=false,timer:ReturnType<typeof setTimeout>;
  const poll=async()=>{try{const next=await interviewApi.state(revision.current);if(!stopped&&!('unchanged'in next))apply(next)}catch(e){if(!stopped)setError(e instanceof Error?e.message:'Связь с Python потеряна')}finally{if(!stopped)timer=setTimeout(poll,200)}};
  void poll();const tick=setInterval(()=>setClock(Date.now()),1000);return()=>{stopped=true;clearTimeout(timer);clearInterval(tick)};
 },[]);
 useEffect(()=>{if(follow&&feed.current)feed.current.scrollTop=feed.current.scrollHeight;
  const fresh=(state?.answers??[]).filter(a=>a.answer&&!seen.current.has(a.id));
  const frame=requestAnimationFrame(()=>{for(const a of fresh){seen.current.add(a.id);void interviewApi.visible(a.id).catch(()=>{seen.current.delete(a.id)})}});return()=>cancelAnimationFrame(frame);
 },[state?.revision,follow]);
 useEffect(()=>{setReady(null)},[profileId]);
 const elapsed=state?.started?Math.max(0,Math.floor(((state.ended?state.ended*1000:clock)-state.started*1000)/1000)):0;
 const duration=`${String(Math.floor(elapsed/60)).padStart(2,'0')}:${String(elapsed%60).padStart(2,'0')}`;
 const showSession=state&&state.phase!=='idle';
 const act=(name:'answer'|'stop_answer'|'rescue'|'force')=>void run(async()=>apply(await interviewApi.action(name)));
 return <div className="screen interview-screen"><PageHeader title="Интервью" description={active?`${state.profile} · ${duration}`:'Профиль, звук и готовность — перед началом разговора.'} action={active?<Button disabled={busy||state.phase==='stopping'} onClick={()=>void run(async()=>apply(await interviewApi.finish()))}><Square size={13}/>Завершить интервью</Button>:undefined}/>
 {error&&<div className="interview-message" role="alert">{error}</div>}
 <Button onClick={()=>setChat(!chat)}>{chat?'Скрыть чат-бот':'Чат-бот'}</Button>
 {chat&&<WorkspacePage route="Проверка ответов" data={data} onSaved={()=>{}}/>}
 <ScreenTools interviewActive={active&&state?.phase!=='stopping'}/>
 {!active&&<div className="interview-launch">
  <div className="launch-settings"><Section title="Подготовка">
   <Field label="Профиль"><Choice label="Профиль интервью" value={profileId} disabled={busy} options={data.profiles.map(p=>({value:String(p.id),label:p.name,description:p.role}))} onChange={setProfileId}/></Field>
   <Field label="Сценарий"><Choice label="Сценарий интервью" value={scenario} disabled={busy||!setup} options={(setup?.scenarios??[]).map(s=>({value:s,label:s}))} onChange={setScenario}/></Field>
   <Field label="Источник звука"><Choice label="Источник звука" value={device} disabled={busy||!setup?.devices.length} options={setup?.devices.map(d=>({value:d.id,label:d.label}))??[]} onChange={setDevice}/></Field>
   <Field label="Ответы"><Choice label="Запуск ответа" value={mode} disabled={busy} options={['Авто','По клавишам'].map(s=>({value:s,label:s}))} onChange={setMode}/></Field>
  </Section><div className="launch-actions"><Button primary disabled={busy||!ready?.ready||!profile||!setup?.devices.some(d=>d.id===device)} onClick={()=>void run(async()=>{const next=await interviewApi.start({profile_id:Number(profileId),scenario,device,mode});apply(next);onActive(true);seen.current.clear();onStarted()})}><Play size={14}/>{busy?'Подождите…':'Начать интервью'}</Button><Button disabled={busy} onClick={()=>void refresh()}><RefreshCw size={14}/>Устройства</Button></div>
  {setup?.device_error&&<p role="alert">{setup.device_error}</p>}</div>
  <aside className="launch-readiness"><h2>Готовность</h2><p>{profile?.model==='local'?'Whisper Small · Qwen3 4B':profile?.model==='fast'?'Whisper Turbo · GPT-OSS 120B':'Whisper Large V3 · Qwen 3.6'}</p><div className="source-count">{profile?.primary.length??0} основных · {profile?.shared.length??0} дополнительных материалов</div>
   {!!profile&&(profile.primary.length>0||profile.shared.length>0)&&<details className="attached-materials"><summary>Подключённые материалы</summary><ul>{data.materials.filter(m=>profile.primary.includes(m.id)||profile.shared.includes(m.id)).map(m=><li key={m.id}>{m.name}<small>{profile.shared.includes(m.id)?'Дополнительный':m.category}</small></li>)}</ul></details>}
   <Button disabled={busy||!profile} onClick={()=>void run(async()=>setReady(await interviewApi.check(Number(profileId))))}>{busy?'Проверяю…':'Проверить готовность'}</Button>
   <ul className="component-list">{ready?.components.map(c=><li key={c.id}><span>{c.ready?'✓':'—'}</span><div><strong>{c.label}</strong><small>{c.detail}</small></div></li>)}</ul>
   {!ready&&<p className="muted">Перед запуском проверим устройство, VAD и доступность моделей.</p>}{ready?.fallback&&<p>Выбранный режим Groq не подтверждён. Доступна существующая резервная цепочка, включая локальную Qwen.</p>}
   {setup?.unavailable.map(v=><small className="unavailable-note" key={v}>{v}</small>)}
  </aside>
 </div>}
 {showSession&&<section className="live-interview"><div className="session-strip"><span className="session-phase"><span className="tiny-dot"/>{phases[state.phase]}</span><span>{duration}</span><span className="session-source" title={state.source}>{state.source}</span></div>
  <div className="session-controls">{active&&<>{state.mode==='По клавишам'&&<Button primary disabled={busy||state.phase==='stopping'} onClick={()=>act('answer')}>Выдать ответ{state.manual_count>0?` · ${state.manual_count}`:''}<kbd>Ctrl+Shift+Space</kbd></Button>}<Button disabled={busy||!state.busy||state.phase==='stopping'} onClick={()=>act('stop_answer')}>Остановить ответ</Button><details className="rescue-actions"><summary>Если вопрос пропущен</summary><div><Button disabled={busy||state.phase==='stopping'} onClick={()=>act('rescue')}>Распознать повторно <kbd>Ctrl+Shift+R</kbd></Button><Button disabled={busy||state.phase==='stopping'} onClick={()=>act('force')}>Ответить на реплику <kbd>Ctrl+Shift+Enter</kbd></Button></div></details></>}<label className="follow-control"><input type="checkbox" checked={follow} onChange={e=>{setFollow(e.target.checked);void call('workspace','save_settings',{auto_scroll:e.target.checked?'1':'0'}).catch(e=>setError(String(e)))}}/>Следить за ответом</label></div>
  <div className="session-status" role="status"><span>{state.speech_status}</span><span>{state.status}</span></div>
  {state.errors.length>0&&<details className="session-errors" open><summary>Сообщения · {state.errors.length}</summary>{state.errors.map((e,i)=><p key={i}>{e}</p>)}</details>}
  <div className="answer-feed" ref={feed}><AnswerList answers={state.answers}/>{!state.answers.length&&<Empty>{active?'Слушаю. Здесь появится ответ на реплику интервьюера.':'В этой сессии ещё нет ответов.'}</Empty>}</div>
  {state.transcript.length>0&&<details className="session-transcript"><summary>Последние распознанные реплики</summary><div>{state.transcript.map((t,i)=><p key={i}>{t}</p>)}</div></details>}
 </section>}
 </div>;
}

export function HistoryPage(){
 const [remove,setRemove]=useState(false);
 const [rows,setRows]=useState<SessionHistory[]>([]),[answers,setAnswers]=useState<Answer[]>([]),[selected,setSelected]=useState(''),[error,setError]=useState('');
 const seq=useRef(0);
 const refresh=()=>{void interviewApi.history().then(setRows).catch(e=>setError(String(e)))};
 useEffect(refresh,[]);
 const pick=async(id:string)=>{const request=++seq.current;setSelected(id);setAnswers([]);setError('');try{const next=await interviewApi.answers(id);if(request===seq.current)setAnswers(next)}catch(e){if(request===seq.current)setError(String(e))}};
 return <div className="screen"><PageHeader title="История интервью" description="Сессии и ответы из локальной базы." action={<Button onClick={refresh}>Обновить</Button>}/>{error&&<p role="alert">{error}</p>}<div className="interview-history"><aside>{rows.map(s=><button className={`history-session ${selected===s.id?'selected':''}`} key={s.id} onClick={()=>void pick(s.id)}><strong>{s.started}</strong><span>{s.device}</span><small>{s.ended?'Завершено':'Не завершено'} · {s.answers} ответов</small></button>)}{!rows.length&&<Empty>История пока пуста</Empty>}</aside><div className="history-answers">{selected&&<Button onClick={()=>setRemove(true)}>Удалить сессию</Button>}<AnswerList answers={answers}/>{!answers.length&&<Empty>{selected?'Нет сохранённых ответов':'Выберите сессию'}</Empty>}</div></div>{remove&&<Modal title="Удалить сессию?" onClose={()=>setRemove(false)}><p>Ответы и расшифровка этой сессии будут удалены после создания резервной копии.</p><Button onClick={()=>setRemove(false)}>Отмена</Button><Button primary onClick={()=>{void call('workspace','delete_session',{id:selected,confirmed:true}).then(()=>{setRemove(false);setSelected('');setAnswers([]);refresh()}).catch(e=>{setRemove(false);setError(String(e))})}}>Удалить</Button></Modal>}</div>;
}
