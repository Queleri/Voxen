"""Observable transaction guarantees on synthetic QA data; never use live data."""
import ctypes
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import deploy as d


@unittest.skipUnless(os.name == 'nt', 'Windows filesystem and launcher transactions')
class DeploymentTests(unittest.TestCase):
    def setUp(self):
        parent = Path(os.environ.get('VOXEN_DEPLOY_TEST_ROOT', Path(__file__).resolve().parents[1] / 'evidence/deploy-tests')).resolve()
        parent.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix='transaction-', dir=parent)
        self.root = Path(self.temp.name).resolve()
        self.assertTrue(self.root.is_relative_to(parent))
        self.target, self.payload, self.tx = [self.root / name for name in ('target', 'payload', 'transaction')]
        self.target.mkdir(); self.payload.mkdir()
        self.old = {'Voxen.exe': b'old launcher', 'bootstrap.py': b'VALUE = "old"\n',
                    'backend/example.py': b'VALUE = "old"\n', 'frontend/dist/index.html': b'old html',
                    'frontend/dist/assets/old.js': b'old javascript', 'VERSION': b'0.5.0'}
        self.new = {'Voxen.exe': b'new launcher', 'bootstrap.py': b'VALUE = "new"\n',
                    'backend/example.py': b'VALUE = "new"\n', 'frontend/dist/index.html': b'new html',
                    'frontend/dist/assets/new.js': b'new javascript', 'VERSION': b'0.5.0'}
        for name, body in self.old.items(): self.write(self.target, name, body)
        for name, body in self.new.items(): self.write(self.payload, name, body)
        self.write(self.target, 'models/synthetic.bin', b'Synthetic model fixture')
        self.write(self.target, 'backups/stage5a/synthetic.txt', b'Synthetic retained backup')
        self.write(self.target, 'data/settings.json', b'{"synthetic":true}')
        with closing(sqlite3.connect(self.target / 'data/profile.sqlite3', isolation_level=None)) as db:
            db.execute('CREATE TABLE history(value TEXT)')
            db.execute("INSERT INTO history VALUES ('original synthetic history')")
        self.private = d.snapshot(self.target)
        self.baseline = {n: d.fingerprint(self.target/n) for n in self.old}
        self.approved = None

    def tearDown(self):
        self.assertTrue(self.root.is_relative_to(Path(self.temp.name).parent.resolve()))
        self.temp.cleanup()

    def write(self, root, name, body):
        p=root/name; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(body); return p

    def prepare(self, fail=False):
        self.approved = d.prepare(self.payload, self.target, self.tx, self.baseline,
                                  {'kind':'qa-fixture'}, {'fixture':True,'fail':fail}, self.root)
        return self.approved

    def journal(self): return json.loads((self.tx/'journal.json').read_text())

    def assert_original(self):
        d.verify_files(self.target, self.baseline)
        self.assertEqual(d.snapshot(self.target), self.private)
        self.assertFalse((self.target/d.MARKER).exists())
        self.assertFalse((self.target/'frontend/dist/assets/new.js').exists())

    def crash(self, mode, tag, name):
        code = ('import os,sys;sys.path.insert(0,'+repr(str(d.ROOT))+');'
                'from tools import deploy as d;'
                'event=lambda tag,name:os._exit(79) if (tag,name)=='+repr((tag,name))+' else None;'
                'd.'+mode+'('+repr(str(self.tx))+','+repr(self.approved)+',event=event)')
        result=subprocess.run([sys.executable,'-I','-B','-c',code],capture_output=True,timeout=60)
        self.assertEqual(result.returncode,79,result.stderr.decode(errors='replace'))

    def test_plan_does_not_modify_installation(self):
        before={p.relative_to(self.target).as_posix():d.fingerprint(p) for p in self.target.rglob('*') if p.is_file()}
        self.prepare()
        self.assertEqual(before,{p.relative_to(self.target).as_posix():d.fingerprint(p) for p in self.target.rglob('*') if p.is_file()})

    def test_apply_and_idempotent_reapply(self):
        self.prepare(); self.assertEqual(d.apply(self.tx,self.approved)['phase'],'committed')
        self.assertEqual(d.apply(self.tx,self.approved)['phase'],'committed')
        d.verify_files(self.target,{n:d.fingerprint(self.payload/n) for n in self.new})
        self.assertEqual(d.snapshot(self.target),self.private)
        self.assertFalse((self.target/'frontend/dist/assets/old.js').exists())

    def test_second_deployment_and_rollback(self):
        self.prepare();d.apply(self.tx,self.approved)
        second=self.root/'second'; baseline={n:d.fingerprint(self.target/n) for n in self.new}
        (self.payload/'backend/example.py').write_bytes(b'VALUE = "third"\n')
        pin=d.prepare(self.payload,self.target,second,baseline,{'kind':'qa-fixture'},{'fixture':True},self.root)
        d.apply(second,pin);d.rollback(second,pin)
        self.assertEqual((self.target/'backend/example.py').read_bytes(),self.new['backend/example.py'])
        self.assertEqual(d.snapshot(self.target),self.private)

    def test_manual_rollback_never_replaces_new_user_history(self):
        self.prepare();d.apply(self.tx,self.approved)
        with closing(sqlite3.connect(self.target/'data/profile.sqlite3', isolation_level=None)) as db:
            db.execute("INSERT INTO history VALUES ('new synthetic user activity')")
        updated=d.snapshot(self.target)
        self.assertEqual(d.rollback(self.tx,self.approved)['phase'],'rolled_back')
        self.assertEqual(d.snapshot(self.target),updated)
        with closing(sqlite3.connect(self.target/'data/profile.sqlite3')) as db:self.assertEqual(db.execute('SELECT count(*) FROM history').fetchone()[0],2)

    def test_rollback_is_idempotent(self):
        self.prepare();d.apply(self.tx,self.approved);d.rollback(self.tx,self.approved)
        self.assertEqual(d.rollback(self.tx,self.approved)['phase'],'rolled_back');self.assert_original()

    def test_failed_native_probe_automatically_rolls_back(self):
        self.prepare(fail=True)
        with self.assertRaisesRegex(d.DeploymentError,'probe failed'):d.apply(self.tx,self.approved)
        self.assertEqual(self.journal()['phase'],'rolled_back');self.assert_original()

    def test_corrupted_staged_file_rejected_before_changes(self):
        self.prepare();(self.tx/'staged/bootstrap.py').write_bytes(b'corrupt')
        with self.assertRaisesRegex(d.DeploymentError,'integrity'):d.apply(self.tx,self.approved)
        self.assertEqual(self.journal()['phase'],'prepared');self.assert_original()

    def test_manifest_tampering_rejected(self):
        self.prepare();p=self.tx/'manifest.json';p.write_bytes(p.read_bytes()+b' ')
        with self.assertRaisesRegex(d.DeploymentError,'SHA-256'):d.apply(self.tx,self.approved)
        self.assert_original()

    def test_wrong_approval_rejected(self):
        self.prepare()
        with self.assertRaises(d.DeploymentError):d.apply(self.tx,'0'*64)
        self.assert_original()

    def test_private_change_after_plan_rejected(self):
        self.prepare();(self.target/'data/settings.json').write_bytes(b'{"synthetic":"new"}')
        changed=d.snapshot(self.target)
        with self.assertRaisesRegex(d.DeploymentError,'baseline changed'):d.apply(self.tx,self.approved)
        self.assertEqual(d.snapshot(self.target),changed)

    def test_app_change_after_plan_rejected(self):
        self.prepare();(self.target/'bootstrap.py').write_bytes(b'user code modification')
        with self.assertRaisesRegex(d.DeploymentError,'integrity'):d.apply(self.tx,self.approved)
        self.assertEqual((self.target/'bootstrap.py').read_bytes(),b'user code modification')

    def test_no_space_when_preparing(self):
        with patch.object(d.shutil,'disk_usage',return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(d.DeploymentError,'space'):self.prepare()
        self.assertFalse(self.tx.exists());self.assert_original()

    def test_no_space_before_apply(self):
        self.prepare()
        with patch.object(d.shutil,'disk_usage',return_value=SimpleNamespace(free=0)):
            with self.assertRaisesRegex(d.DeploymentError,'space'):d.apply(self.tx,self.approved)
        self.assert_original()

    def test_interrupted_partial_copy_is_quarantined(self):
        self.prepare()
        def failure(tag,name):
            if tag=='before-file' and name=='backend/example.py':
                p=self.target/name
                p.with_name('.voxen-'+json.loads((self.tx/'manifest.json').read_text())['id']+'-'+p.name+'.tmp').write_bytes(b'partial')
                raise OSError(28,'Synthetic disk-full during copy')
        with self.assertRaises(OSError):d.apply(self.tx,self.approved,event=failure)
        self.assert_original();self.assertEqual(self.journal()['phase'],'rolled_back')
        self.assertTrue(list((self.tx/'quarantine').glob('*.partial')))

    def test_failure_before_first_replacement_rolls_back(self):
        self.prepare()
        def failure(tag,name):
            if tag=='before-file':raise PermissionError('Synthetic unavailable directory')
        with self.assertRaises(PermissionError):d.apply(self.tx,self.approved,event=failure)
        self.assert_original();self.assertEqual(self.journal()['phase'],'rolled_back')

    def test_failure_after_replacement_before_journal_rolls_back(self):
        self.prepare()
        def failure(tag,name):
            if tag=='after-file-before-journal' and name=='backend/example.py':raise InterruptedError('Synthetic interruption')
        with self.assertRaises(InterruptedError):d.apply(self.tx,self.approved,event=failure)
        self.assert_original()

    def test_process_crash_before_journal_is_recovered_from_hashes(self):
        self.prepare();self.crash('apply','after-file-before-journal','backend/example.py')
        self.assertTrue((self.target/d.MARKER).exists())
        self.assertEqual(d.rollback(self.tx,self.approved,recover=True)['phase'],'rolled_back');self.assert_original()

    def test_crash_after_first_launcher_swap_is_recoverable(self):
        self.prepare();self.crash('apply','after-file-before-journal','Voxen.exe')
        d.rollback(self.tx,self.approved,recover=True);self.assert_original()

    def test_crash_during_rollback_can_be_recovered_again(self):
        self.prepare();d.apply(self.tx,self.approved)
        self.crash('rollback','rollback-file','frontend/dist/index.html')
        self.assertEqual(self.journal()['phase'],'rolling_back')
        d.rollback(self.tx,self.approved,recover=True);self.assert_original()

    def test_recover_prepared_transaction_is_noop(self):
        self.prepare();self.assertEqual(d.rollback(self.tx,self.approved,recover=True)['phase'],'prepared');self.assert_original()

    def test_recover_committed_before_marker_cleanup(self):
        self.prepare();d.apply(self.tx,self.approved)
        m=json.loads((self.tx/'manifest.json').read_text());d.marker(self.target,m,'a'*64)
        self.assertEqual(d.rollback(self.tx,self.approved,recover=True)['phase'],'committed')
        self.assertFalse((self.target/d.MARKER).exists())

    def test_corrupted_backup_never_claims_successful_rollback(self):
        self.prepare();d.apply(self.tx,self.approved);(self.tx/'backup/bootstrap.py').write_bytes(b'corrupt')
        with self.assertRaisesRegex(d.DeploymentError,'integrity'):d.rollback(self.tx,self.approved)
        self.assertEqual(self.journal()['phase'],'rollback_failed')
        self.assertTrue((self.target/d.MARKER).exists())
        self.assertEqual(d.snapshot(self.target),self.private)

    def test_schema_change_blocks_rollback_without_touching_database(self):
        self.prepare();d.apply(self.tx,self.approved)
        with closing(sqlite3.connect(self.target/'data/profile.sqlite3', isolation_level=None)) as db:db.execute('CREATE TABLE future_schema(value TEXT)')
        current=d.snapshot(self.target)
        with self.assertRaisesRegex(d.DeploymentError,'schema changed'):d.rollback(self.tx,self.approved)
        self.assertEqual(d.snapshot(self.target),current)

    def test_concurrent_installation_lock_is_refused(self):
        # A separate process owns the named mutex; same-thread mutex recursion
        # would not test concurrent deployers.
        ready=self.root/'ready'
        code='import sys,time;sys.path.insert(0,'+repr(str(d.ROOT))+');from tools import deploy as d;from pathlib import Path;'+\
             'lease=d.installation_lock('+repr(str(self.target))+');lease.__enter__();Path('+repr(str(ready))+').touch();time.sleep(30)'
        process=subprocess.Popen([sys.executable,'-I','-B','-c',code])
        try:
            import time
            deadline=time.monotonic()+10
            while not ready.exists() and time.monotonic()<deadline:time.sleep(.05)
            self.assertTrue(ready.exists())
            with self.assertRaisesRegex(d.DeploymentError,'another deployment'):
                with d.installation_lock(self.target):pass
        finally:process.terminate();process.wait(timeout=10)

    def lock_file(self,path,share):
        k=ctypes.WinDLL('kernel32',use_last_error=True)
        k.CreateFileW.argtypes=[ctypes.c_wchar_p,ctypes.c_uint32,ctypes.c_uint32,ctypes.c_void_p,ctypes.c_uint32,ctypes.c_uint32,ctypes.c_void_p]
        k.CreateFileW.restype=ctypes.c_void_p;k.CloseHandle.argtypes=[ctypes.c_void_p]
        handle=k.CreateFileW(str(path),0x80000000,share,None,3,0x80,None)
        self.assertNotEqual(handle,ctypes.c_void_p(-1).value)
        return k,handle

    def test_actual_windows_locked_launcher_fails_before_changes(self):
        self.prepare();k,h=self.lock_file(self.target/'Voxen.exe',1)
        try:
            with self.assertRaisesRegex(d.DeploymentError,'launcher'):d.apply(self.tx,self.approved)
        finally:k.CloseHandle(h)
        self.assert_original()

    def test_actual_windows_file_locked_mid_update_rolls_back(self):
        self.prepare();held=[]
        def lock(tag,name):
            if tag=='before-file' and name=='backend/example.py':held.append(self.lock_file(self.target/name,1))
        try:
            with self.assertRaises(PermissionError):d.apply(self.tx,self.approved,event=lock)
        finally:
            for k,h in held:k.CloseHandle(h)
        self.assert_original();self.assertEqual(self.journal()['phase'],'rolled_back')

    def test_same_size_python_bytecode_is_not_reused(self):
        code='import sys;sys.path.insert(0,'+repr(str(self.target/'backend'))+');import example;print(example.VALUE)'
        self.assertEqual(subprocess.check_output([sys.executable,'-I','-c',code],text=True).strip(),'old')
        self.prepare();d.apply(self.tx,self.approved)
        self.assertEqual(subprocess.check_output([sys.executable,'-I','-c',code],text=True).strip(),'new')
        d.rollback(self.tx,self.approved)
        self.assertEqual(subprocess.check_output([sys.executable,'-I','-c',code],text=True).strip(),'old')

    def test_private_payload_and_traversal_rejected(self):
        for name in ('data/profile.sqlite3','models/weights.bin','backups/old.txt','runtime/python/python.exe',
                     '../escape.py','backend/../../data/secret.json','backend\\evil.py','backend/con.py','backend/secret.key'):
            with self.subTest(name=name),self.assertRaises(d.DeploymentError):d.app_path(name)

    def test_required_model_license_notice_is_allowed(self):
        self.assertEqual(d.app_path('licenses/third-party/models/Whisper.txt'),'licenses/third-party/models/Whisper.txt')

    def test_unknown_backend_file_blocks_plan(self):
        self.write(self.target,'backend/unknown.py',b'custom local code')
        with self.assertRaisesRegex(d.DeploymentError,'Unowned'):self.prepare()

    def test_new_file_cannot_overwrite_unowned_file(self):
        self.write(self.target,'frontend/dist/assets/new.js',b'custom local file')
        with self.assertRaisesRegex(d.DeploymentError,'Unowned'):self.prepare()

    def test_fixture_cannot_be_promoted_to_live_plan(self):
        with self.assertRaisesRegex(d.DeploymentError,'Fixture'):
            d.prepare(self.payload,self.target,self.tx,self.baseline,{'kind':'qa-fixture'},{'fixture':True})

    def test_qa_root_cannot_equal_target(self):
        with self.assertRaisesRegex(d.DeploymentError,'strictly inside'):
            d.prepare(self.payload,self.target,self.tx,self.baseline,{'kind':'qa-fixture'},{'fixture':True},self.target)

    def test_transaction_inside_installation_rejected(self):
        with self.assertRaises(d.DeploymentError):
            d.prepare(self.payload,self.target,self.target/'tx',self.baseline,{'kind':'qa-fixture'},{'fixture':True},self.root)

    def test_actual_junction_rejected(self):
        link=self.root/'linked';destination=self.root/'other';destination.mkdir()
        script='New-Item -ItemType Junction -Path $env:VOXEN_TEST_LINK -Target $env:VOXEN_TEST_DEST | Out-Null'
        subprocess.run(['powershell.exe','-NoProfile','-Command',script],env=dict(os.environ,VOXEN_TEST_LINK=str(link),VOXEN_TEST_DEST=str(destination)),check=True,capture_output=True)
        with self.assertRaisesRegex(d.DeploymentError,'links'):d.boundary(link/'file.py')

    def test_runtime_change_after_plan_is_rejected(self):
        p=self.write(self.target,'runtime/synthetic.dll',b'unchanged runtime')
        self.prepare();p.write_bytes(b'changed runtime')
        with self.assertRaisesRegex(d.DeploymentError,'runtime changed'):d.apply(self.tx,self.approved)
        self.assertEqual(p.read_bytes(),b'changed runtime')

    def test_private_change_during_failure_is_not_hidden_by_restore(self):
        self.prepare()
        def change(tag,name):
            if tag=='after-file-before-journal' and name=='Voxen.exe':
                (self.target/'data/settings.json').write_bytes(b'{"synthetic":"unexpected new data"}')
        with self.assertRaisesRegex(d.DeploymentError,'Private files changed'):d.apply(self.tx,self.approved,event=change)
        d.verify_files(self.target,{n:v for n,v in self.baseline.items() if n!='Voxen.exe'})
        self.assertEqual((self.target/'Voxen.exe').read_bytes(),self.new['Voxen.exe'])
        self.assertEqual((self.target/'data/settings.json').read_bytes(),b'{"synthetic":"unexpected new data"}')
        self.assertEqual(self.journal()['phase'],'rollback_failed')
        self.assertTrue((self.target/d.MARKER).exists())

    def test_failure_before_first_replacement_still_keeps_guard_on_failed_recovery(self):
        self.prepare()
        def fail(tag,name):
            if tag=='before-file' and name=='Voxen.exe':raise OSError('Interrupted first replacement')
        with patch.object(d,'run_probe',side_effect=d.DeploymentError('Baseline probe failed')):
            with self.assertRaisesRegex(d.DeploymentError,'Baseline probe failed'):
                d.apply(self.tx,self.approved,event=fail)
        self.assertEqual(self.journal()['phase'],'rollback_failed')
        self.assertEqual((self.target/'Voxen.exe').read_bytes(),self.new['Voxen.exe'])
        self.assertTrue((self.target/d.MARKER).exists())
        self.assertEqual(d.snapshot(self.target),self.private)
        d.rollback(self.tx,self.approved,recover=True)
        self.assert_original()

    def test_recovery_with_missing_launcher_installs_guard_then_restores_baseline(self):
        self.prepare();self.crash('apply','after-file-before-journal','Voxen.exe')
        os.replace(self.target/'Voxen.exe',self.tx/'quarantine'/'interrupted-launcher.exe')
        self.assertEqual(d.rollback(self.tx,self.approved,recover=True)['phase'],'rolled_back')
        self.assert_original()

    def test_manual_rollback_preserves_externally_modified_app_file(self):
        self.prepare();d.apply(self.tx,self.approved)
        p=self.target/'backend/example.py';p.write_bytes(b'local code edit after deployment')
        with self.assertRaisesRegex(d.DeploymentError,'outside this transaction'):d.rollback(self.tx,self.approved)
        self.assertEqual(p.read_bytes(),b'local code edit after deployment')
        self.assertEqual(d.snapshot(self.target),self.private)
        self.assertTrue((self.target/d.MARKER).exists())

    def test_foreign_marker_is_preserved(self):
        self.prepare();p=self.target/d.MARKER;p.write_text('foreign transaction\n')
        with self.assertRaisesRegex(d.DeploymentError,'Unfinished'):d.apply(self.tx,self.approved)
        self.assertEqual(p.read_text(),'foreign transaction\n')

    def test_dirty_git_is_not_a_production_source(self):
        with patch.object(d.subprocess,'check_output',side_effect=['a'*40,' M file.py\n']):
            with self.assertRaisesRegex(d.DeploymentError,'clean reviewed'):d.git_provenance(self.root,'a'*40)

    def test_non_git_provenance_is_not_live_authorization(self):
        with self.assertRaisesRegex(d.DeploymentError,'Git provenance'):
            d.prepare(self.payload,self.target,self.tx,self.baseline,{'kind':'unreviewed'}, {'native':True})

    def test_actual_windows_denied_write_directory_rolls_back(self):
        self.prepare();folder=self.target/'backend';saved=self.root/'acl.txt'
        before='''$p=$env:VOXEN_ACL_TEST; $a=Get-Acl -LiteralPath $p; $a.Sddl | Set-Content -LiteralPath $env:VOXEN_ACL_SAVE; $r=New-Object System.Security.AccessControl.FileSystemAccessRule([System.Security.Principal.WindowsIdentity]::GetCurrent().User,'Write','ContainerInherit,ObjectInherit','None','Deny'); $a.AddAccessRule($r); Set-Acl -LiteralPath $p -AclObject $a'''
        after='''$p=$env:VOXEN_ACL_TEST; $a=Get-Acl -LiteralPath $p; $a.SetSecurityDescriptorSddlForm((Get-Content -LiteralPath $env:VOXEN_ACL_SAVE -Raw).Trim()); Set-Acl -LiteralPath $p -AclObject $a'''
        env=dict(os.environ,VOXEN_ACL_TEST=str(folder),VOXEN_ACL_SAVE=str(saved),
                 PSModulePath=str(Path(os.environ['WINDIR'])/'System32/WindowsPowerShell/v1.0/Modules'))
        def deny(tag,name):
            if tag=='before-file' and name=='backend/example.py':
                subprocess.run(['powershell.exe','-NoProfile','-Command',before],env=env,check=True,capture_output=True)
        try:
            with self.assertRaises(PermissionError):d.apply(self.tx,self.approved,event=deny)
        finally:
            if saved.exists():subprocess.run(['powershell.exe','-NoProfile','-Command',after],env=env,check=True,capture_output=True)
        self.assert_original();self.assertEqual(self.journal()['phase'],'rolled_back')

    def test_native_timeout_kills_owned_grandchild_and_rolls_back(self):
        # A deliberately hanging external probe, admitted to the same Windows
        # job as the real harness, creates a real descendant process.
        worker=self.root/'hanging_probe.py';pids=self.root/'qa-pids.json'
        body='''import runpy,sys,os,json,subprocess,time
from pathlib import Path
runpy.run_path(HARNESS,run_name='admission_only')
target=sys.argv[sys.argv.index('--target')+1];output=Path(sys.argv[sys.argv.index('--output')+1])
if '--rollback' in sys.argv:
 output.write_text(json.dumps({'ok':True,'target':target}));sys.exit(0)
child=subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(60)'])
Path(PIDS).write_text(json.dumps([os.getpid(),child.pid]))
time.sleep(60)
'''.replace('HARNESS',repr(str(d.ROOT/'tests/native_deploy.py'))).replace('PIDS',repr(str(pids)))
        worker.write_text(body,encoding='utf-8')
        self.approved=d.prepare(self.payload,self.target,self.tx,self.baseline,{'kind':'qa-fixture'},
                                {'native':True,'harness':str(worker),'sha256':d.sha(worker),'python':sys.executable,'timeout':2},self.root)
        with self.assertRaisesRegex(d.DeploymentError,'timed out'):d.apply(self.tx,self.approved)
        self.assert_original();self.assertEqual(self.journal()['phase'],'rolled_back')
        self.assertTrue(pids.exists())
        k=ctypes.WinDLL('kernel32',use_last_error=True)
        k.OpenProcess.argtypes=[ctypes.c_uint32,ctypes.c_bool,ctypes.c_uint32];k.OpenProcess.restype=ctypes.c_void_p
        k.GetExitCodeProcess.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_uint32)];k.CloseHandle.argtypes=[ctypes.c_void_p]
        for pid in json.loads(pids.read_text()):
            handle=k.OpenProcess(0x1000,False,pid)
            if handle:
                code=ctypes.c_uint32();k.GetExitCodeProcess(handle,ctypes.byref(code));k.CloseHandle(handle)
                self.assertNotEqual(code.value,259,'QA descendant survived the timeout')

    def test_hot_sqlite_journal_is_not_opened_or_modified(self):
        p=self.write(self.target,'data/profile.sqlite3-wal',b'synthetic nonempty journal')
        with self.assertRaisesRegex(d.DeploymentError,'checkpoint'):self.prepare()
        self.assertEqual(p.read_bytes(),b'synthetic nonempty journal')

    def test_payload_must_not_be_sourced_from_private_installation(self):
        inner=self.target/'data/payload';inner.mkdir()
        (inner/'Voxen.exe').write_bytes(b'synthetic')
        with self.assertRaisesRegex(d.DeploymentError,'outside'):
            d.prepare(inner,self.target,self.tx,self.baseline,{'kind':'qa-fixture'},{'fixture':True},self.root)

    def test_device_and_alternate_stream_roots_rejected(self):
        for name in ('folder:stream','con','trailing.','trailing '):
            with self.subTest(name=name),self.assertRaisesRegex(d.DeploymentError,'path component'):
                d.boundary(self.root/name)

    def test_failed_rollback_probe_keeps_guard_launcher_until_recovery(self):
        self.prepare()
        with patch.object(d,'run_probe',side_effect=[d.DeploymentError('New probe failed'),d.DeploymentError('Baseline probe failed')]):
            with self.assertRaisesRegex(d.DeploymentError,'Baseline probe failed'):d.apply(self.tx,self.approved)
        self.assertEqual(self.journal()['phase'],'rollback_failed')
        self.assertTrue((self.target/d.MARKER).exists())
        self.assertEqual((self.target/'Voxen.exe').read_bytes(),self.new['Voxen.exe'])
        for name,pin in self.baseline.items():
            if name!='Voxen.exe':self.assertEqual(d.fingerprint(self.target/name),pin)
        self.assertEqual(d.snapshot(self.target),self.private)
        d.rollback(self.tx,self.approved,recover=True);self.assert_original()


if __name__ == '__main__':
    unittest.main()
