export type Profile={id:number|null;name:string;role:string;company:string;notes:string;primary:number[];shared:number[];folder:number;model:string;prompt:string;terms:string[];language:string;length:string;points:string;template:string};
export type Material={id:number;name:string;category:string;folder:number;characters:number};
export type Snapshot={profiles:Profile[];active_id:number;materials:Material[];folders:{id:number;name:string}[];defaults:{prompt:string;template:string};saved_id?:number};
export type Document={id:number;name:string;category:string;body:string};
export type Answer={id:number;question:string;answer:string;state:string};
export type InterviewState={revision:number;phase:'idle'|'starting'|'listening'|'stopping'|'finished';session_id:string;started:number;ended:number;source:string;profile:string;status:string;speech_status:string;mode:string;busy:boolean;active_answer:number|null;manual_count:number;answers:Answer[];transcript:string[];errors:string[]};
export type StateReply=InterviewState|{revision:number;unchanged:true};
export type InterviewSetup={scenarios:string[];devices:{id:string;label:string}[];device_error:string;scenario:string;response_mode:string;device:string;auto_scroll:boolean;unavailable:string[]};
export type Readiness={ready:boolean;fallback:boolean;components:{id:string;label:string;ready:boolean;detail:string}[]};
export type SessionHistory={id:string;started:string;ended:string|null;device:string;answers:number};
export type ScreenState={phase:'ready'|'opening'|'selecting'|'selected'|'processing'|'done'|'error'|'cancelled';region:[number,number,number,number]|null;token:string|null;message:string;result:string;error:string;protection:{supported:boolean;enabled:boolean;detail:string};hotkey:boolean;hotkey_error:string;virtual_screen:[number,number,number,number];vision_cloud:boolean};
export const screenApi={
 state:()=>call<ScreenState>('get_screen_state'),
 select:()=>call<ScreenState>('select_screen_region'),
 cancel:()=>call<ScreenState>('cancel_screen_capture'),
 confirm:(token:string,operation:'ocr'|'vision',allowCloud:boolean)=>call<ScreenState>('confirm_screen_capture',token,operation,allowCloud),
 hotkey:(enabled:boolean)=>call<ScreenState>(enabled?'register_screen_hotkey':'unregister_screen_hotkey'),
 window:(action:'minimize'|'restore'|'show'|'hide')=>call<ScreenState>('window_action',action),
};
export const interviewApi={
 setup:()=>call<InterviewSetup>('get_interview_setup'),
 check:(profileId:number)=>call<Readiness>('check_interview_ready',profileId),
 start:(params:{profile_id:number;scenario:string;device:string;mode:string})=>call<InterviewState>('start_interview',params),
 state:(revision=-1)=>call<StateReply>('get_interview_state',revision),
 finish:()=>call<InterviewState>('finish_interview'),
 action:(action:'answer'|'stop_answer'|'rescue'|'force')=>call<InterviewState>('interview_action',action),
 visible:(id:number)=>call<void>('acknowledge_answer_visible',id),
 history:()=>call<SessionHistory[]>('list_interview_history'),
 answers:(id:string)=>call<Answer[]>('get_interview_history',id),
};
type Reply<T>={ok:true;data:T}|{ok:false;error:string};
declare global {interface Window{pywebview?:{api:Record<string,(...args:unknown[])=>Promise<Reply<unknown>>>}}}
export async function call<T>(method:string,...args:unknown[]):Promise<T>{
 const api=window.pywebview?.api;
 if(!api?.[method])throw new Error('Python API недоступен. Откройте desktop-версию Voxen.');
 const result=await api[method](...args) as Reply<T>;
 if(!result.ok)throw new Error(result.error);
 return result.data;
}
export function blank(data:Snapshot):Profile{return {id:null,name:'',role:'',company:'',notes:'',primary:[],shared:[],folder:data.folders[0].id,model:'accurate',prompt:data.defaults.prompt,terms:[],language:'Русский',length:'Обычно',points:'По необходимости',template:data.defaults.template}}
