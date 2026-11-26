"""Restore pinned public binaries/packages without global installs or model weights."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

ROOT=Path(__file__).resolve().parents[1]
def sha(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def restore(destination,cache):
    destination=destination.resolve();cache=cache.resolve()
    if not destination.is_relative_to(ROOT) or not cache.is_relative_to(ROOT):raise ValueError('Restoration stays inside the checkout.')
    if Path(sys.executable).resolve()!=destination/'python/python.exe':raise ValueError('Run through the newly restored public Python.')
    sources=json.loads((ROOT/'licenses/runtime-sources.json').read_text(encoding='utf-8'))
    def fetch(item):
        target=cache/item['name']
        if not target.exists():
            with urllib.request.urlopen(item['url'],timeout=90) as response,target.open('xb') as stream:
                while chunk:=response.read(1024**2):stream.write(chunk)
        if sha(target)!=item['sha256']:raise ValueError('Public checksum mismatch: '+item['name'])
        return target
    def unzip(file,base,prefix=''):
        with zipfile.ZipFile(file) as archive:
            for entry in archive.infolist():
                if entry.is_dir():continue
                if prefix and not entry.filename.startswith(prefix):raise ValueError('Unexpected archive prefix')
                path=(base/entry.filename[len(prefix):]).resolve()
                if not path.is_relative_to(base.resolve()):raise ValueError('Unsafe public archive path')
                path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(archive.read(entry))
    env=dict(os.environ,PIP_CONFIG_FILE=os.devnull,PIP_DISABLE_PIP_VERSION_CHECK='1',PYTHONNOUSERSITE='1')
    for kind,value in urllib.request.getproxies().items():
        if kind in ('http','https'):env[kind.upper()+'_PROXY']=value
    env['NO_PROXY']='127.0.0.1,localhost'
    python=[sys.executable,'-I','-B','-X','utf8']
    for lock in ('requirements-build.lock.txt','requirements.lock.txt'):
        args=python+['-m','pip','install','--index-url','https://pypi.org/simple','--require-hashes',
                     '--no-deps','--no-build-isolation','--only-binary=:all:','--no-binary=proxy-tools','-r',str(ROOT/lock)]
        subprocess.run(args,cwd=ROOT,env=env,check=True)
    from runtime_profile import apply
    apply(destination)
    subprocess.run(python+['-m','pip','check'],cwd=ROOT,env=env,check=True)
    unzip(fetch(sources['node']),destination/'node','node-v'+sources['node']['version']+'-win-x64/')
    pnpm=fetch(sources['pnpm'])
    with tarfile.open(pnpm) as archive:
        base=destination/'node/node_modules/pnpm'
        for entry in archive.getmembers():
            if not entry.isfile():continue
            if not entry.name.startswith('package/'):raise ValueError('Unsafe pnpm archive prefix')
            target=(base/entry.name[len('package/'):]).resolve()
            if not target.is_relative_to(base.resolve()):raise ValueError('Unsafe pnpm path')
            target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(archive.extractfile(entry).read())
    unzip(fetch(sources['ollama']),destination/'ollama')
    for name,item in sources.items():
        if name in ('python','tcltk'):fetch(item)
    manifest=json.loads((ROOT/'licenses/runtime-files.json').read_text(encoding='utf-8'))
    mismatches=[]
    for name,row in manifest.items():
        path=destination/name
        if not path.is_file() or sha(path)!=row['sha256']:mismatches.append(name)
    if mismatches:raise ValueError('Restored runtime differs from audited input: '+', '.join(mismatches[:8]))
    print(json.dumps({'runtime_restored':True,'files_verified':len(manifest),'models_used':False}))
def main():
    parser=argparse.ArgumentParser();parser.add_argument('--destination',required=True,type=Path);parser.add_argument('--cache',required=True,type=Path)
    args=parser.parse_args();restore(args.destination,args.cache)
if __name__=='__main__':main()
