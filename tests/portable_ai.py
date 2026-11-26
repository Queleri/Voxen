"""Real embedding/reranking plus a strict live resource inventory."""
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.update(HF_HUB_OFFLINE='1',HF_HOME=str(ROOT/'temp'/'huggingface'),TEMP=str(ROOT/'temp'),TMP=str(ROOT/'temp'))
from tools.audit_runtime import forbid_old_resources,snapshot
forbid_old_resources()
from backend.runtime import load
load()
from backend.legacy import core
import retrieval_local as retrieval
from backend import services,processes
report={}
try:
    core.ensure_server()
    vectors=retrieval._embed(['SQLite хранит базу данных в одном файле.','Банан — это фрукт.'])
    report['embedding']={'vectors':len(vectors),'dimensions':len(vectors[0])}
    scores=retrieval._reranker_scores('Как SQLite хранит данные?',['SQLite хранит базу данных в одном файле.','Банан — это фрукт.'])
    report['reranker_scores']=scores
    report['runtime']=snapshot()
    report['ok']=len(vectors)==2 and len(vectors[0])>100 and scores[0]>scores[1] and report['runtime']['ok']
finally:
    retrieval._stop_reranker();services.stop();processes.close()
out=ROOT/'evidence'/'stage4'/'portable-ai.json'
out.parent.mkdir(parents=True,exist_ok=True)
out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k!='runtime'}));raise SystemExit(not report.get('ok'))
