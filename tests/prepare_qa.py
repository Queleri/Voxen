"""Create only synthetic data for tests that run from the canonical source tree."""
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend.storage import ROOT,DATA,DB,initialize
from backend.legacy import core

if DATA==(ROOT/'data') or not DATA.is_relative_to(ROOT/'evidence'):
    raise RuntimeError('Set VOXEN_QA_DATA_DIR to a dedicated evidence directory before preparing QA.')
if DB.exists():raise FileExistsError('QA database already exists; use a new QA directory.')
DATA.mkdir(parents=True,exist_ok=True)
initialize()
store=core.Store(DB)
docs=[]
for index in range(1,9):
    docs.append(store.save_doc('Технический банк',f'QA synthetic material {index}',
        f'Синтетический материал {index}. Структура в 1С — коллекция пар ключ–значение. '
        'SQLite хранит данные в таблицах. Транзакции обеспечивают целостность.'))
for index in range(1,3):
    store.save_profile(f'QA local profile {index}','QA',config={
        'model_routing':{'mode':'local'},'primary_material_ids':[docs[index-1]],
        'shared_material_ids':[docs[index+1]],'knowledge_sources':[store.active_folder_id()]})
sid=store.start_session('Synthetic QA')
ident=store.begin_answer('Синтетический проверочный вопрос',sid)
store.update_answer(ident,'Синтетический проверочный ответ.','complete')
store.finish_session(sid)
(DATA/'SYNTHETIC_QA.json').write_text(json.dumps({'synthetic':True,'profiles':3,'materials':8,'history':1},indent=2),encoding='utf-8')
print(json.dumps({'db':str(DB),'synthetic':True,'materials':len(docs)},ensure_ascii=False))
