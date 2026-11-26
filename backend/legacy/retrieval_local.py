"""Optional local semantic retrieval layered over Voxen's existing lexical fallback."""
import hashlib
import atexit
import http.client
import json
import logging
import re
import sqlite3
import subprocess
import threading
import time
import urllib.request
import urllib.error
from collections import OrderedDict
from contextlib import contextmanager
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

EMBED_MODEL='qwen3-embedding:0.6b'
RERANK_MODEL='hf.co/ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF:Q8_0'
QUERY_INSTRUCTION=('Given a professional interview question, retrieve passages that directly answer it. '
                   'Prefer verified candidate experience for experience questions and prepared Q&A for theory.')
_query_cache=OrderedDict(); _cache_lock=threading.RLock(); _index_lock=threading.RLock()
_scheduled=set(); _schedule_lock=threading.RLock()
_reranker_process=None; _reranker_lock=threading.RLock(); RERANK_URL='http://127.0.0.1:11440'
_speculative={}; _speculative_lock=threading.RLock(); _last_results={}; _speculative_stats={'attempts':0,'reused':0}
_PREFETCH_STOP={'а','и','но','вот','ну','ээ','эм','так','про','просто','пожалуйста'}
_LEXICAL_STOP={'что','такое','такая','такой','как','какой','какие','зачем','почему','для','чего','расскажите',
               'объясните','опишите','можно','ли','нужно','про','это','этот','эта','эти','и','или','в','на','с','по','от'}


def _stop_reranker():
    global _reranker_process
    process=_reranker_process
    if process and process.poll() is None:
        try:process.terminate(); process.wait(timeout=2)
        except Exception:
            try:process.kill()
            except Exception:pass
    _reranker_process=None


atexit.register(_stop_reranker)


def _request(endpoint,body=None,timeout=120):
    import core
    return core.request(endpoint,body,timeout)


def installed_models():
    try:
        with _request('/api/tags',timeout=3) as response:
            return {row.get('name','') for row in json.load(response).get('models',[])}
    except Exception:return set()


def _matches(models,target):
    def normalized(value):
        return value.lower().replace(':latest','').replace('https://','').rstrip('/')
    wanted=normalized(target)
    return any(normalized(name)==wanted or normalized(name).endswith('/'+wanted.split('/',1)[-1]) for name in models)


def embedding_ready():return _matches(installed_models(),EMBED_MODEL)
def reranker_ready():return _matches(installed_models(),RERANK_MODEL)


def pull_models(progress=lambda label,value:None):
    import core
    core.ensure_server()
    for model,label in ((EMBED_MODEL,'Qwen3 Embedding 0.6B'),(RERANK_MODEL,'Qwen3 Reranker 0.6B')):
        if _matches(installed_models(),model):
            progress(label,1.0); continue
        with _request('/api/pull',{'model':model,'stream':True},1800) as response:
            for line in response:
                data=json.loads(line)
                if data.get('error'):raise RuntimeError(data['error'])
                total,done=data.get('total',0),data.get('completed',0)
                if total:progress(label,done/total)


@contextmanager
def _connect(store):
    path=Path(store.path).parent/'retrieval.sqlite3'
    db=sqlite3.connect(path,timeout=30)
    db.row_factory=sqlite3.Row
    try:
        db.executescript('''CREATE TABLE IF NOT EXISTS chunks (
            document_id INTEGER NOT NULL, chunk_id INTEGER NOT NULL, model TEXT NOT NULL,
            content_hash TEXT NOT NULL, text TEXT NOT NULL, metadata TEXT NOT NULL, embedding BLOB NOT NULL,
            PRIMARY KEY(document_id,chunk_id,model));
            CREATE INDEX IF NOT EXISTS chunks_document ON chunks(document_id);''')
        yield db
        db.commit()
    finally:db.close()


def invalidate_document(store,document_id):
    try:
        with _connect(store) as db:db.execute('DELETE FROM chunks WHERE document_id=?',(int(document_id),))
    except Exception:pass


def schedule_sync(store):
    """Coalesce document edits into one non-blocking index refresh when enabled."""
    if store.get('enhanced_retrieval','0')!='1':return
    if not embedding_ready():
        try:
            with store.connect() as db:db.execute("UPDATE documents SET index_status='waiting' WHERE index_status='pending'")
        except Exception:pass
        return
    key=str(Path(store.path).resolve())
    with _schedule_lock:
        if key in _scheduled:return
        _scheduled.add(key)
    def run():
        try:
            time.sleep(.08)
            sync_index(store)
        except Exception as error:
            try:
                store.set('last_retrieval_error',str(error))
                with store.connect() as db:db.execute("UPDATE documents SET index_status='error' WHERE index_status='pending'")
            except Exception:pass
        finally:
            with _schedule_lock:_scheduled.discard(key)
    threading.Thread(target=run,name='voxen-retrieval-index',daemon=True).start()


def _qa_chunks(body):
    starts=[m.start() for m in re.finditer(
        r'(?im)^\s*(?:(?:\d+[.)]\s*)?(?:вопрос|question)\s*[:—-]|\d+[.)]\s+[^\r\n?]{3,}\?)',body)]
    if not starts:return []
    starts.append(len(body)); result=[]
    for index in range(len(starts)-1):
        value=body[starts[index]:starts[index+1]].strip()
        if value:result.append(value)
    return result


def document_chunks(doc):
    body=str(doc.get('body','')).strip()
    units=_qa_chunks(body) if doc.get('category') in ('Вопросы и ответы','Технический банк','HR-банк') else []
    if not units:
        units=[body[start:start+1250].strip() for start in range(0,len(body),1000)]
    chunks=[]
    for unit in units:
        if len(unit)<=1800:chunks.append(unit)
        else:chunks.extend(unit[start:start+1250].strip() for start in range(0,len(unit),1000))
    return [value for value in chunks if value]


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError('Обновление индекса отменено.')


def _embedding_response(payload, cancel):
    import core

    for attempt in range(3):
        _check_cancel(cancel)
        try:
            # If the owned server exited, the next attempt starts it again.
            core.ensure_server()
            with _request('/api/embed', payload, timeout=45) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            error.close()
            if error.code not in (408, 429, 502, 503, 504):
                raise ValueError(f'Модель Embedding отклонила запрос (HTTP {error.code}). Проверьте локальную модель.') from error
            cause = error
        except (urllib.error.URLError, ConnectionError, TimeoutError, http.client.IncompleteRead) as error:
            cause = error
        except (OSError, RuntimeError) as error:
            # Local startup failed or exited before serving the request.
            cause = error
        _check_cancel(cancel)
        logging.warning('Ollama embedding attempt %s/3 failed: %s', attempt + 1, type(cause).__name__)
        if attempt == 2:
            raise ValueError('Локальный Ollama недоступен для Embedding. Индекс не изменён. Повторите попытку и проверьте logs/ollama.log.') from cause
        delay = .4 * (2 ** attempt)
        if cancel is None:
            time.sleep(delay)
        elif cancel.wait(delay):
            _check_cancel(cancel)


def _embed(texts,query=False,cancel=None):
    if not texts:return []
    values=[(f'Instruct: {QUERY_INSTRUCTION}\nQuery: {text}' if query else text) for text in texts]
    data=_embedding_response({'model':EMBED_MODEL,'input':values,'truncate':True,'keep_alive':'15m'},cancel)
    if data.get('error'):raise RuntimeError(data['error'])
    vectors=[]
    for value in data.get('embeddings',[]):
        vector=np.asarray(value,dtype=np.float32); norm=float(np.linalg.norm(vector))
        vectors.append(vector/norm if norm else vector)
    if len(vectors)!=len(texts):raise RuntimeError('Embedding-модель вернула неполный результат.')
    return vectors


def _profile_ids(store,doc):
    result=[]
    for profile in store.profiles():
        config=store.profile_config(profile)
        allowed=({int(value) for value in config.get('primary_material_ids',[])} |
                 {int(value) for value in config.get('shared_material_ids',[])})
        if int(doc.get('id')) in allowed:result.append(profile['id'])
    return result


def sync_index(store,docs=None,*,cancel=None):
    """Embed only missing or changed chunks and discard deleted source rows."""
    requested = None if docs is None else {int(doc['id']) for doc in docs}
    changed=0
    with _index_lock, _connect(store) as db:
        _check_cancel(cancel)
        current = store.all_docs()
        docs = current if requested is None else [doc for doc in current if int(doc['id']) in requested]
        all_ids={int(doc['id']) for doc in current}
        indexed_ids={int(row[0]) for row in db.execute('SELECT DISTINCT document_id FROM chunks')}
        for stale in indexed_ids-all_ids:db.execute('DELETE FROM chunks WHERE document_id=?',(stale,))
        for doc in docs:
            _check_cancel(cancel)
            units=document_chunks(doc)
            hashes=[hashlib.sha256(value.encode('utf-8')).hexdigest() for value in units]
            existing={int(row['chunk_id']):row for row in db.execute(
                'SELECT chunk_id,content_hash,metadata FROM chunks WHERE document_id=? AND model=?',(doc['id'],EMBED_MODEL))}
            missing=[i for i,value in enumerate(hashes) if i not in existing or existing[i]['content_hash']!=value]
            stale=set(existing)-set(range(len(units)))
            for index in stale:db.execute('DELETE FROM chunks WHERE document_id=? AND chunk_id=? AND model=?',(doc['id'],index,EMBED_MODEL))
            base_meta={'profile_ids':_profile_ids(store,doc),'source_type':doc['category'],
                       'source_name':doc['title'],'file_id':doc['id'],'folder_id':doc.get('folder_id')}
            metadata=[json.dumps(dict(base_meta,chunk_id=i,content_hash=value),ensure_ascii=False)
                      for i,value in enumerate(hashes)]
            for index in set(range(len(units)))-set(missing):
                if metadata[index]!=existing[index]['metadata']:
                    db.execute('UPDATE chunks SET metadata=? WHERE document_id=? AND chunk_id=? AND model=?',
                               (metadata[index],doc['id'],index,EMBED_MODEL))
            for offset in range(0,len(missing),8):
                _check_cancel(cancel)
                indexes=missing[offset:offset+8]
                texts=[units[i] for i in indexes]
                vectors=_embed(texts) if cancel is None else _embed(texts,cancel=cancel)
                for index,vector in zip(indexes,vectors):
                    db.execute('INSERT OR REPLACE INTO chunks VALUES (?,?,?,?,?,?,?)',
                               (doc['id'],index,EMBED_MODEL,hashes[index],units[index],
                                metadata[index],vector.tobytes()))
                    changed+=1
        _check_cancel(cancel)
        db.commit()
        # The status lives in the main SQLite. Mark ready only after a complete
        # index commit and only if an edit did not change this document meanwhile.
        with store.connect() as documents:
            documents.executemany(
                'UPDATE documents SET index_status=?, updated_at=CASE WHEN updated_at="" THEN ? ELSE updated_at END'
                ' WHERE id=? AND body=? AND title=? AND category=? AND folder_id IS ?',
                [('ready',time.strftime('%Y-%m-%d %H:%M:%S'),doc['id'],doc['body'],doc['title'],
                  doc['category'],doc.get('folder_id')) for doc in docs])
    return changed


def _query_vector(query):
    key=hashlib.sha256(query.encode('utf-8')).hexdigest()
    with _cache_lock:
        if key in _query_cache:
            vector=_query_cache.pop(key); _query_cache[key]=vector; return vector,True
    vector=_embed([query],query=True)[0]
    with _cache_lock:
        _query_cache[key]=vector
        while len(_query_cache)>64:_query_cache.popitem(last=False)
    return vector,False


def _priority(category,intent):
    maps={
        'EXPERIENCE':{'Опыт работы':.12,'Резюме':.09,'Вопросы и ответы':.035,'Технический банк':.035,'HR-банк':.035,'Вакансия':.015},
        'THEORY':{'Вопросы и ответы':.12,'Технический банк':.12,'HR-банк':.08,'Другие заметки':.05,'Другие материалы':.05,'Опыт работы':.015},
        'VACANCY':{'Вакансия':.14,'Резюме':.09,'Опыт работы':.06},
    }
    return maps.get(intent,{}).get(category,0)


def _lexical_key(word):
    """Tiny language-agnostic-to-domain Russian ending normalizer; no profession vocabulary."""
    if not re.search(r'[а-яё]',word) or len(word)<6:return word
    for suffix in ('иями','иям','иях','иям','ями','ами','ого','ему','ому','ией','ия','ие','ии','ию','ием','иям','иях',
                   'ый','ий','ая','яя','ое','ее','ам','ям','ах','ях','ов','ев','ом','ем','ами','ями','ами','а','я','ы','и','у','ю','е','о'):
        if word.endswith(suffix) and len(word)-len(suffix)>=4:return word[:-len(suffix)]
    return word


def _lexical_words(text):
    return [_lexical_key(word) for word in re.findall(r'[a-zа-яё0-9]+|c#|c\+\+',str(text or '').lower())
            if len(word)>1 and word not in _LEXICAL_STOP]


def _question_headers(text):
    values=[]
    pattern=(r'(?im)^\s*(?:(?:\d+[.)]\s*)?(?:вопрос|question)\s*[:—-]\s*([^\n\r]+)|'
             r'\d+[.)]\s+([^\r\n?]{3,}\?))')
    for match in re.finditer(pattern,str(text or '')):
        value=(match.group(1) or match.group(2) or '').strip()
        if value:values.append(value)
    return values


def _lexical_score(query,text):
    """Small deterministic boost for exact/alias Q&A matches."""
    query_words=_lexical_words(query); query_set=set(query_words)
    if not query_set:return 0.0
    candidates=_question_headers(text) or [str(text or '')[:500]]
    best=0.0
    for candidate in candidates:
        words=_lexical_words(candidate); values=set(words)
        if not values:continue
        overlap=len(query_set&values); coverage=overlap/max(1,len(query_set)); precision=overlap/max(1,len(values))
        score=.65*coverage+.35*precision
        if query_words==words:score=1.0
        best=max(best,score)
    return best


def _shared_terms(store,shared_docs):
    """Terms come from material metadata and profiles owning the material, never a hard-coded profession."""
    ids={int(row['id']) for row in shared_docs}; terms=[]
    for row in shared_docs:
        raw=row.get('terms','')
        if isinstance(raw,str):terms.extend(re.split(r'[,;\n]+',raw))
        elif isinstance(raw,(list,tuple)):terms.extend(raw)
    if hasattr(store,'profiles'):
        for profile in store.profiles():
            config=store.profile_config(profile) or {}
            owned={int(value) for value in (config.get('primary_material_ids') or config.get('selected_material_ids') or [])}
            if ids&owned:terms.extend(config.get('stt_terms') or [])
    clean=[]; seen=set()
    for value in terms:
        normalized=' '.join(_lexical_words(value))
        if normalized and normalized not in seen:seen.add(normalized); clean.append(normalized)
    return clean


def shared_domain_match(store,query,shared_docs):
    """Detect an explicitly configured fallback domain from profile/material terms and Q&A wording."""
    normalized=' '.join(_lexical_words(query)); padded=' '+normalized+' '
    term=next((value for value in _shared_terms(store,shared_docs) if ' '+value+' ' in padded), '')
    lexical=max((_lexical_score(query,row.get('body','')) for row in shared_docs),default=0.0)
    return bool(term or lexical>=.72),term,lexical


def lexical_fallback_docs(store,primary_docs,shared_docs,query,intent='GENERAL'):
    """Safe degraded path: shared theory only on an explicit domain/lexical signal."""
    if intent=='EXPERIENCE':
        return [row for row in primary_docs if row.get('category') in ('Опыт работы','Резюме')]
    if not shared_docs:return list(primary_docs)
    matched,_,_=shared_domain_match(store,query,shared_docs)
    return list(primary_docs)+(list(shared_docs) if matched else [])


def _reranker_blob():
    import core
    from backend.model_paths import directory
    base = directory()
    manifest=base/'ollama'/'manifests'/'hf.co'/'ggml-org'/'Qwen3-Reranker-0.6B-Q8_0-GGUF'/'Q8_0'
    data=json.loads(manifest.read_text(encoding='utf-8'))
    digest=data['layers'][0]['digest'].split(':',1)[1]
    return base/'ollama'/'blobs'/('sha256-'+digest)


def _reranker_http(path,body=None,timeout=3):
    payload=None if body is None else json.dumps(body,ensure_ascii=False).encode('utf-8')
    req=urllib.request.Request(RERANK_URL+path,payload,{'Content-Type':'application/json'})
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=timeout)


def ensure_reranker_server():
    """Start the bundled llama.cpp rank endpoint lazily; no extra runtime is installed."""
    global _reranker_process
    try:
        with _reranker_http('/health',timeout=.6) as response:
            if json.load(response).get('status')=='ok':return
    except Exception:pass
    with _reranker_lock:
        try:
            with _reranker_http('/health',timeout=.6) as response:
                if json.load(response).get('status')=='ok':return
        except Exception:pass
        import core
        server=core.ASSET_ROOT/'runtime'/'ollama'/'lib'/'ollama'/'llama-server.exe'; model=_reranker_blob()
        if not server.exists() or not model.exists():raise RuntimeError('Локальный runtime Reranker не найден.')
        logs=core.ROOT/'logs'; logs.mkdir(exist_ok=True)
        log=(logs/'reranker.log').open('ab')
        _reranker_process=subprocess.Popen([str(server),'-m',str(model),'--reranking','--host','127.0.0.1',
            '--port',RERANK_URL.rsplit(':',1)[1],'--ctx-size','1024','--gpu-layers','0','--threads','4','--sleep-idle-seconds','600','--no-webui'],
            stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        from backend.processes import own
        own(_reranker_process)
        log.close()
        for _ in range(80):
            if _reranker_process.poll() is not None:break
            time.sleep(.1)
            try:
                with _reranker_http('/health',timeout=.5) as response:
                    if json.load(response).get('status')=='ok':return
            except Exception:pass
        raise RuntimeError('Qwen3 Reranker не запустился. Подробности: logs/reranker.log.')


def _reranker_scores(query,texts):
    ensure_reranker_server()
    compact=query if len(query)<=1600 else query[:900]+'\n…\n'+query[-650:]
    with _reranker_http('/reranking',{'query':compact,'documents':[text[:1400] for text in texts]},180) as response:
        data=json.load(response)
    scores=[0.0]*len(texts)
    for row in data.get('results',[]):scores[int(row['index'])]=float(row.get('relevance_score',row.get('score',0)))
    if not any(scores) and texts:raise RuntimeError('Reranker не вернул оценки.')
    return scores


def _deduplicate(rows,threshold):
    chosen=[]
    for row in rows:
        vector=row['vector']
        if any(float(np.dot(vector,old['vector']))>=threshold for old in chosen):continue
        chosen.append(row)
    return chosen


def _profile_key(store):
    profile=store.active_profile() if hasattr(store,'active_profile') else None
    return (str(getattr(store,'path','')),int(profile['id']) if profile else 0)


def _query_words(text):
    return [word for word in re.findall(r'[\w+#]+',str(text or '').lower(),re.UNICODE)
            if len(word)>1 and word not in _PREFETCH_STOP]


def should_speculate(query,previous_query=''):
    """Cheap trigger: useful topic text which changed enough to justify one prefetch."""
    words=_query_words(query); raw=re.findall(r'[\w+#]+',str(query or '').lower(),re.UNICODE)
    if len(words)<2 or len(raw)<3:return False
    previous=_query_words(previous_query)
    if not previous:return True
    added=len(set(words)-set(previous)); ratio=SequenceMatcher(None,' '.join(previous),' '.join(words)).ratio()
    return added>=2 or ratio<.78


def speculative_queries_match(partial,final):
    """Conservative lexical reuse check; no extra LLM request is needed."""
    left=' '.join(_query_words(partial)); right=' '.join(_query_words(final))
    if not left or not right:return False
    left_words=left.split(); right_words=right.split()
    if left==right:return True
    if right.startswith(left+' ') and len(right_words)-len(left_words)<=3:return True
    ratio=SequenceMatcher(None,left,right).ratio()
    coverage=len(set(left_words)&set(right_words))/max(1,len(set(left_words)))
    return ratio>=.84 and coverage>=.85 and len(right_words)-len(left_words)<=3


def _write_speculative_log(store,row):
    try:
        folder=Path(store.path).parent
        folder.mkdir(parents=True,exist_ok=True)
        with (folder/'speculative-retrieval.log').open('a',encoding='utf-8') as output:
            output.write(json.dumps(row,ensure_ascii=False)+'\n')
    except Exception:pass


def _record_speculative_outcome(store,reused):
    with _speculative_lock:
        _speculative_stats['attempts']+=1; _speculative_stats['reused']+=int(bool(reused))


def speculative_stats():
    with _speculative_lock:
        total=_speculative_stats['attempts']; hits=_speculative_stats['reused']
        return {'attempts':total,'reused':hits,'reuse_rate':round(hits/total,4) if total else 0.0}


def start_speculative(store,docs,query,utterance_id,intent='GENERAL',now=None,asynchronous=True):
    """Prefetch through the existing retrieval engine. It never calls answer generation."""
    if not utterance_id or not should_speculate(query):return False
    timestamp=float(now if now is not None else time.monotonic()); key=(_profile_key(store),str(utterance_id))
    with _speculative_lock:
        previous=_speculative.get(key)
        if previous and timestamp-float(previous.get('started_monotonic',0))<.45:return False
        if previous and not should_speculate(query,previous.get('partial_query','')):return False
        entry={'utterance_id':str(utterance_id),'partial_transcript':str(query),'partial_query':str(query),'speculative_query':str(query),
               'partial_query_hash':hashlib.sha256(str(query).encode('utf-8')).hexdigest(),
               'started_monotonic':timestamp,'speculative_started_at':time.time(),
               'status':'running','profile_key':_profile_key(store)}
        _speculative[key]=entry
    def work():
        try:
            # Speculation stays cheap: reranking remains a final-query decision.
            shared=store.shared_docs() if hasattr(store,'shared_docs') else []
            context,sources,meta=retrieve(store,list(docs),query,10500,intent,force_mode='embedding',
                                          record_last=False,shared_docs=shared)
            with _speculative_lock:
                current=_speculative.get(key)
                if current is not entry:return
                entry.update(status='ready',context=context,sources=sources,meta=meta,
                             speculative_finished_at=time.time(),finished_monotonic=time.monotonic(),
                             speculative_top_ids=meta.get('selected_chunk_ids',[]),
                             speculative_scores=meta.get('selected_scores',[]))
        except Exception as error:
            with _speculative_lock:
                if _speculative.get(key) is entry:
                    entry.update(status='error',error=str(error),speculative_finished_at=time.time(),
                                 finished_monotonic=time.monotonic())
    if asynchronous:threading.Thread(target=work,name='VoxenSpeculativeRetrieval',daemon=True).start()
    else:work()
    return True


def consume_speculative(store,final_query,utterance_id,utterance_ended_at=0):
    key=(_profile_key(store),str(utterance_id)); now=time.monotonic()
    with _speculative_lock:entry=_speculative.pop(key,None)
    if not entry:return None
    meta=entry.get('meta') or {}
    quality_ready=bool(meta.get('embedding_confident')) or not reranker_ready()
    reused=(entry.get('status')=='ready' and quality_ready and
            speculative_queries_match(entry.get('partial_query',''),final_query))
    reason='' if reused else ('not_finished' if entry.get('status')=='running' else
                              'retrieval_error' if entry.get('status')=='error' else
                              'reranker_required' if not quality_ready else 'final_query_changed')
    saved=0.0
    if reused:
        total=float((entry.get('meta') or {}).get('retrieval_total_ms',0) or 0)
        finished=float(entry.get('finished_monotonic',now))
        after_end=max(0.0,(finished-float(utterance_ended_at or finished))*1000)
        saved=max(0.0,total-after_end)
    diagnostic={key:entry.get(key) for key in ('utterance_id','partial_transcript','speculative_query',
                'speculative_started_at','speculative_finished_at','speculative_top_ids','speculative_scores')}
    diagnostic.update(final_transcript=str(final_query),speculative_reused=reused,discard_reason=reason,
                      normal_retrieval_used=not reused,reranker_used=(entry.get('meta') or {}).get('retrieval_mode')=='RERANKED',
                      retrieval_saved_ms=round(saved,2))
    _write_speculative_log(store,diagnostic)
    _record_speculative_outcome(store,reused)
    if not reused:return None
    meta=dict(entry.get('meta') or {}); meta.update(speculative_reused=True,retrieval_saved_ms=round(saved,2))
    context=entry.get('context',''); sources=entry.get('sources',[])
    _last_results[_profile_key(store)]={'query':final_query,'context':context,'sources':sources,
                                        'meta':dict(meta),'time':time.monotonic()}
    return context,sources,meta


def discard_speculative(store,utterance_id,reason='response_not_required'):
    key=(_profile_key(store),str(utterance_id))
    with _speculative_lock:entry=_speculative.pop(key,None)
    if not entry:return False
    row={key:entry.get(key) for key in ('utterance_id','partial_transcript','speculative_query',
         'speculative_started_at','speculative_finished_at','speculative_top_ids','speculative_scores')}
    row.update(final_transcript='',speculative_reused=False,discard_reason=reason,
               normal_retrieval_used=False,reranker_used=(entry.get('meta') or {}).get('retrieval_mode')=='RERANKED',
               retrieval_saved_ms=0.0)
    _write_speculative_log(store,row); _record_speculative_outcome(store,False); return True


def previous_followup_result(store,question,resolved_context=''):
    """Reuse the immediately preceding compact evidence for a short resolved follow-up."""
    if not resolved_context or len(_query_words(question))>5:return None
    row=_last_results.get(_profile_key(store))
    if not row or time.monotonic()-row.get('time',0)>180:return None
    previous=set(_query_words(row.get('query',''))); resolved=set(_query_words(resolved_context))
    if not previous or len(previous&resolved)/len(previous)<.22:return None
    meta=dict(row['meta']); meta.update(retrieval_mode='FOLLOWUP_CACHE',retrieval_cache_hit=True,
                                       reranker_skipped=True,retrieval_total_ms=0.0)
    return row['context'],row['sources'],meta


def retrieve(store,docs,query,budget=10500,intent='GENERAL',force_mode=None,record_last=True,shared_docs=None):
    """Return compact semantic context, sources and timings; raise to use lexical fallback."""
    total_started=time.perf_counter(); docs=list(docs); shared_docs=list(shared_docs or [])
    primary_ids={int(doc['id']) for doc in docs}
    shared_ids={int(doc['id']) for doc in shared_docs}-primary_ids
    all_docs=docs+[doc for doc in shared_docs if int(doc['id']) in shared_ids]
    if not embedding_ready():raise RuntimeError('Qwen3 Embedding 0.6B не установлена.')
    index_started=time.perf_counter(); changed=sync_index(store,all_docs)
    vector_started=time.perf_counter(); query_vector,query_hit=_query_vector(query)
    embedding_ms=(time.perf_counter()-vector_started)*1000
    allowed=primary_ids|shared_ids; rows=[]
    search_started=time.perf_counter()
    with _connect(store) as db:
        for row in db.execute('SELECT * FROM chunks WHERE model=?',(EMBED_MODEL,)):
            if int(row['document_id']) not in allowed:continue
            meta=json.loads(row['metadata']); vector=np.frombuffer(row['embedding'],dtype=np.float32)
            semantic=float(np.dot(query_vector,vector)); lexical=_lexical_score(query,row['text'])
            lexical_boost=.24*lexical
            score=semantic+_priority(meta.get('source_type',''),intent)+lexical_boost
            rows.append({'text':row['text'],'meta':meta,'vector':vector,'semantic':semantic,'lexical':lexical,
                         'score':score,'tier':'shared' if int(row['document_id']) in shared_ids else 'primary'})
    primary_rows=sorted((row for row in rows if row['tier']=='primary'),key=lambda item:item['score'],reverse=True)
    if intent=='EXPERIENCE':
        primary_rows=[row for row in primary_rows if row['meta'].get('source_type') in ('Опыт работы','Резюме')]
    shared_rows=sorted((row for row in rows if row['tier']=='shared'),key=lambda item:item['score'],reverse=True)
    domain_hit,domain_term,shared_lexical=shared_domain_match(store,query,shared_docs) if shared_rows else (False,'',0.0)
    primary_top=primary_rows[0] if primary_rows else None; shared_top=shared_rows[0] if shared_rows else None
    primary_min=float(store.get('retrieval_shared_primary_min','0.48') or .48)
    advantage=float(store.get('retrieval_shared_advantage','0.045') or .045)
    primary_low=not primary_top or primary_top['semantic']<primary_min
    shared_better=bool(shared_top and (not primary_top or shared_top['score']>=primary_top['score']+advantage))
    shared_allowed=bool(shared_rows and intent!='EXPERIENCE' and (domain_hit or primary_low or shared_better))
    exclusive_shared=bool(shared_allowed and shared_top and
                          (bool(domain_term) or
                           (domain_hit and shared_top['lexical']>=.72 and
                            (not primary_top or shared_top['lexical']>=primary_top['lexical']+.15))))
    if exclusive_shared:rows=shared_rows
    elif shared_allowed:rows=primary_rows+shared_rows
    else:rows=primary_rows
    rows.sort(key=lambda item:item['score'],reverse=True)
    lexical_gate=float(store.get('retrieval_lexical_gate','0.72') or .72)
    best_lexical=max((row['lexical'] for row in rows),default=0.0)
    lexical_gate_used=best_lexical>=lexical_gate
    if lexical_gate_used:
        # An exact/alias Q&A match is stronger evidence than a neighboring
        # semantically similar question. Keep reranking inside that lexical set.
        rows=[row for row in rows if row['lexical']>=max(lexical_gate,best_lexical-.10)]
    vector_search_ms=(time.perf_counter()-search_started)*1000
    candidate_count=max(3,min(8,int(store.get('retrieval_candidates','6') or 6)))
    candidates=rows[:candidate_count]
    if not candidates:raise RuntimeError('Семантический индекс пуст.')
    minimum=float(store.get('retrieval_fast_min','0.52') or .52)
    margin=float(store.get('retrieval_fast_margin','0.07') or .07)
    top_margin=candidates[0]['semantic']-(candidates[1]['semantic'] if len(candidates)>1 else 0)
    confident=len(candidates)==1 or (candidates[0]['semantic']>=minimum and top_margin>=margin)
    use_reranker=(force_mode=='reranked' or (force_mode is None and not confident and reranker_ready()))
    if force_mode=='embedding':use_reranker=False
    reranker_ms=0.0; mode='FAST_PATH'
    if use_reranker:
        rerank_started=time.perf_counter()
        try:
            for row,score in zip(candidates,_reranker_scores(query,[row['text'] for row in candidates])):row['rerank']=score
            candidates.sort(key=lambda item:(item['rerank'],item['score']),reverse=True); mode='RERANKED'
        except Exception as error:
            store.set('last_reranker_error',str(error)); mode='EMBEDDING_FALLBACK'
        reranker_ms=(time.perf_counter()-rerank_started)*1000
    dedup=float(store.get('retrieval_dedup_threshold','0.965') or .965)
    selected=_deduplicate(candidates,dedup)[:(3 if mode=='RERANKED' or intent=='EXPERIENCE' else 2)]
    context=[]; sources=[]; used=0
    for row in selected:
        label=f"{row['meta']['source_type']} / {row['meta']['source_name']}"
        value=f"[{len(context)+1}] {label}\n{row['text']}"; size=len(value)+2
        if context and used+size>budget:continue
        context.append(value); used+=size
        if label not in sources:sources.append(label)
    total_ms=(time.perf_counter()-total_started)*1000
    if shared_allowed:
        fallback_reason=('domain_term' if domain_hit else
                         'primary_low_confidence' if primary_low else
                         'shared_score_advantage' if shared_better else '')
    else:fallback_reason='experience_guard' if shared_rows and intent=='EXPERIENCE' else ''
    meta={'embedding_query_ms':round(embedding_ms,2),'vector_search_ms':round(vector_search_ms,2),
          'index_update_ms':round((vector_started-index_started)*1000,2),'retrieval_total_ms':round(total_ms,2),
          'retrieval_cache_hit':bool(query_hit and changed==0),'reranker_ms':round(reranker_ms,2),
          'reranker_skipped':mode!='RERANKED','retrieval_mode':mode,'index_chunks_changed':changed,
          'top_score':round(candidates[0]['semantic'],4),'top_margin':round(top_margin,4),
          'embedding_confident':bool(confident),
          'shared_fallback_used':bool(shared_allowed),'shared_fallback_reason':fallback_reason,
          'shared_domain_term':domain_term,'shared_exact_override':bool(exclusive_shared),
          'lexical_gate_used':bool(lexical_gate_used),'best_lexical_score':round(best_lexical,4),
          'primary_material_count':len(primary_ids),'shared_material_count':len(shared_ids),
          'selected_chunk_ids':[f"{row['meta'].get('file_id')}:{row['meta'].get('chunk_id')}" for row in selected],
          'selected_scores':[round(float(row.get('rerank',row['semantic'])),4) for row in selected]}
    for key,value in meta.items():store.set(key,str(value))
    result=('\n\n'.join(context),sources,meta)
    if record_last:
        _last_results[_profile_key(store)]={'query':query,'context':result[0],'sources':sources,
                                            'meta':dict(meta),'time':time.monotonic()}
    return result
