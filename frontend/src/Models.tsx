import {useEffect,useState} from 'react';
import {Button,Modal} from './components';
import {PageHeader,Section,Field} from './forms';
import {Choice} from './Choice';
import {call} from './api';

type Job={phase:string;completed:number;total:number;speed:number;error:string;message:string};
type Model={id:string;role:string;name:string;format:string;description:string;version:string;source:string;
 license:string;ram_gib:number;size:number;installed:boolean;active:boolean;compatible:boolean;verified?:boolean;warning:string;job:Partial<Job>};
export type ModelState={models:Model[];directory:string;external:boolean;first_run:boolean;config_error:string;busy:boolean;
 cloud_model:string;hardware:{ram_total:number;ram_available:number;free_disk:number;cpu_count:number;gpu:{name:string;total_mib:number;free_mib:number}[]};
 service:{available:boolean;running:boolean;detail:string}};
export const modelApi=<T,>(action:string,payload:object={})=>call<T>('models',action,payload);
const bytes=(n:number)=>n>=1024**3?`${(n/1024**3).toFixed(2)} GiB`:`${(n/1024**2).toFixed(1)} MiB`;
const roles:Record<string,string>={stt:'Распознавание речи',embedding:'Семантический поиск',reranker:'Улучшение поиска',llm:'Генерация ответов',vision:'Дополнительные AI-возможности'};
const phases:Record<string,string>={queued:'В очереди',downloading:'Загрузка',verifying:'Проверка SHA-256',paused:'Приостановлено',cancelled:'Отменено',error:'Ошибка',done:'Готово'};

export function ModelsPage(){
 const [state,setState]=useState<ModelState|null>(null),[error,setError]=useState(''),[pending,setPending]=useState(false);
 const [selected,setSelected]=useState<string[]>([]),[remove,setRemove]=useState<Model|null>(null);
 const [cloud,setCloud]=useState<{ok:boolean;message:string;models:string[]}|null>(null);
 const run=async(action:string,payload:object={})=>{
  setPending(true);setError('');
  try{setState(await modelApi<ModelState>(action,payload))}
  catch(e){setError(e instanceof Error?e.message:String(e))}
  finally{setPending(false)}
 };
 useEffect(()=>{
  let stopped=false,timer:ReturnType<typeof setTimeout>;
  const poll=async()=>{
   try{const value=await modelApi<ModelState>('status');if(!stopped)setState(value)}
   catch(e){if(!stopped)setError(String(e))}
   finally{if(!stopped)timer=setTimeout(poll,1000)}
  };
  void poll();
  return()=>{stopped=true;clearTimeout(timer)};
 },[]);
 const chosen=state?.models.filter(m=>selected.includes(m.id))??[];
 return <div className="screen interview-screen">
  <PageHeader title="Модели" description="Компоненты для локальной работы Voxen"/>
  <div style={{padding:'0 28px 24px'}}>
   {error&&<p role="alert">{error}</p>}
   {!state?<p role="status">Определяю установленные компоненты…</p>:<>
    {state.config_error&&<p role="alert">{state.config_error}</p>}
    {state.first_run&&<Section title="Первичная настройка">
     <p>Выберите компоненты для нужных функций. Профили, материалы и облачные режимы доступны до установки локальных моделей.</p>
     <Button disabled={pending} onClick={()=>void run('skip_setup')}>Пропустить установку</Button>
    </Section>}
    <Section title="Хранение">
     <p>{state.directory}</p>
     {state.external&&<p>Внешний каталог сохраняется абсолютным путём. При переносе на другой компьютер его нужно выбрать заново.</p>}
     <Button disabled={pending||state.busy} onClick={()=>void run('directory')}>Выбрать каталог моделей</Button>
     <p>Свободно {bytes(state.hardware.free_disk)} · RAM {bytes(state.hardware.ram_available)} из {bytes(state.hardware.ram_total)} · CPU {state.hardware.cpu_count}</p>
     {state.hardware.gpu.length?state.hardware.gpu.map(g=><p key={g.name}>{g.name} · VRAM {g.free_mib} / {g.total_mib} MiB</p>):<p>VRAM не определена. Поддерживается CPU, доступность ускорения проверяет runtime.</p>}
     <p>{state.service.detail} {state.service.running?'Сервис запущен.':''}</p>
    </Section>
    <div className="session-controls">
     <Button primary disabled={pending||state.busy||!chosen.length} onClick={()=>void run('download',{ids:selected})}>Скачать выбранные · {bytes(chosen.reduce((sum,m)=>sum+m.size,0))}</Button>
     {state.busy&&<>
      <Button disabled={pending} onClick={()=>void run('pause')}>Приостановить</Button>
      <Button disabled={pending} onClick={()=>void run('cancel')}>Отменить загрузку</Button>
     </>}
    </div>
    {state.models.map(m=><Section key={m.id} title={m.name} description={roles[m.role]}>
     <label><input type="checkbox" aria-label={`Выбрать ${m.name}`} checked={selected.includes(m.id)} disabled={state.busy}
      onChange={e=>setSelected(prev=>e.target.checked?[...prev,m.id]:prev.filter(id=>id!==m.id))}/> {m.description}</label>
     <p>{m.version} · {m.format} · {bytes(m.size)} · {m.license}</p>
     <p>Рекомендуется RAM от {m.ram_gib} GiB. CPU поддерживается. GPU ускоряет обработку, требования зависят от контекста и runtime.</p>
     <p>{m.compatible?'Формат поддерживается, RAM соответствует рекомендации.':'Проверьте требования перед запуском.'}</p>
     {m.warning&&<p role="status">{m.warning}</p>}
     <p style={{overflowWrap:'anywhere'}}>Источник · {m.source}</p>
     <p>{m.installed?'Установлена':'Не установлена'}{m.active?' · Выбрана для '+roles[m.role].toLowerCase():''}
      {m.verified===true?' · SHA-256 подтверждён':m.verified===false?' · Требуется восстановление файлов':''}</p>
     {m.job.phase&&<p role={m.job.phase==='error'?'alert':'status'}>{phases[m.job.phase]} {m.job.error||m.job.message}</p>}
     {m.job.phase==='downloading'&&<>
      <progress aria-label={`Загрузка ${m.name}`} max={m.job.total||m.size} value={m.job.completed||0} style={{width:'100%',accentColor:'#dedede'}}/>
      <p>{bytes(m.job.completed||0)} / {bytes(m.job.total||m.size)} · {bytes(m.job.speed||0)}/с</p>
     </>}
     <div className="session-controls">
      <Button disabled={pending||state.busy} onClick={()=>void run('download',{ids:[m.id]})}>
       {m.job.phase==='paused'?'Продолжить':m.job.phase==='error'?'Повторить попытку':m.installed?'Восстановить / проверить файлы':'Скачать'}
      </Button>
      <Button disabled={pending||state.busy||!m.installed} onClick={()=>void run('verify',{ids:[m.id]})}>Проверить целостность</Button>
      <Button disabled={pending||state.busy||(!m.installed&&!m.active)} onClick={()=>void run('choose',{id:m.id,active:!m.active})}>{m.active?'Отключить':'Сделать активной'}</Button>
      <Button disabled={pending||state.busy||!m.installed||m.active} onClick={()=>setRemove(m)}>Удалить модель</Button>
     </div>
    </Section>)}
    <Section title="Облачный AI · Groq">
     <p>Ключ и провайдер задаются в Настройках. Режим профиля определяет распознавание речи. Выбор ниже задаёт модель ответов для облачных профилей.</p>
     <Field label="Модель ответов"><Choice label="Облачная модель" value={state.cloud_model} disabled={pending||state.busy}
      options={[{value:'profile',label:'По режиму профиля'},{value:'qwen/qwen3.6-27b',label:'Qwen 3.6 27B'},{value:'openai/gpt-oss-120b',label:'GPT OSS 120B'}]}
      onChange={model=>void run('cloud_model',{model})}/></Field>
     <Button disabled={pending} onClick={()=>{setPending(true);void modelApi<typeof cloud>('cloud_check').then(setCloud).catch(e=>setError(String(e))).finally(()=>setPending(false))}}>Проверить доступность API</Button>
     {cloud&&<p role={cloud.ok?'status':'alert'}>{cloud.message} {cloud.models.join(', ')}</p>}
    </Section>
   </>}
   {remove&&<Modal title="Удалить модель?" onClose={()=>setRemove(null)}>
    <p>{remove.name}. Для дальнейшей локальной работы её потребуется загрузить снова. Файлы, используемые другими моделями, сохраняются.</p>
    <Button disabled={pending} onClick={()=>setRemove(null)}>Отмена</Button>
    <Button primary disabled={pending} onClick={()=>{void run('remove',{id:remove.id,confirmed:true}).then(()=>setRemove(null))}}>Удалить</Button>
   </Modal>}
  </div>
 </div>;
}
