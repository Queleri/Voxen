"""Portable entry point, invoked by Voxen.exe with bundled isolated Python."""
import os
from pathlib import Path
import runpy
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
os.chdir(ROOT)
for folder in ('temp','logs','evidence'):(ROOT/folder).mkdir(parents=True,exist_ok=True)
from backend.storage import DATA
DATA.mkdir(parents=True,exist_ok=True)
(DATA/'backups').mkdir(exist_ok=True)
os.environ.update(PYTHONNOUSERSITE='1',HF_HOME=str(ROOT/'temp'/'huggingface'),
                  HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',TEMP=str(ROOT/'temp'),TMP=str(ROOT/'temp'))
os.environ.pop('PYTHONPATH',None)
os.environ.pop('PYTHONHOME',None)
from backend.windows_identity import set_process_identity
set_process_identity()
if os.environ.get('VOXEN_QA_ISOLATION')=='1':
    from tools.audit_runtime import forbid_old_resources
    forbid_old_resources()
runpy.run_path(str(ROOT/'desktop.py'),run_name='__main__')
