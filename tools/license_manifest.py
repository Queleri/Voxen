"""Refresh hashes after a human dependency/license review; never approve legal choices."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
def sha(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def refresh(root=ROOT):
    root=Path(root)
    components=json.loads((root/'licenses/third-party/components.json').read_text(encoding='utf-8'))
    files={}
    for path in (root/'licenses/third-party').rglob('*'):
        if path.is_file():files[path.relative_to(root).as_posix()]={'sha256':sha(path),'bytes':path.stat().st_size}
    files['NOTICE']={'sha256':sha(root/'NOTICE'),'bytes':(root/'NOTICE').stat().st_size}
    inputs={name:sha(root/name) for name in ('requirements.txt','requirements.lock.txt','requirements-build.lock.txt','frontend/pnpm-lock.yaml',
        'frontend/package.json','licenses/runtime-files.json','licenses/runtime-sources.json',
        'tools/runtime_profile.py','tools/VoxenLauncher.cs','tools/prepare_prerequisites.ps1')}
    manifest={'version':(root/'VERSION').read_text().strip(),'files':files,'inputs':inputs,'components':components}
    (root/'licenses/manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    return {'notices':len(files),'components':len(components),'approval_changed':False}
if __name__=='__main__':print(json.dumps(refresh()))
