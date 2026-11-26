"""Compatibility entry for the single, model-free portable payload."""
from pathlib import Path
import argparse
import json
import zipfile
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from release import ROOT,portable,check_licenses,validate_text

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path)
    parser.add_argument('--without-models',action='store_true',help='Compatibility option; models are always downloaded inside the app.')
    parser.add_argument('--runtime-dir',type=Path)
    parser.add_argument('--qa-candidate',action='store_true')
    args=parser.parse_args()
    licensing=check_licenses(ROOT,args.runtime_dir,publication=bool(args.output) and not args.qa_candidate,check_runtime=True)
    entries=list(portable(runtime=args.runtime_dir))
    validate_text(entries)
    forbidden={'data','evidence','temp','logs','.env'}
    assert not any(name.split('/')[0] in forbidden for name,_ in entries)
    manifest={'files':len(entries),'bytes':sum(p.stat().st_size for _,p in entries),
              'excluded':['data','models','evidence','temp','logs','frontend/node_modules','runtime/node'],
              'first_run':'Creates empty local database and offers the model manager; no keys.',
              'models_included':False,
              'version':(ROOT/'VERSION').read_text().strip(),'licensing':licensing,'qa_candidate':args.qa_candidate,
              'paths':[name for name,_ in entries]}
    if args.output:
        target=args.output.resolve()
        if not target.is_relative_to((ROOT/'releases').resolve()):
            raise ValueError('Portable ZIP must be written inside the project releases directory.')
        if target.exists():raise FileExistsError('Existing archive is never overwritten.')
        target.parent.mkdir(parents=True,exist_ok=True)
        with zipfile.ZipFile(target,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as archive:
            for name,path in entries:archive.write(path,'Voxen/'+name)
    else:
        path=ROOT/'evidence/stage4/release-manifest.json'
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in manifest.items() if k!='paths'}))

if __name__=='__main__':main()
