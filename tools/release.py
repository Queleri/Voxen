"""One portable payload without weights, plus matching public source inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tools.check_licenses import check as check_licenses

ROOT=Path(__file__).resolve().parents[1]
PUBLIC_DOCS={'README.md','BUILD.md','LICENSES.md','DEPENDENCIES.md','LICENSING.md','INSTALL.md','SYSTEM_REQUIREMENTS.md','MODELS.md','licenses'}
TOP=('Voxen.exe','bootstrap.py','desktop.py','voxen.ico','VERSION')
SOURCE_TOP=('bootstrap.py','desktop.py','voxen.ico','VERSION','README.md','README.ru.md','ARCHITECTURE.md',
            'SECURITY.md','.gitignore','.gitattributes','requirements.txt','requirements.lock.txt')
SOURCE_DOCS={'NVIDIA_PUBLISHER_OBLIGATIONS.md','DEVELOPMENT.md','WINDOWS_ACCEPTANCE.md',
             'screenshots/profiles.png','screenshots/materials.png','screenshots/overview.png'}
TOOLS=('build.ps1','deploy.py','deploy.ps1','VoxenLauncher.cs','release.py','package.py','normalize_icon.py','install_shortcut.ps1','audit_runtime.py',
       'check_licenses.py','license_manifest.py','restore_runtime.ps1','restore_runtime.py','runtime_profile.py','prepare_prerequisites.ps1')
PRIVATE_TESTS={'legacy_support.py','run_legacy.py','run_gui_isolated.py','legacy_smoke.py'}

def legal(root):
    yield 'NOTICE',root/'NOTICE'
    policy=json.loads((root/'licenses/policy.json').read_text(encoding='utf-8'))
    if policy['first_party']['status']=='approved':
        name=policy['first_party'].get('file','LICENSE');yield name,root/name
    for path in tree(root/'licenses'):yield path.relative_to(root).as_posix(),path

def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def tree(base):
    for path in sorted(base.rglob('*')):
        if path.is_file() and not any(part in ('__pycache__','node_modules','.git','.voxen-downloads') for part in path.parts) and path.suffix not in ('.pyc','.pyo'):
            if not path.resolve().is_relative_to(base.resolve()):
                raise ValueError('Release input links outside its source tree: '+str(path))
            yield path

def portable(root=ROOT,build=None,runtime=None):
    build=build or root
    for name in TOP:yield name,(build/name if name=='Voxen.exe' else root/name)
    yield 'SECURITY.md',root/'SECURITY.md'
    for folder in ('backend',):
        for path in tree(root/folder):
            if 'legacy_fixture' not in path.relative_to(root).parts:
                yield path.relative_to(root).as_posix(),path
    runtime=Path(runtime or root/'runtime')
    files=json.loads((root/'licenses/runtime-files.json').read_text(encoding='utf-8'))
    for name in sorted(files):yield 'runtime/'+name,runtime/name
    yield from legal(root)
    for path in tree(build/'frontend/dist'):yield path.relative_to(build).as_posix(),path
    for path in tree(root/'docs'):
        if path.relative_to(root/'docs').parts[0] in PUBLIC_DOCS:
            yield path.relative_to(root).as_posix(),path

def source(root=ROOT):
    for name in SOURCE_TOP:yield name,root/name
    yield 'requirements-build.lock.txt',root/'requirements-build.lock.txt'
    yield from legal(root)
    for folder in ('backend','frontend/src','tests'):
        for path in tree(root/folder):
            if ('legacy_fixture' not in path.relative_to(root).parts and
                not (folder=='tests' and path.name in PRIVATE_TESTS)):
                yield path.relative_to(root).as_posix(),path
    for path in sorted((root/'frontend').iterdir()):
        if path.is_file() and path.suffix in ('.json','.yaml','.html','.ts'):
            yield path.relative_to(root).as_posix(),path
    for name in TOOLS:
        yield 'tools/'+name,root/'tools'/name
    for path in tree(root/'docs'):
        if (path.relative_to(root/'docs').parts[0] in PUBLIC_DOCS or
                path.relative_to(root/'docs').as_posix() in SOURCE_DOCS):
            yield path.relative_to(root).as_posix(),path

def manifest(entries):
    values={}
    for name,path in entries:
        if name in values:raise ValueError('Duplicate release file: '+name)
        if not path.is_file():raise FileNotFoundError(path)
        values[name]={'bytes':path.stat().st_size,'sha256':digest(path)}
    return values

def validate_text(entries):
    for name,path in entries:
        if (name.startswith(('backend/','tests/')) and
                (path.name in {'app.py','app_v2.py','app_v3.py','app_v4.py','ui_theme.py','dialogs.py','capture_guard.py','native_resize.py'} or
                 'legacy_fixture' in Path(name).parts)):
            raise ValueError('Obsolete Voxen interface in release input: '+name)
        if not name.startswith('runtime/') and (path.suffix.lower() in ('.db','.sqlite','.sqlite3','.gguf','.safetensors','.pyc') or path.name=='.env'):
            raise ValueError('Private data or model file in release input: '+name)
        if path.suffix.lower() in ('.py','.cs','.ps1','.tsx','.ts','.json','.md','.yaml','.html','.css'):
            text=path.read_text(encoding='utf-8-sig')
            if re.search(r'gsk_[A-Za-z0-9]{25,}|sk-(?:proj-)?[A-Za-z0-9_-]{30,}|gh[pousr]_[A-Za-z0-9]{30,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',text):
                raise ValueError('Possible API credential in release input: '+name)
            if name in ('README.md','ARCHITECTURE.md') or (name.startswith('docs/') and '/licenses/' not in name):
                if re.search(r'Codex|[CDF]:[\\/](?:Users|Development|Чат|Voxen)',text,re.I):
                    raise ValueError('Private development context in public documentation: '+name)

def create(destination,build=None,root=ROOT,runtime=None,qa_candidate=False):
    destination=Path(destination).resolve()
    if destination.exists():raise FileExistsError('Release destination already exists; nothing overwritten.')
    if not destination.is_relative_to((root/'releases').resolve()):
        raise ValueError('Release output must be inside the project releases directory.')
    version=(root/'VERSION').read_text().strip()
    if json.loads((root/'frontend/package.json').read_text())['version']!=version:
        raise ValueError('Frontend version differs from VERSION.')
    licensing=check_licenses(root,runtime,publication=not qa_candidate,check_runtime=True)
    payload=list(portable(root,build,runtime))
    inputs=list(source(root))
    validate_text(payload+inputs)
    payload_manifest=manifest(payload)
    source_manifest=manifest(inputs)
    if any(name.split('/')[0] in ('data','models','logs','temp','evidence') for name in payload_manifest):
        raise ValueError('Private data in release payload.')
    destination.mkdir(parents=True)
    shared=set(payload_manifest)&set(source_manifest)
    if any(payload_manifest[name]['sha256']!=source_manifest[name]['sha256'] for name in shared):
        raise ValueError('Portable code differs from source.')
    generated={
        'RUNTIME_MANIFEST.json':{name:value for name,value in payload_manifest.items() if name.startswith('runtime/')},
        'BUILD_INPUTS.json':{'version':version,'sources':dict(source_manifest),
                             'compiled':{name:value for name,value in payload_manifest.items()
                                         if name=='Voxen.exe' or name.startswith('frontend/dist/')}},
    }
    generated={name:json.dumps(value,ensure_ascii=False,indent=2).encode('utf-8') for name,value in generated.items()}
    for name,value in generated.items():
        source_manifest[name]={'bytes':len(value),'sha256':hashlib.sha256(value).hexdigest()}
    report={'version':version,'models_included':False,'qa_candidate':qa_candidate,'licensing':licensing,
            'publication_ready':licensing['publication_ready'] and not qa_candidate,
            'portable_bytes':sum(v['bytes'] for v in payload_manifest.values()),
            'source_bytes':sum(v['bytes'] for v in source_manifest.values()),'shared_source_files':len(shared),
            'excluded':['working data','profiles','materials','interview history','API keys','models','caches',
                        'logs','evidence','old launchers','frontend/node_modules','runtime/node'],
            'portable':payload_manifest,'source':source_manifest}
    (destination/'release-manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    for prefix,entries,name in (('Voxen',payload,'Voxen-'+version+'-windows-x64-portable.zip'),
                               ('Voxen-source',inputs,'Voxen-'+version+'-source.zip')):
        target=destination/name
        with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as archive:
            for relative,path in entries:archive.write(path,prefix+'/'+relative)
            if prefix=='Voxen-source':
                for relative,value in generated.items():archive.writestr(prefix+'/'+relative,value)
        report[name]={'bytes':target.stat().st_size,'sha256':digest(target)}
    (destination/'release-manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return {key:value for key,value in report.items() if key not in ('portable','source')}

def create_source(destination,root=ROOT):
    """Independent source distribution; never overrides a native component gate."""
    root=Path(root);destination=Path(destination).resolve()
    if destination.exists():raise FileExistsError('Release destination already exists; nothing overwritten.')
    if not destination.is_relative_to((root/'releases').resolve()):raise ValueError('Source output must stay inside releases.')
    licensing=check_licenses(root,publication=True,scope='source')
    entries=list(source(root));validate_text(entries)
    for name,path in entries:
        if path.suffix.lower() in {'.exe','.dll','.pyd','.lib','.whl','.msi','.nupkg','.gguf','.safetensors','.onnx','.bin','.zip','.7z','.db','.sqlite3'}:
            raise ValueError('Binary dependency or private payload in source export: '+name)
        if name.startswith(('runtime/','backups/','models/','data/','temp/','evidence/')):
            raise ValueError('Non-source directory in source export: '+name)
    version=(root/'VERSION').read_text().strip()
    if json.loads((root/'frontend/package.json').read_text())['version']!=version:raise ValueError('Frontend version differs from VERSION.')
    files=manifest(entries);destination.mkdir(parents=True)
    target=destination/('Voxen-'+version+'-source.zip')
    with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=3) as archive:
        for name,path in entries:archive.write(path,'Voxen-source/'+name)
    report={'version':version,'scope':'source','source_publication_ready':True,
            'portable_publication_ready':False,'publication_ready':False,
            'licensing':licensing,'source':files,'archive':{'path':target.name,'bytes':target.stat().st_size,'sha256':digest(target)}}
    (destination/'source-manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return {k:v for k,v in report.items() if k!='source'}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output-dir',type=Path,required=True)
    parser.add_argument('--build-dir',type=Path)
    parser.add_argument('--runtime-dir',type=Path)
    parser.add_argument('--qa-candidate',action='store_true',help='Internal QA archive; does not approve publication.')
    parser.add_argument('--source-only',action='store_true',help='Validate and archive source files only; native distribution stays independently gated.')
    args=parser.parse_args()
    if args.source_only:
        if args.qa_candidate or args.build_dir or args.runtime_dir:parser.error('--source-only has no native/QA override options')
        result=create_source(args.output_dir)
    else:result=create(args.output_dir,args.build_dir,runtime=args.runtime_dir,qa_candidate=args.qa_candidate)
    print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':main()
