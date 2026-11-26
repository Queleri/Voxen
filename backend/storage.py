"""Explicit, one-time SQLite backup. Never instantiate Store on live user data."""
from pathlib import Path
from contextlib import closing
import hashlib
import json
import os
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT  # Portable resources live beside the backend.
def data_directory():
    value=os.environ.get('VOXEN_QA_DATA_DIR')
    if not value:return ROOT/'data'
    candidate=Path(value)
    candidate=(candidate if candidate.is_absolute() else ROOT/candidate).resolve()
    qa=(ROOT/'evidence').resolve()
    if candidate==qa or not candidate.is_relative_to(qa):
        raise ValueError('QA data must use a dedicated directory inside application evidence.')
    return candidate

DATA = data_directory()
DB = DATA / 'profile.sqlite3'

def fingerprint():
    paths = list(LIVE.glob('*.py')) + list((LIVE / 'data').glob('*.sqlite3*'))
    paths += [p for p in (LIVE / 'data' / 'originals').rglob('*') if p.is_file()]
    return {str(p.relative_to(LIVE)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}

def initialize():
    """Create a clean local store on first launch; never copy external user data."""
    if DB.exists():return
    from .legacy import core
    DATA.mkdir(parents=True,exist_ok=True)
    store=core.Store(DB)
    store.set('ai_provider','local')
    config={'model_routing':{'mode':'local'},'primary_material_ids':[],
            'shared_material_ids':[],'knowledge_sources':[store.active_folder_id()]}
    pid=store.save_profile('Мой профиль','Специалист',config=config)
    store.activate_profile(pid)

class InstanceLock:
    def __init__(self, path=DB):
        path = Path(path).resolve()
        if not path.is_relative_to(ROOT.resolve()):
            raise ValueError('База должна находиться в каталоге Voxen.')
        self.lock_path = DATA / 'desktop.lock' if path == DB.resolve() else path.with_suffix('.lock')

    def __enter__(self):
        import msvcrt
        self.lock_path.parent.mkdir(exist_ok=True)
        self.file = self.lock_path.open('a+b')
        self.file.seek(0)
        try:
            msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.file.close()
            raise RuntimeError('Voxen уже запущен с этой базой.') from None
        return self

    def __exit__(self, *_):
        import msvcrt
        self.file.seek(0)
        msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        self.file.close()

if __name__ == '__main__':
    if '--verify' in sys.argv:
        before = json.loads((ROOT / 'evidence' / 'original-baseline.json').read_text(encoding='utf-8'))
        after = fingerprint()
        changes = [p for p in before.keys() | after.keys() if before.get(p) != after.get(p)]
        print(json.dumps({'files_checked': len(before), 'changed': changes}, ensure_ascii=False))
        sys.exit(bool(changes))
    initialize()
