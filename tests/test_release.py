"""Release boundaries, privacy checks and existing-target protection."""
from pathlib import Path
import hashlib
import json
import tempfile
import unittest
from tools import release

class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.write('NOTICE','Synthetic license notice')
        self.write('licenses/third-party/MIT.txt','Synthetic mandatory third-party license')
        notice={name:{'sha256':hashlib.sha256((self.root/name).read_bytes()).hexdigest()}
                for name in ('NOTICE','licenses/third-party/MIT.txt')}
        self.write('licenses/manifest.json',json.dumps({'version':'0.5.0','files':notice,'inputs':{},
            'components':[{'name':'synthetic','kind':'python-runtime','publication_status':'cleared','notice_files':['licenses/third-party/MIT.txt']}]}))
        self.write('licenses/policy.json',json.dumps({'first_party':{'status':'pending'},'publication_blockers':[]}))
        blob=b'synthetic release fixture'
        self.write('licenses/runtime-files.json',json.dumps({name:{'bytes':len(blob),'sha256':hashlib.sha256(blob).hexdigest()}
            for name in ('python/pythonw.exe','ollama/ollama.exe')}))

    def write(self,name,body='synthetic release fixture'):
        path=self.root/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(body,encoding='utf-8')
        return path

    def test_portable_allowlist_excludes_data_models_tests_and_old_launchers(self):
        for name in release.TOP:self.write(name)
        for name in ('backend/bridge.py','frontend/dist/index.html','runtime/python/pythonw.exe',
                     'runtime/ollama/ollama.exe','docs/README.md','docs/licenses/MIT.txt',
                     'docs/STAGE5A_REPORT.md','data/profile.sqlite3','models/test.bin',
                     'tests/old_app.py','Start Voxen.vbs','backend/__pycache__/bridge.pyc'):
            self.write(name)
        entries=dict(release.portable(self.root))
        self.assertIn('backend/bridge.py',entries)
        self.assertIn('runtime/python/pythonw.exe',entries)
        self.assertIn('docs/licenses/MIT.txt',entries)
        for name in ('data/profile.sqlite3','models/test.bin','tests/old_app.py',
                     'Start Voxen.vbs','docs/STAGE5A_REPORT.md','backend/__pycache__/bridge.pyc'):
            self.assertNotIn(name,entries)
        self.assertEqual([n for n in entries if '/' not in n and n.endswith('.exe')],['Voxen.exe'])

    def test_source_export_includes_build_inputs_without_weights_or_runtime(self):
        self.write('frontend/src/main.tsx')
        self.write('runtime/python/pythonw.exe')
        self.write('models/test.bin')
        self.write('data/secret.json')
        self.write('tests/legacy_fixture/app/app.py')
        entries=dict(release.source(self.root))
        self.assertIn('tools/VoxenLauncher.cs',entries)
        self.assertIn('frontend/src/main.tsx',entries)
        self.assertFalse(any(name.startswith(('runtime/','models/','data/')) for name in entries))
        self.assertFalse(any('legacy_fixture' in name for name in entries))

    def test_existing_destination_is_never_replaced(self):
        target=self.root/'existing'
        target.mkdir()
        sentinel=target/'keep.txt'
        sentinel.write_bytes(b'keep')
        with self.assertRaises(FileExistsError):release.create(target,root=self.root/'application')
        self.assertEqual(sentinel.read_bytes(),b'keep')

    def test_private_documentation_and_api_keys_fail_validation(self):
        path=self.write('document.md','Internal Codex context')
        with self.assertRaises(ValueError):release.validate_text([('README.md',path)])
        path.write_text('gsk_'+'SYNTHETIC'*5)
        with self.assertRaises(ValueError):release.validate_text([('backend/example.py',path)])
        path.write_text('Start Voxen.exe. Models are downloaded in the application.')
        release.validate_text([('README.md',path)])

    def test_manifest_rejects_duplicate_names(self):
        path=self.write('fixture.txt')
        with self.assertRaises(ValueError):release.manifest([('same',path),('same',path)])

    def test_other_credentials_and_private_key_fail_validation(self):
        path=self.write('backend/example.py')
        for value in ('sk-proj-'+'SYNTHETIC'*6,'ghp_'+'SYNTHETIC'*6,'-----BEGIN '+'PRIVATE KEY-----'):
            with self.subTest(kind=value[:8]):
                path.write_text(value)
                with self.assertRaisesRegex(ValueError,'credential'):release.validate_text([('backend/example.py',path)])

    def test_database_or_model_under_source_folder_is_rejected(self):
        for name in ('backend/copied.sqlite3','backend/copied.gguf','backend/.env'):
            path=self.write(name)
            with self.assertRaisesRegex(ValueError,'Private data'):release.validate_text([(name,path)])

    def test_release_creates_only_archives_and_manifest_inside_project(self):
        for name in release.SOURCE_TOP:self.write(name)
        self.write('VERSION','0.5.0')
        self.write('frontend/package.json','{"name":"voxen","version":"0.5.0"}')
        for name in release.TOP:
            if name!='VERSION':self.write(name)
        self.write('frontend/dist/index.html','<html>Voxen</html>')
        for name,path in list(release.source(self.root))+list(release.portable(self.root)):
            if not path.exists():self.write(name)
        target=self.root/'releases/0.5.0'
        result=release.create(target,root=self.root,qa_candidate=True)
        self.assertEqual(result['version'],'0.5.0')
        self.assertEqual({p.name for p in target.iterdir()},
                         {'release-manifest.json','Voxen-0.5.0-source.zip','Voxen-0.5.0-windows-x64-portable.zip'})
        self.assertFalse((target/'Voxen').exists())
        self.assertFalse((target/'Voxen-source').exists())
        self.assertFalse(result['publication_ready'])
        self.assertIn('NOTICE',dict(release.portable(self.root)))

    def test_unselected_own_license_blocks_publication(self):
        from tools.check_licenses import check
        self.write('VERSION','0.5.0')
        with self.assertRaisesRegex(ValueError,'Publication blocked'):check(self.root,publication=True)

    def test_missing_third_party_notice_blocks_even_internal_candidate(self):
        from tools.check_licenses import check
        self.write('VERSION','0.5.0')
        (self.root/'licenses/third-party/MIT.txt').unlink()
        with self.assertRaisesRegex(ValueError,'mandatory notice'):check(self.root)

    def test_changed_notice_and_dependency_version_fail_gate(self):
        from tools.check_licenses import check
        self.write('VERSION','0.5.0')
        self.write('NOTICE','Changed')
        with self.assertRaisesRegex(ValueError,'mandatory notice'):check(self.root)
        self.write('VERSION','0.5.1')
        with self.assertRaisesRegex(ValueError,'stale'):check(self.root)

    def test_draft_license_is_never_treated_as_approved(self):
        from tools.check_licenses import check
        self.write('VERSION','0.5.0');self.write('LICENSE','Unapproved draft')
        with self.assertRaisesRegex(ValueError,'Unapproved'):check(self.root)

    def test_component_blocker_cannot_be_removed_by_clearing_policy(self):
        from tools.check_licenses import check
        self.write('VERSION','0.5.0')
        file=self.write('LICENSE','Approved fixture')
        self.write('licenses/policy.json',json.dumps({'first_party':{'status':'approved','file':'LICENSE',
                   'sha256':hashlib.sha256(file.read_bytes()).hexdigest()},'publication_blockers':[]}))
        path=self.root/'licenses/manifest.json';manifest=json.loads(path.read_text());manifest['components'][0]['publication_status']='blocked'
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(ValueError,'Component review unresolved'):check(self.root,publication=True)

    def test_unreviewed_component_never_becomes_publication_ready(self):
        from tools.check_licenses import check
        self.write('VERSION','0.5.0');path=self.root/'licenses/manifest.json';manifest=json.loads(path.read_text())
        manifest['components'][0].pop('publication_status');path.write_text(json.dumps(manifest))
        result=check(self.root)
        self.assertFalse(result['publication_ready'])
        self.assertTrue(any('Component review unresolved' in item for item in result['blockers']))

    def test_approved_license_cannot_escape_checkout(self):
        from tools.check_licenses import check
        self.write('VERSION','0.5.0')
        self.write('licenses/policy.json',json.dumps({'first_party':{'status':'approved','file':'../outside-LICENSE'}}))
        with self.assertRaisesRegex(ValueError,'escapes project'):check(self.root)

    def test_approved_license_and_notice_are_in_both_archives(self):
        from tools.check_licenses import check
        file=self.write('LICENSE','Owner-approved synthetic terms')
        self.write('frontend/package.json','{}')
        self.write('VERSION','0.5.0')
        self.write('licenses/policy.json',json.dumps({'first_party':{'status':'approved','file':'LICENSE',
                   'sha256':hashlib.sha256(file.read_bytes()).hexdigest()},'publication_blockers':[]}))
        self.assertTrue(check(self.root,publication=True)['publication_ready'])
        for entries in (dict(release.source(self.root)),dict(release.portable(self.root))):
            self.assertIn('LICENSE',entries);self.assertIn('NOTICE',entries)

    def test_runtime_tampering_and_private_component_are_rejected(self):
        from tools.check_licenses import check
        self.write('VERSION','0.5.0')
        self.write('runtime/python/pythonw.exe','changed');self.write('runtime/ollama/ollama.exe')
        with self.assertRaisesRegex(ValueError,'audited public input'):check(self.root,check_runtime=True)
        file=self.write('runtime/python/artifact_tool_v2/internal.py')
        self.write('licenses/runtime-files.json',json.dumps({'python/artifact_tool_v2/internal.py':{
            'sha256':hashlib.sha256(file.read_bytes()).hexdigest()}}))
        with self.assertRaisesRegex(ValueError,'private component'):check(self.root,check_runtime=True)

    def test_release_cannot_write_to_another_working_directory(self):
        with self.assertRaises(ValueError):release.create(self.root/'another-project',root=self.root)

if __name__=='__main__':unittest.main()
