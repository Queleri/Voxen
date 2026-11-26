"""Read-only weight reuse for QA, with independent mutable model metadata."""
import os
from pathlib import Path
import shutil
from backend import model_paths
from backend.storage import ROOT

def prepare(base):
    base=Path(base).resolve()
    if not base.is_relative_to((ROOT/'evidence').resolve()):
        raise ValueError('QA model store must stay in evidence.')
    base.mkdir(parents=True,exist_ok=True)
    for item in model_paths.CATALOG:
        for entry in item['files']:
            source=ROOT/'models'/entry['path']
            target=base/entry['path']
            if target.exists():continue
            target.parent.mkdir(parents=True,exist_ok=True)
            # Manager publication uses atomic replacement, never in-place writes.
            # Only large, immutable weights share storage. Config/manifest edits
            # and destructive repair tests always use separate physical files.
            if source.stat().st_size>1024**2:os.link(source,target)
            else:shutil.copy2(source,target)
    return base
