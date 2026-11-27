"""Regression guards for source/native separation and removal of obsolete UI."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

from tests.test_release import ReleaseTests
from tools import release
from tools.check_licenses import check
from tools.runtime_profile import audio_patch, metadata_patch

class ReleaseProfileTests(ReleaseTests):
    # Reuse only fixture helpers, not the parent tests (loaded explicitly below).
    def approve(self):
        self.write('VERSION','0.5.0');p=self.write('LICENSE','Synthetic approved license')
        self.write('frontend/package.json','{"version":"0.5.0"}')
        self.write('licenses/policy.json',json.dumps({'first_party':{'status':'approved','file':'LICENSE','sha256':hashlib.sha256(p.read_bytes()).hexdigest()},
             'publication_blockers':['Synthetic native blocker'],
             'source_distribution':{'status':'reviewed-owned-source-only','publication_blockers':[]}}))
        p=self.root/'licenses/manifest.json';m=json.loads(p.read_text());m['components'][0].update(publication_status='blocked',source_payload='notice-only');p.write_text(json.dumps(m))

    def test_source_scope_does_not_approve_blocked_portable(self):
        self.approve()
        self.assertTrue(check(self.root,publication=True,scope='source')['publication_ready'])
        with self.assertRaisesRegex(ValueError,'Publication blocked'):check(self.root,publication=True)

    def test_source_scope_requires_explicit_component_review(self):
        self.approve();p=self.root/'licenses/manifest.json';m=json.loads(p.read_text());m['components'][0].pop('source_payload');p.write_text(json.dumps(m))
        with self.assertRaisesRegex(ValueError,'Component review unresolved'):check(self.root,publication=True,scope='source')

    def test_source_scope_still_verifies_notices(self):
        self.approve();self.write('licenses/third-party/MIT.txt','Changed')
        with self.assertRaisesRegex(ValueError,'mandatory notice'):check(self.root,publication=True,scope='source')

    def test_source_scope_still_verifies_owner_license(self):
        self.approve();self.write('LICENSE','Changed')
        with self.assertRaisesRegex(ValueError,'Approved first-party'):check(self.root,publication=True,scope='source')

    def test_private_ui_runners_are_not_public_sources(self):
        self.approve()
        for name in release.PRIVATE_TESTS:self.write('tests/'+name)
        self.write('tests/engine/test_domain.py');self.write('backend/legacy/core.py')
        names=dict(release.source(self.root))
        self.assertIn('tests/engine/test_domain.py',names);self.assertIn('backend/legacy/core.py',names)
        self.assertFalse(any('tests/'+name in names for name in release.PRIVATE_TESTS))

    def test_old_ui_source_is_rejected_but_engine_is_allowed(self):
        p=self.write('backend/legacy/core.py');release.validate_text([('backend/legacy/core.py',p)])
        for name in ('app.py','app_v2.py','app_v3.py','app_v4.py','ui_theme.py'):
            p=self.write('backend/legacy/'+name)
            with self.assertRaisesRegex(ValueError,'Obsolete Voxen'):release.validate_text([('backend/legacy/'+name,p)])

    def test_unknown_runtime_sources_fail_before_patch(self):
        for patch in (audio_patch,metadata_patch):
            with self.assertRaisesRegex(ValueError,'Unknown faster-whisper'):patch(b'unknown wheel')

    def test_microsoft_runtime_families_are_excluded_consistently(self):
        from tools.runtime_profile import microsoft_runtime
        from tools.check_licenses import FORBIDDEN
        for name in ('VCCORLIB140.dll','msvcp140.dll','msvcp140-a4c2229.dll',
                     'vcruntime140_1.dll','concrt140.dll','msvcr120.dll',
                     'mfc140u.dll','mfcm140.dll','vcomp140.dll','vcamp140.dll',
                     'atl110.dll','ucrtbase.dll','api-ms-win-crt-runtime-l1-1-0.dll'):
            with self.subTest(name=name):
                self.assertTrue(microsoft_runtime(name))
                self.assertTrue(FORBIDDEN.match(name))

    def test_permissively_licensed_microsoft_components_are_not_blanket_banned(self):
        from tools.runtime_profile import microsoft_runtime
        from tools.check_licenses import FORBIDDEN
        for name in ('Microsoft.Web.WebView2.Core.dll','WebView2Loader.dll',
                     'onnxruntime.dll','onnxruntime_providers_shared.dll',
                     'Python.Runtime.dll','vccorlib140.txt'):
            with self.subTest(name=name):
                self.assertFalse(microsoft_runtime(name))
                self.assertFalse(FORBIDDEN.match(name))

    def test_runtime_gate_rejects_a_new_crt_residue_with_a_valid_hash(self):
        self.approve()
        for name in ('VCCORLIB140.dll','mfc140u.dll','api-ms-win-crt-runtime-l1-1-0.dll'):
            file=self.write('runtime/python/'+name,'Synthetic forbidden CRT')
            self.write('licenses/runtime-files.json',json.dumps({'python/'+name:{
                'bytes':file.stat().st_size,'sha256':hashlib.sha256(file.read_bytes()).hexdigest()}}))
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,'private component'):
                check(self.root,check_runtime=True)

    def test_new_runtime_cleanup_preserves_sdk_and_onnx_files(self):
        from tools.runtime_profile import omit_microsoft_runtime
        forbidden=self.write('new-runtime/VCCORLIB140.dll')
        sdk=self.write('new-runtime/WebView2Loader.dll')
        onnx=self.write('new-runtime/onnxruntime.dll')
        omit_microsoft_runtime(self.root/'new-runtime')
        self.assertFalse(forbidden.exists())
        self.assertTrue(sdk.exists());self.assertTrue(onnx.exists())

    def test_source_only_export_contains_no_native_archive(self):
        self.approve()
        for name,path in release.source(self.root):
            if not path.exists():self.write(name)
        result=release.create_source(self.root/'releases/source-only',self.root)
        self.assertTrue(result['source_publication_ready']);self.assertFalse(result['publication_ready'])
        self.assertEqual({p.suffix for p in (self.root/'releases/source-only').iterdir()},{'.zip','.json'})

    def test_source_only_export_rejects_injected_dll(self):
        self.approve()
        for name,path in release.source(self.root):
            if not path.exists():self.write(name)
        self.write('backend/injected.dll')
        with self.assertRaisesRegex(ValueError,'Binary dependency'):release.create_source(self.root/'releases/source-only',self.root)

    def test_historical_runners_require_explicit_opt_in(self):
        root=Path(__file__).resolve().parents[1]
        # These private scripts are intentionally absent from public source.
        names=[name for name in ('run_legacy.py','run_gui_isolated.py','legacy_smoke.py') if (root/'tests'/name).exists()]
        if not names:self.skipTest('Private historical runners are intentionally absent from public source.')
        for name in names:
            p=root/'tests'/name
            result=subprocess.run([sys.executable,'-I','-B',str(p)],capture_output=True,text=True,timeout=10)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('Explicit --historical-ui is required',result.stderr)

def load_tests(loader,tests,pattern):
    # The inherited baseline is already executed by test_release, avoid double counting.
    names=[n for n in ReleaseProfileTests.__dict__ if n.startswith('test_')]
    return unittest.TestSuite(ReleaseProfileTests(name) for name in sorted(names))
