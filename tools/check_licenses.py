"""Mandatory version/hash/notice gate; never grants an unchosen own license."""
import argparse
import hashlib
import json
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[1]
FORBIDDEN=re.compile(r'^(?:artifact_tool(?:_v2)?|pyinstaller|cairosvg|customtkinter|av|lxml|python_docx|docx|pandas|reportlab|openpyxl|python_pptx)(?:$|[-.])|^(?:msvc[pr]\d+|vcruntime\d+|concrt\d+|vccorlib\d+|mfcm?\d+|vcomp\d+|vcamp\d+|atl\d+).*\.dll$|^(?:ucrtbase|api-ms-win-crt-.*)\.dll$',re.I)
def digest(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def checked_path(root,name):
    path=(root/name).resolve()
    if not path.is_relative_to(root.resolve()):raise ValueError('License path escapes project: '+name)
    return path
def check(root=ROOT,runtime=None,publication=False,check_runtime=False,scope='portable'):
    if scope not in ('source','portable'):raise ValueError('Unknown publication scope.')
    root=Path(root);path=root/'licenses/manifest.json'
    if not path.is_file():raise ValueError('Missing mandatory licenses/manifest.json')
    manifest=json.loads(path.read_text(encoding='utf-8'))
    version=(root/'VERSION').read_text().strip()
    if manifest['version']!=version:raise ValueError('License manifest is stale for VERSION.')
    for name,row in manifest['files'].items():
        file=checked_path(root,name)
        if not file.is_file() or digest(file)!=row['sha256']:
            raise ValueError('Missing or changed mandatory notice: '+name)
    for name,value in manifest.get('inputs',{}).items():
        if digest(checked_path(root,name))!=value:raise ValueError('License audit is stale for dependency input: '+name)
    for component in manifest['components']:
        if component['kind']!='build-only' and not component['notice_files']:
            raise ValueError('Missing mandatory license text: '+component['name'])
        if any(name not in manifest['files'] for name in component['notice_files']):
            raise ValueError('Untracked component notice: '+component['name'])
    policy=json.loads((root/'licenses/policy.json').read_text(encoding='utf-8'))
    owner=policy['first_party'];blockers=list(policy.get('publication_blockers',[]))
    if scope=='source':
        # Source export contains owned source plus preserved license documents,
        # never dependency binaries. Missing/unreviewed scope is fail-closed.
        source_policy=policy.get('source_distribution',{})
        if source_policy.get('status')!='reviewed-owned-source-only':
            blockers.append('Source distribution scope has not been reviewed.')
        else:blockers=list(source_policy.get('publication_blockers',[]))
    license_path=checked_path(root,owner.get('file','LICENSE'))
    if owner['status']=='approved':
        if not license_path.is_file() or digest(license_path)!=owner.get('sha256'):
            raise ValueError('Approved first-party license is missing or changed.')
    else:
        if any((root/name).exists() for name in ('LICENSE','LICENSE.txt','LICENSE.md')):
            raise ValueError('Unapproved root LICENSE must not be packaged as an active license.')
        blockers.insert(0,'First-party license has not been selected by the owner.')
    accepted={'cleared','cleared-with-conditions','not-bundled','build-only'}
    for component in manifest['components']:
        if scope=='source':
            if component.get('source_payload')=='notice-only':continue
            blockers.append('Source component inclusion not reviewed: '+component['name'])
        status=component.get('publication_status','review-required')
        if status not in accepted:
            blockers.append('Component review unresolved: '+component['name']+' ('+status+').')
    if check_runtime:
        base=Path(runtime or root/'runtime').resolve()
        files=json.loads((root/'licenses/runtime-files.json').read_text(encoding='utf-8'))
        for name,row in files.items():
            path=(base/name).resolve()
            if not path.is_relative_to(base) or not path.is_file() or digest(path)!=row['sha256']:
                raise ValueError('Runtime does not match the audited public input: '+name)
        if any(any(FORBIDDEN.match(part) for part in Path(name).parts) for name in files):
            raise ValueError('Forbidden developer/private component in runtime allowlist.')
    if publication and blockers:raise ValueError('Publication blocked: '+'; '.join(blockers))
    return {'version':version,'scope':scope,'notices':len(manifest['files']),'components':len(manifest['components']),
            'publication_ready':not blockers,'blockers':blockers}
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--publication',action='store_true')
    parser.add_argument('--runtime-dir',type=Path)
    args=parser.parse_args()
    print(json.dumps(check(publication=args.publication,runtime=args.runtime_dir,check_runtime=args.runtime_dir is not None),ensure_ascii=False))
if __name__=='__main__':main()
