import {useEffect,useState} from 'react';
import {Button,Modal} from './components';
import {PageHeader,Field,Section} from './forms';
import {Choice} from './Choice';
import {call,type Snapshot,type Profile,type Document} from './api';
import {HistoryPage} from './Interview';

type Overview={counts:Record<string,number>;states:{state:string;count:number}[];categories:string[];folders:{id:number;name:string}[]};
type Job={phase:string;text:string;error:string;sources:string[]};
type IndexJob={phase:'idle'|'running'|'done'|'error'|'cancelled';documents:number;changed:number;error:string};
type Settings={values:Record<string,string>;has_key:boolean;paths:Record<string,string>;ocr:string;vision:string};
const api=<T,>(action:string,payload:object={})=>call<T>('workspace',action,payload);

export function WorkspacePage({route,data,onSaved,onDirty}:{route:string;data:Snapshot;onSaved:()=>void;onDirty?:(dirty:boolean)=>void}){
 const [duplicates,setDuplicates]=useState('skip');
 const [dirty,setDirty]=useState(false),[discard,setDiscard]=useState<(()=>void)|null>(null);
 useEffect(()=>{onDirty?.(dirty);return()=>onDirty?.(false)},[dirty,onDirty]);
 const [confirm,setConfirm]=useState<'document'|'folder'|null>(null),[devices,setDevices]=useState<{id:string;label:string}[]>([]),[clearKey,setClearKey]=useState(false);
 const [overview,setOverview]=useState<Overview|null>(null),[error,setError]=useState(''),[notice,setNotice]=useState(''),[busy,setBusy]=useState(false);
 const [material,setMaterial]=useState({id:null as number|null,title:'',category:'Другие материалы',body:'',folder:data.folders[0]?.id??0});
 const [profile,setProfile]=useState<Profile>(()=>structuredClone(data.profiles.find(p=>p.id===data.active_id)!));
 const [settings,setSettings]=useState<Settings|null>(null),[key,setKey]=useState(''),[question,setQuestion]=useState(''),[folderName,setFolderName]=useState('');
 const [job,setJob]=useState<Job>({phase:'idle',text:'',error:'',sources:[]}),[models,setModels]=useState<Record<string,boolean>|null>(null);
 const [indexJob,setIndexJob]=useState<IndexJob|null>(null);
 const run=async(fn:()=>Promise<void>)=>{setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError(e instanceof Error?e.message:String(e))}finally{setBusy(false)}};
 useEffect(()=>{if(route==='Настройки')void call<{devices:{id:string;label:string}[]}>('get_interview_setup').then(v=>setDevices(v.devices)).catch(e=>setError(String(e)));void api<Overview>('overview').then(setOverview).catch(e=>setError(String(e)));void api<Settings>('settings').then(setSettings).catch(e=>setError(String(e)))},[]);
 useEffect(()=>{if(route!=='Проверка ответов')return;let stopped=false,timer:ReturnType<typeof setTimeout>;const poll=async()=>{try{const v=await api<Job>('job');if(!stopped)setJob(v)}catch(e){if(!stopped)setError(String(e))}finally{if(!stopped)timer=setTimeout(poll,200)}};void poll();return()=>{stopped=true;clearTimeout(timer)}},[route]);
 useEffect(()=>{
  if(route!=='Инструменты')return;
  let stopped=false,timer:ReturnType<typeof setTimeout>;
  const poll=async()=>{
   try{
    const next=await api<IndexJob>('index_job');
    if(!stopped){
     setIndexJob(next);
     if(next.phase==='running')timer=setTimeout(poll,300);
    }
   }catch(e){if(!stopped)setError(String(e))}
  };
  void poll();
  return()=>{stopped=true;clearTimeout(timer)};
 },[route,indexJob?.phase==='running']);
 const importMaterials=()=>run(async()=>{
  const result=await api<{imported:[number,'created'|'updated'][];skipped:string[];cancelled?:boolean}>(
   'import_documents',{category:material.category,folder:material.folder,duplicates});
  if(result.cancelled){setNotice('Импорт отменён');return}
  if(result.imported.length)onSaved();
  const replaced=result.imported.filter(([,action])=>action==='updated').length;
  setNotice(`Импортировано: ${result.imported.length}. Заменено: ${replaced}. Пропущено: ${result.skipped.join(', ')||'нет'}`);
 });
 const pick=async(id:string)=>{setDirty(false);if(!id){setMaterial({id:null,title:'',category:'Другие материалы',body:'',folder:data.folders[0]?.id??0});return}await run(async()=>{const d=await call<Document>('get_material',Number(id));setMaterial({id:d.id,title:d.name,body:d.body,category:d.category,folder:data.materials.find(m=>m.id===d.id)?.folder??data.folders[0].id})})};
 return <div className="screen interview-screen"><PageHeader title={route}/><div onChange={()=>{if(['Редактор','Стиль ответов','Настройки'].includes(route))setDirty(true)}} style={{padding:'0 28px 24px'}}>
 {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
 {route==='Редактор'&&<><Section title="Материал"><Field label="Открыть"><Choice label="Редактируемый материал" value={String(material.id??'')} options={[{value:'',label:'Новый материал'},...data.materials.map(d=>({value:String(d.id),label:d.name}))]} onChange={v=>{if(dirty)setDiscard(()=>()=>void pick(v));else void pick(v)}} disabled={busy}/></Field>
 <Field label="Название"><input className="control" aria-label="Название материала" value={material.title} onChange={e=>setMaterial({...material,title:e.target.value})}/></Field>
 <Field label="Категория"><Choice label="Категория материала" value={material.category} options={(overview?.categories??[]).map(v=>({value:v,label:v}))} onChange={category=>{setDirty(true);setMaterial({...material,category})}}/></Field>
 <Field label="Папка"><Choice label="Папка редактора" value={String(material.folder)} options={data.folders.map(f=>({value:String(f.id),label:f.name}))} onChange={v=>{setDirty(true);setMaterial({...material,folder:Number(v)})}}/></Field>
 <textarea aria-label="Текст материала" className="control" rows={16} value={material.body} onChange={e=>setMaterial({...material,body:e.target.value})}/></Section>
 <div className="session-controls"><Button disabled={busy||material.id===null} onClick={()=>setConfirm('document')}>Удалить материал</Button><Button primary disabled={busy} onClick={()=>void run(async()=>{const v=await api<{id:number}>('save_document',material);setMaterial({...material,id:v.id});onSaved();setDirty(false);setNotice('Материал сохранён')})}>Сохранить материал</Button>
 <Button disabled={busy} onClick={()=>void importMaterials()}>Импорт файлов</Button></div>
 <Field label="При повторном импорте"><Choice label="Дубликаты" value={duplicates} options={[{value:'skip',label:'Пропустить'},{value:'replace',label:'Заменить существующий материал'},{value:'copy',label:'Создать отдельный материал'}]} onChange={setDuplicates}/></Field>
 <Section title="Папки"><Field label="Название папки"><input className="control" aria-label="Название папки" value={folderName} onChange={e=>setFolderName(e.target.value)}/></Field>
 <div className="session-controls"><Button disabled={busy} onClick={()=>void run(async()=>{await api('rename_folder',{id:material.folder,name:folderName});onSaved();setNotice('Папка переименована')})}>Переименовать выбранную папку</Button><Button disabled={busy} onClick={()=>setConfirm('folder')}>Удалить пустую папку</Button>
 <Button disabled={busy} onClick={()=>void run(async()=>{await api('save_folder',{name:folderName});onSaved();setFolderName('');setNotice('Папка создана')})}>Создать папку</Button></div></Section></>}
 {route==='Проверка ответов'&&<><p>Ответ по материалам активного профиля. Режим модели и стиль берутся из профиля.</p><textarea className="control" aria-label="Проверочный вопрос" rows={5} value={question} onChange={e=>setQuestion(e.target.value)}/><div className="session-controls"><Button primary disabled={busy||job.phase==='running'} onClick={()=>void run(async()=>setJob(await api<Job>('ask',{question})))}>Спросить</Button><Button disabled={job.phase!=='running'} onClick={()=>void run(async()=>setJob(await api<Job>('stop')))}>Остановить</Button><Button disabled={job.phase==='running'||busy} onClick={()=>void run(async()=>setJob(await api<Job>('reset')))}>Сбросить контекст</Button></div><p role="status">{job.phase==='running'?'Формируется ответ…':job.phase==='done'?'Ответ готов':job.phase==='stopped'?'Остановлено':''}</p>{job.error&&<p role="alert">{job.error}</p>}<div className="answer-text">{job.text}</div></>}
 {route==='Отчёты'&&<><Section title="Статистика"><p>Профилей: {overview?.counts.profiles??0} · Материалов: {overview?.counts.documents??0} · Интервью: {overview?.counts.sessions??0} · Ответов: {overview?.counts.history??0}</p>{overview?.states.map(s=><p key={s.state}>{s.state}: {s.count}</p>)}<Button disabled={busy} onClick={()=>void run(async()=>{const v=await api<{saved:boolean}>('export_history');setNotice(v.saved?'История экспортирована':'Экспорт отменён')})}>Экспорт истории в TXT</Button></Section><HistoryPage/></>}
 {route==='Стиль ответов'&&profile&&<><p>{profile.name} · настройки активного профиля</p><Section title="Формат">{(['language','length','points'] as const).map((k,i)=><Field key={k} label={['Язык','Подробность','Пункты'][i]}>{k==='length'?<Choice label="Подробность ответа" value={profile[k]} options={['Коротко','Обычно','Подробно'].map(v=>({value:v,label:v}))} onChange={v=>{setDirty(true);setProfile({...profile,[k]:v})}}/>:<input className="control" value={profile[k]} onChange={e=>setProfile({...profile,[k]:e.target.value})}/>}</Field>)}</Section><Section title="Системные инструкции"><textarea className="control" rows={8} value={profile.prompt} onChange={e=>setProfile({...profile,prompt:e.target.value})}/></Section><Section title="Шаблон"><textarea className="control" rows={6} value={profile.template} onChange={e=>setProfile({...profile,template:e.target.value})}/></Section><Button primary disabled={busy} onClick={()=>void run(async()=>{await call('save_profile',profile);onSaved();setDirty(false);setNotice('Стиль сохранён')})}>Сохранить стиль</Button></>}
 {route==='Настройки'&&settings&&<><Section title="AI и распознавание"><Field label="AI"><Choice label="AI провайдер" value={settings.values.ai_provider} options={[{value:'local',label:'Локальный'},{value:'groq',label:'Groq'}]} onChange={v=>setSettings({...settings,values:{...settings.values,ai_provider:v}})}/></Field><Field label="Пауза речи, с"><input className="control" type="number" min="0.3" max="5" step="0.1" value={settings.values.pause} onChange={e=>setSettings({...settings,values:{...settings.values,pause:e.target.value}})}/></Field><Field label="Ответы"><Choice label="Режим ответа" value={settings.values.response_mode} options={['Авто','По клавишам'].map(v=>({value:v,label:v}))} onChange={v=>setSettings({...settings,values:{...settings.values,response_mode:v}})}/></Field><Field label="Поиск по смыслу"><input type="checkbox" checked={settings.values.enhanced_retrieval==='1'} onChange={e=>setSettings({...settings,values:{...settings.values,enhanced_retrieval:e.target.checked?'1':'0'}})}/></Field><Field label="Ключ Groq" hint={settings.has_key?'Ключ сохранён; пустое поле сохраняет прежний ключ.':'Для локального режима ключ не нужен.'}><input className="control" type="password" autoComplete="off" value={key} onChange={e=>setKey(e.target.value)}/></Field><Field label="Удалить ключ"><input type="checkbox" checked={clearKey} onChange={e=>setClearKey(e.target.checked)}/></Field>
 <Field label="Устройство по умолчанию"><Choice label="Устройство в настройках" value={settings.values.audio_device} options={devices.map(d=>({value:d.id,label:d.label}))} onChange={v=>setSettings({...settings,values:{...settings.values,audio_device:v}})}/></Field>
 {([['auto_scroll','Следить за ответом'],['hotkeys_enabled','Горячие клавиши интервью'],['screen_hotkey','Ctrl+Alt+Space: снимок'],['hide_capture','Исключать окно из захвата'],['show_taskbar','Показывать на панели задач'],['always_on_top','Поверх других окон']] as const).map(([name,label])=><Field key={name} label={label}><input type="checkbox" checked={settings.values[name]==='1'} onChange={e=>setSettings({...settings,values:{...settings.values,[name]:e.target.checked?'1':'0'}})}/></Field>)}
 <Field label="Непрозрачность окна"><input className="control" aria-label="Непрозрачность" type="number" min="0.35" max="1" step="0.05" value={settings.values.session_opacity} onChange={e=>setSettings({...settings,values:{...settings.values,session_opacity:e.target.value}})}/></Field>
 <p>{settings.ocr}</p><p>Vision: {settings.vision}</p>
 <Button primary disabled={busy} onClick={()=>void run(async()=>{setSettings(await api<Settings>('save_settings',{...settings.values,key,clear_key:clearKey}));setKey('');setClearKey(false);setDirty(false);setNotice('Настройки сохранены')})}>Сохранить настройки</Button></Section><p>Снимки: Ctrl+Alt+Space на странице интервью. OCR работает локально; облачный Vision требует подтверждения для каждого снимка.</p><p>Ctrl+Shift+Space — ответ; Ctrl+Shift+R — повторное распознавание; Ctrl+Shift+Enter — ответ на реплику. Провайдер интервью и чата определяется режимом активного профиля.</p><Section title="Каталоги приложения">{Object.entries(settings.paths).map(([name,path])=><p key={name}>{name}: {path}</p>)}</Section></>}
 {route==='Инструменты'&&<><Section title="Локальные модели"><Button disabled={busy||indexJob?.phase==='running'} onClick={()=>void run(async()=>setModels(await api<Record<string,boolean>>('check_models')))}>{busy?'Проверяю…':'Проверить модели'}</Button>{models&&Object.entries(models).map(([name,ready])=><p key={name}>{name}: {ready?'готова':'недоступна'}</p>)}</Section><Section title="Обслуживание">
 <div className="maintenance-action"><div><h3>Поисковый индекс</h3><p>Обновите поиск по смыслу после изменения материалов.</p></div>
 <Button disabled={busy||indexJob?.phase==='running'} onClick={()=>void run(async()=>setIndexJob(await api<IndexJob>('reindex')))}>Обновить поисковый индекс</Button></div>
 {indexJob?.phase==='running'&&<p role="status">Обновляю поисковый индекс…</p>}
 {indexJob?.phase==='done'&&<p role="status">Индекс обновлён: {indexJob.documents} материалов</p>}
 {indexJob?.phase==='error'&&<p role="alert">{indexJob.error}</p>}
 <nav className="maintenance-folders" aria-label="Рабочие каталоги"><p>Открыть папку</p><div className="folder-actions">{['data','logs','models','docs'].map((name,i)=><Button key={name} disabled={busy} onClick={()=>void run(async()=>{await api('open_folder',{name})})}>{['Данные','Логи','Модели','Документация'][i]}</Button>)}</div></nav>
 </Section><Section title="Резервная копия"><Button disabled={busy||indexJob?.phase==='running'} onClick={()=>void run(async()=>{const v=await api<{file:string}>('backup');setNotice(`Создана копия: ${v.file}`)})}>Создать резервную копию SQLite</Button></Section></>}
 {confirm&&<Modal title={confirm==='document'?'Удалить материал?':'Удалить пустую папку?'} onClose={()=>setConfirm(null)}><p>Будет создана резервная копия. Импортированные оригиналы сохраняются.</p><Button disabled={busy} onClick={()=>setConfirm(null)}>Отмена</Button><Button primary disabled={busy} onClick={()=>void run(async()=>{await api(confirm==='document'?'delete_document':'delete_folder',{id:confirm==='document'?material.id:material.folder,confirmed:true});setConfirm(null);setMaterial({...material,id:null,title:'',body:''});onSaved();setNotice('Удалено')})}>Подтвердить удаление</Button></Modal>}
 {discard&&<Modal title="Несохранённые изменения" onClose={()=>setDiscard(null)}><p>Открыть другой материал без сохранения?</p><Button onClick={()=>setDiscard(null)}>Продолжить редактирование</Button><Button primary onClick={()=>{discard();setDiscard(null)}}>Не сохранять</Button></Modal>}
 </div></div>;
}
