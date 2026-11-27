"""Local, code-only Windows deployments. No downloads, Git writes or data restore.

The approved SHA-256 seals a prepared manifest. Production plans require a clean
Git commit and a native probe; fixture probes are restricted to explicit QA roots.
"""
import argparse
from contextlib import closing, contextmanager
import ctypes
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
MARKER = '.voxen-deploying'
PRIVATE = ('data', 'models', 'backups')
TOP = {'Voxen.exe', 'bootstrap.py', 'desktop.py', 'VERSION', 'voxen.ico',
       'LICENSE', 'NOTICE', 'SECURITY.md'}
COMPATIBILITY = ('requirements.txt', 'requirements.lock.txt', 'requirements-build.lock.txt',
                 'licenses/runtime-files.json', 'licenses/runtime-sources.json',
                 'backend/legacy/core.py', 'backend/model_catalog.json')
TERMINAL = {'committed', 'rolled_back'}


class DeploymentError(ValueError):
    pass


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def fingerprint(path):
    path = Path(path)
    return {'bytes': path.stat().st_size, 'sha256': sha(path)} if path.is_file() else None


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8') + b'\n'


def durable(path, body):
    path = Path(path)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    with temporary.open('xb') as stream:
        stream.write(body)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def save(path, value):
    durable(path, canonical(value))


def boundary(path):
    raw = Path(path)
    components = raw.parts[1:] if raw.anchor else raw.parts
    if (raw.drive and not raw.is_absolute()) or any(
            ':' in p or p.endswith((' ', '.')) or
            re.match(r'^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)', p, re.I)
            for p in components):
        raise DeploymentError('Device/alternate-stream/ambiguous path component.')
    path = Path(os.path.abspath(path))
    if str(path).startswith(('\\\\', '//')):
        raise DeploymentError('UNC/device paths are not deployment roots.')
    if any(':' in p or p.endswith((' ', '.')) or
           re.match(r'^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)', p, re.I)
           for p in path.parts[1:]):
        raise DeploymentError('Device/alternate-stream/ambiguous path component.')
    for ancestor in (path, *path.parents):
        if ancestor.is_symlink() or ancestor.is_junction():
            raise DeploymentError('Deployment paths must not traverse links.')
    return path


def relative(name):
    if not isinstance(name, str) or '\\' in name or ':' in name:
        raise DeploymentError('Invalid deployment path.')
    parts = PurePosixPath(name).parts
    if not parts or str(PurePosixPath(name)) != name or any(
            p in ('.', '..') or p.endswith((' ', '.')) or
            re.match(r'^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)', p, re.I) for p in parts):
        raise DeploymentError('Unsafe deployment path.')
    if PurePosixPath(name).is_absolute():
        raise DeploymentError('Deployment members must be relative.')
    return parts


def app_path(name):
    parts = relative(name)
    if parts[0].lower() in (*PRIVATE, 'runtime') or any(
            p.lower() in ('.git', '__pycache__', 'node_modules') for p in parts):
        raise DeploymentError('Private/runtime/cache path in app write-set: ' + name)
    if any(p.lower().startswith('.env') for p in parts) or Path(name).suffix.lower() in (
            '.key', '.sqlite', '.sqlite3', '.db', '.gguf', '.safetensors'):
        raise DeploymentError('Private payload member: ' + name)
    allowed = (name in TOP or
               (name.startswith('backend/') and Path(name).suffix in ('.py', '.json')) or
               name.startswith('frontend/dist/') or name.startswith('licenses/') or
               name.startswith('docs/licenses/') or name in {
                   'docs/README.md', 'docs/BUILD.md', 'docs/LICENSES.md', 'docs/DEPENDENCIES.md',
                   'docs/LICENSING.md', 'docs/INSTALL.md', 'docs/SYSTEM_REQUIREMENTS.md', 'docs/MODELS.md'})
    if not allowed:
        raise DeploymentError('Member is outside the app allowlist: ' + name)
    return name


def member(root, name):
    relative(name)
    path = boundary(Path(root) / name)
    if not path.is_relative_to(boundary(root)):
        raise DeploymentError('Member escaped its root.')
    return path


def snapshot(root):
    result = {}
    for folder in PRIVATE:
        base = member(root, folder)
        if not base.exists():
            continue
        for directory, dirs, files in os.walk(base, followlinks=False):
            for name in dirs:
                boundary(Path(directory) / name)
            for name in files:
                path = boundary(Path(directory) / name)
                result[path.relative_to(root).as_posix()] = fingerprint(path)
    return result


def schema(root):
    path = member(root, 'data/profile.sqlite3')
    if not path.exists():
        return None
    if any(Path(str(path)+suffix).exists() and Path(str(path)+suffix).stat().st_size
           for suffix in ('-wal', '-journal')):
        raise DeploymentError('Close the application and checkpoint its database before planning; no journal is modified here.')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise DeploymentError('The private database did not pass read-only integrity checking.')
        rows = db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall()
        version = db.execute('PRAGMA user_version').fetchone()[0]
    return hashlib.sha256(canonical({'schema': rows, 'version': version})).hexdigest()


def runtime_snapshot(root):
    result = {}
    base = member(root, 'runtime')
    if base.exists():
        for path in base.rglob('*'):
            boundary(path)
            if (path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc' and
                    path.name != 'msvcp140-a4c2229bdc2a2a630acdc095b4d86008.dll'):
                result[path.relative_to(base).as_posix()] = fingerprint(path)
    return result


def verify_runtime(root, expected):
    if runtime_snapshot(root) != expected:
        raise DeploymentError('Installed runtime changed; no SDK/runtime restore is attempted.')


def mutex_name(root):
    key = str(boundary(root)).rstrip('\\/').lower().encode('utf-8')
    return 'Local\\Voxen-Deploy-' + hashlib.sha256(key).hexdigest()


@contextmanager
def installation_lock(root):
    if os.name != 'nt':
        raise DeploymentError('Deployment mutation is supported on Windows only.')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.ReleaseMutex.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateMutexW(None, False, mutex_name(root))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    owned = False
    try:
        state = kernel.WaitForSingleObject(handle, 0)
        if state not in (0, 0x80):
            raise DeploymentError('Voxen or another deployment is using this installation.')
        owned = True
        yield
    finally:
        if owned:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


@contextmanager
def executable_lock(root):
    """Block an old launcher's new readers, allowing its atomic replacement."""
    path = member(root, 'Voxen.exe')
    if not path.exists():
        yield lambda: None
        return
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                  ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.CreateFileW(str(path), 0x80000000, 4, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise DeploymentError('Cannot exclusively gate the existing launcher; close Voxen first.')
    import msvcrt
    descriptor = msvcrt.open_osfhandle(int(handle), os.O_RDONLY)
    def release():
        nonlocal descriptor
        if descriptor is not None:
            os.close(descriptor)
            descriptor = None
    try:
        with os.fdopen(descriptor, 'rb', closefd=False) as stream:
            value = hashlib.file_digest(stream, 'sha256').hexdigest()
            release.fingerprint = {'bytes': stream.tell(), 'sha256': value}
        assert_no_processes(root)
        yield release
    finally:
        release()


def assert_no_processes(root):
    script = ('Get-CimInstance Win32_Process | Select-Object ProcessId,ExecutablePath,CommandLine | '
              'ConvertTo-Json -Compress')
    result = subprocess.run(['powershell.exe', '-NoProfile', '-Command', script],
                            capture_output=True, text=True, timeout=30,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise DeploymentError('Cannot verify that the installation is stopped.')
    rows = json.loads(result.stdout or '[]')
    if isinstance(rows, dict):
        rows = [rows]
    prefix = str(boundary(root)).lower().rstrip('\\') + '\\'
    for row in rows:
        if row['ProcessId'] == os.getpid():
            continue
        executable = (row.get('ExecutablePath') or '').lower()
        command = (row.get('CommandLine') or '').lower().replace('/', '\\')
        if executable.startswith(prefix) or prefix in command:
            # Do not expose command lines: they may contain user credentials.
            raise DeploymentError('An installation process is still running (PID %s).' % row['ProcessId'])


def verify_files(root, values):
    for name, expected in values.items():
        app_path(name)
        if fingerprint(member(root, name)) != expected:
            raise DeploymentError('App integrity mismatch: ' + name)


def compatibility(root):
    return {name: fingerprint(member(root, name)) for name in COMPATIBILITY}


def inventory_app(root, values):
    """Never silently retire unknown Python or compiled frontend files."""
    for folder in ('backend', 'frontend/dist'):
        base = member(root, folder)
        if not base.exists():
            continue
        for path in base.rglob('*'):
            boundary(path)
            if not path.is_file():
                continue
            name = path.relative_to(root).as_posix()
            if '__pycache__' in path.parts and path.suffix == '.pyc':
                continue
            if name not in values:
                raise DeploymentError('Unowned file in replaceable app group: ' + name)


def prepare(payload, target, transaction, baseline, provenance, probe, qa_root=None):
    """Prepare outside target. The returned manifest SHA is the apply approval pin."""
    payload, target, tx = map(boundary, (payload, target, transaction))
    if (tx.exists() or tx.is_relative_to(target) or tx.is_relative_to(payload) or
            payload == target or target.is_relative_to(payload) or payload.is_relative_to(target)):
        raise DeploymentError('Transaction must be new and outside the installation.')
    if tx.drive.lower() != target.drive.lower():
        raise DeploymentError('Transaction and installation must share a volume.')
    scope = boundary(qa_root) if qa_root else None
    if scope and (target == scope or not target.is_relative_to(scope)):
        raise DeploymentError('QA target must be strictly inside its QA root.')
    if provenance.get('kind') == 'qa-fixture' and not scope:
        raise DeploymentError('Fixture manifests cannot target a real installation.')
    if not scope and (provenance.get('kind') != 'git' or not probe.get('native')):
        raise DeploymentError('Live plans require Git provenance and a native probe.')
    before = {app_path(name): value for name, value in baseline.items()}
    if 'Voxen.exe' not in before:
        raise DeploymentError('Code-only deployment requires an existing launcher baseline.')
    if len({n.lower() for n in before}) != len(before):
        raise DeploymentError('Case-colliding baseline members.')
    verify_files(target, before)
    inventory_app(target, before)
    incoming = {}
    for path in payload.rglob('*'):
        boundary(path)
        if path.is_file():
            name = app_path(path.relative_to(payload).as_posix())
            incoming[name] = fingerprint(path)
    if not incoming or 'Voxen.exe' not in incoming:
        raise DeploymentError('Payload is incomplete.')
    if len({n.lower() for n in set(before) | set(incoming)}) != len(set(before) | set(incoming)):
        raise DeploymentError('Case-colliding app members.')
    for name in set(incoming) - set(before):
        if member(target, name).exists():
            raise DeploymentError('New app file would overwrite an unowned file: ' + name)
    required = sum(v['bytes'] for v in incoming.values()) + sum(v['bytes'] for v in before.values()) + 16 * 1024**2
    if shutil.disk_usage(target).free < required:
        raise DeploymentError('Insufficient free space for staging and rollback.')
    tx.mkdir(parents=True)
    for folder in ('staged', 'backup', 'retired', 'quarantine'):
        (tx / folder).mkdir()
    for name, expected in incoming.items():
        dest = member(tx / 'staged', name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(payload / name, dest)
        if fingerprint(dest) != expected:
            raise DeploymentError('Staged copy failed verification: ' + name)
    identifier = uuid.uuid4().hex
    manifest = {'format': 1, 'id': identifier, 'target': str(target), 'transaction': str(tx),
                'qa_root': str(scope) if scope else None, 'provenance': provenance, 'probe': probe,
                'before': before, 'after': incoming, 'compatibility': compatibility(target),
                'private': snapshot(target), 'database_schema': schema(target), 'required_free_bytes': required,
                'runtime': runtime_snapshot(target),
                'runtime_modified': False, 'database_migration': False,
                'order': ['Voxen.exe'] + sorted((set(before) | set(incoming)) - {'Voxen.exe'})}
    save(tx / 'manifest.json', manifest)
    save(tx / 'journal.json', {'format': 1, 'id': identifier, 'phase': 'prepared', 'operations': []})
    return sha(tx / 'manifest.json')


def load(transaction, approved):
    tx = boundary(transaction)
    if not re.fullmatch('[0-9a-f]{64}', approved or '') or sha(tx / 'manifest.json') != approved:
        raise DeploymentError('Explicit manifest SHA-256 approval is missing or mismatched.')
    manifest = json.loads((tx / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('format') != 1 or boundary(manifest['transaction']) != tx:
        raise DeploymentError('Invalid transaction format/location.')
    target = boundary(manifest['target'])
    if tx.is_relative_to(target) or tx.drive.lower() != target.drive.lower():
        raise DeploymentError('Unsafe transaction boundary.')
    if manifest['qa_root']:
        scope = boundary(manifest['qa_root'])
        if target == scope or not target.is_relative_to(scope):
            raise DeploymentError('QA boundary mismatch.')
    elif manifest['provenance'].get('kind') != 'git' or not manifest['probe'].get('native'):
        raise DeploymentError('A live transaction cannot use fixture provenance/probes.')
    for table in ('before', 'after'):
        for name, value in manifest[table].items():
            app_path(name)
            if not isinstance(value, dict) or not re.fullmatch('[0-9a-f]{64}', value.get('sha256', '')) or value.get('bytes', -1) < 0:
                raise DeploymentError('Invalid app fingerprint.')
    names = set(manifest['before']) | set(manifest['after'])
    if len({n.lower() for n in names}) != len(names):
        raise DeploymentError('Case-colliding manifest members.')
    expected_order = ['Voxen.exe'] + sorted((set(manifest['before']) | set(manifest['after'])) - {'Voxen.exe'})
    if manifest['order'] != expected_order or not re.fullmatch('[0-9a-f]{32}', manifest['id']):
        raise DeploymentError('Invalid operation order or transaction ID.')
    journal = json.loads((tx / 'journal.json').read_text(encoding='utf-8'))
    if journal['id'] != manifest['id']:
        raise DeploymentError('Journal/manifest mismatch.')
    return tx, target, manifest, journal


def checkpoint(tx, journal, phase=None, **values):
    if phase:
        journal['phase'] = phase
    journal.update(values)
    journal['updated_utc'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
    save(tx / 'journal.json', journal)


def replace(source, destination, identifier):
    destination = boundary(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name('.voxen-' + identifier + '-' + destination.name + '.tmp')
    boundary(temporary)
    old_mtime = destination.stat().st_mtime_ns if destination.exists() else 0
    with Path(source).open('rb') as src, temporary.open('xb') as dst:
        shutil.copyfileobj(src, dst)
        dst.flush()
        os.fsync(dst.fileno())
    if destination.suffix == '.py':
        # -B prevents writes, not reads, of pyc. Distinct timestamp seconds
        # invalidate old same-size bytecode even during rapid redeploy/rollback.
        stamp = max(time.time_ns(), old_mtime + 2_000_000_000)
        os.utime(temporary, ns=(stamp, stamp))
    os.replace(temporary, destination)


def marker(target, manifest, token):
    path = member(target, MARKER)
    value = '\n'.join((manifest['id'], 'evidence/deploy-' + manifest['id'],
                       hashlib.sha256(token.encode()).hexdigest())) + '\n'
    if path.exists():
        lines = path.read_text(encoding='utf-8').splitlines()
        if not lines or lines[0] != manifest['id']:
            raise DeploymentError('An unresolved deployment marker belongs to another transaction.')
    durable(path, value.encode('utf-8'))


def unmark(target, manifest):
    path = member(target, MARKER)
    if path.exists():
        if path.read_text(encoding='utf-8').splitlines()[0] != manifest['id']:
            raise DeploymentError('Cannot remove another transaction marker.')
        path.unlink()


def run_probe(tx, target, manifest, token, rollback=False):
    spec = manifest['probe']
    if spec.get('fixture'):
        if not manifest['qa_root'] or manifest['provenance'].get('kind') != 'qa-fixture':
            raise DeploymentError('Fixture probes are QA-only.')
        if spec.get('fail') and not rollback:
            raise DeploymentError('Synthetic QA probe failed.')
        return {'ok': True, 'fixture_only': True}
    harness = boundary(spec['harness'])
    if sha(harness) != spec['sha256']:
        raise DeploymentError('Native harness changed after manifest approval.')
    output = tx / ('rollback-probe.json' if rollback else 'probe.json')
    env = dict(os.environ, VOXEN_DEPLOY_QA_TOKEN=token,
               VOXEN_QA_DATA_DIR='evidence/deploy-' + manifest['id'], PYTHONDONTWRITEBYTECODE='1')
    args = [spec['python'], '-I', '-B', '-X', 'utf8', str(harness), '--target', str(target),
            '--output', str(output)] + (['--rollback'] if rollback else [])
    with ProbeJob() as job:
        env['VOXEN_DEPLOY_READY_EVENT'] = job.event_name
        process = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        job.assign(process)
        try:
            stdout, stderr = process.communicate(timeout=min(int(spec.get('timeout', 120)), 180))
        except subprocess.TimeoutExpired as error:
            job.close()
            process.communicate(timeout=10)
            raise DeploymentError('Native validation timed out.') from error
    if process.returncode or not output.is_file():
        (tx / 'native-probe-error.log').write_bytes(stdout + stderr)
        raise DeploymentError('Native validation failed; inspect the private QA result.')
    report = json.loads(output.read_text(encoding='utf-8'))
    if report.get('ok') is not True or report.get('target') != str(target):
        raise DeploymentError('Native probe did not attest this installation.')
    return report


class ProbeJob:
    """A waiting harness is admitted only after its kill-on-close job is set."""
    def __enter__(self):
        from backend.processes import Limits
        from ctypes import wintypes as w
        self.kernel = k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
        k.CreateJobObjectW.restype = w.HANDLE
        k.CreateEventW.argtypes = [ctypes.c_void_p, w.BOOL, w.BOOL, w.LPCWSTR]
        k.CreateEventW.restype = w.HANDLE
        k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
        k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        k.SetEvent.argtypes = [w.HANDLE]
        k.CloseHandle.argtypes = [w.HANDLE]
        self.handle = k.CreateJobObjectW(None, None)
        self.event_name = 'Local\\Voxen-QA-' + uuid.uuid4().hex
        self.event = k.CreateEventW(None, True, False, self.event_name)
        limits = Limits()
        limits.basic.flags = 0x2000
        if not self.handle or not self.event or not k.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            self.close()
            raise ctypes.WinError(ctypes.get_last_error())
        return self

    def assign(self, process):
        if not self.kernel.AssignProcessToJobObject(self.handle, int(process._handle)):
            process.terminate()
            process.wait(timeout=10)
            raise DeploymentError('Cannot isolate the native QA process tree.')
        self.kernel.SetEvent(self.event)

    def close(self):
        for name in ('handle', 'event'):
            handle = getattr(self, name, None)
            if handle:
                self.kernel.CloseHandle(handle)
                setattr(self, name, None)

    def __exit__(self, *_):
        self.close()


def backup(tx, target, manifest):
    for name, expected in manifest['before'].items():
        dest = member(tx / 'backup', name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and fingerprint(dest) != expected:
            raise DeploymentError('Rollback backup is corrupt: ' + name)
        if not dest.exists():
            shutil.copyfile(member(target, name), dest)
    verify_files(tx / 'backup', manifest['before'])


def rollback_locked(tx, target, manifest, journal, token, automatic=False, event=None, release_gate=None):
    previous_phase = journal['phase']
    expected_private = snapshot(target) if previous_phase == 'committed' else manifest['private']
    if schema(target) != manifest['database_schema']:
        raise DeploymentError('Database schema changed; automatic code downgrade is not approved.')
    marker(target, manifest, token)
    checkpoint(tx, journal, 'rolling_back')
    try:
        verify_files(tx / 'backup', manifest['before'])
        executable = member(target, 'Voxen.exe')
        current = (getattr(release_gate, 'fingerprint', None) if release_gate else fingerprint(executable))
        if current != manifest['after']['Voxen.exe']:
            if current not in (None, manifest['before']['Voxen.exe']) and not automatic:
                raise DeploymentError('App file changed outside this transaction: Voxen.exe')
            guard = tx / 'staged' / 'Voxen.exe'
            if fingerprint(guard) != manifest['after']['Voxen.exe']:
                raise DeploymentError('Staged launch guard is corrupt.')
            if executable.exists():
                os.replace(executable, tx / 'quarantine' / (uuid.uuid4().hex + '-launcher.exe'))
            replace(guard, executable, manifest['id'])
        # Keep the new guard until the restored backend has passed native QA.
        # A pre-deployment launcher may not understand the persistent marker.
        order = [n for n in reversed(manifest['order']) if n != 'Voxen.exe']
        for name in order:
            path = member(target, name)
            old = manifest['before'].get(name)
            now = fingerprint(path)
            temporary = path.with_name('.voxen-' + manifest['id'] + '-' + path.name + '.tmp')
            boundary(temporary)
            if temporary.exists():
                saved = tx / 'quarantine' / (uuid.uuid4().hex + '.partial')
                os.replace(temporary, saved)
            if now == old:
                continue
            if now is not None and now != manifest['after'].get(name) and not automatic:
                raise DeploymentError('App file changed outside this transaction: ' + name)
            if now is not None:
                saved = member(tx / 'quarantine' / uuid.uuid4().hex, name)
                saved.parent.mkdir(parents=True, exist_ok=True)
                os.replace(path, saved)
            if old is not None:
                replace(member(tx / 'backup', name), path, manifest['id'])
            if event:
                event('rollback-file', name)
        verify_files(target, {n:v for n,v in manifest['before'].items() if n != 'Voxen.exe'})
        for name in set(manifest['after']) - set(manifest['before']):
            if member(target, name).exists():
                raise DeploymentError('New app member remained after rollback: ' + name)
        if release_gate:
            release_gate()
        run_probe(tx, target, manifest, token, rollback=True)
        verify_runtime(target, manifest['runtime'])
        if snapshot(target) != expected_private:
            raise DeploymentError('Private files changed; they were NOT restored or overwritten.')
        # Only after verification may an unaware old launcher return. If its
        # installation fails, preserve the guarded launcher or an absent path,
        # rather than exposing an unverified mixed installation.
        executable = member(target, 'Voxen.exe')
        temporary = executable.with_name('.voxen-' + manifest['id'] + '-Voxen.exe.tmp')
        if temporary.exists():
            os.replace(temporary, tx / 'quarantine' / (uuid.uuid4().hex + '.partial'))
        if fingerprint(executable) != manifest['before']['Voxen.exe']:
            if executable.exists():
                os.replace(executable, tx / 'quarantine' / (uuid.uuid4().hex + '-launcher.exe'))
            replace(tx / 'backup' / 'Voxen.exe', executable, manifest['id'])
        if event:
            event('rollback-file', 'Voxen.exe')
        verify_files(target, manifest['before'])
        checkpoint(tx, journal, 'rolled_back', private_files_unchanged=True)
        unmark(target, manifest)
        return journal
    except BaseException:
        checkpoint(tx, journal, 'rollback_failed')
        raise


def apply(transaction, approved, event=None):
    tx, target, manifest, journal = load(transaction, approved)
    with installation_lock(target):
        if journal['phase'] == 'committed':
            verify_files(target, manifest['after'])
            unmark(target, manifest)
            return journal
        if journal['phase'] != 'prepared':
            raise DeploymentError('Transaction is not prepared; use recover or a new plan.')
        if member(target, MARKER).exists():
            raise DeploymentError('Unfinished deployment exists; recover it first.')
        verify_files(tx / 'staged', manifest['after'])
        verify_files(target, manifest['before'])
        inventory_app(target, manifest['before'])
        if compatibility(target) != manifest['compatibility'] or snapshot(target) != manifest['private']:
            raise DeploymentError('Installation/private baseline changed after planning.')
        if schema(target) != manifest['database_schema']:
            raise DeploymentError('Database schema changed after planning.')
        verify_runtime(target, manifest['runtime'])
        if shutil.disk_usage(target).free < manifest['required_free_bytes']:
            raise DeploymentError('Insufficient free space before deployment.')
        token = secrets.token_hex(32)
        backup(tx, target, manifest)
        try:
            with executable_lock(target) as gate:
                if getattr(gate, 'fingerprint', None) != manifest['before'].get('Voxen.exe'):
                    raise DeploymentError('Launcher changed while acquiring its launch gate.')
                verify_files(target, {n:v for n,v in manifest['before'].items() if n != 'Voxen.exe'})
                if snapshot(target) != manifest['private']:
                    raise DeploymentError('Private files changed before the launch gate.')
                marker(target, manifest, token)
                checkpoint(tx, journal, 'applying')
                for name in manifest['order']:
                    checkpoint(tx, journal, intent=name)
                    if event:
                        event('before-file', name)
                    path = member(target, name)
                    if name in manifest['after']:
                        if name == 'Voxen.exe' and path.exists():
                            # MoveFileEx(REPLACE_EXISTING) cannot replace this
                            # read-gated inode on Windows. Rename it away while
                            # its existing handle still prevents an old launch,
                            # then install the already marker-aware launcher.
                            os.rename(path, tx / 'retired' / 'Voxen.exe')
                        replace(member(tx / 'staged', name), path, manifest['id'])
                    elif path.exists():
                        retired = member(tx / 'retired', name)
                        retired.parent.mkdir(parents=True, exist_ok=True)
                        os.replace(path, retired)
                    if event:
                        event('after-file-before-journal', name)
                    journal['operations'].append(name)
                    checkpoint(tx, journal, intent=None)
                verify_files(target, manifest['after'])
                inventory_app(target, manifest['after'])
                checkpoint(tx, journal, 'checking')
                # Release the old inode's read gate before a genuine QA launch;
                # the new launcher now enforces the marker and named mutex.
        except BaseException as error:
            if journal['phase'] != 'prepared':
                checkpoint(tx, journal, failure=type(error).__name__)
                rollback_locked(tx, target, manifest, journal, token, automatic=True)
            raise
        try:
            run_probe(tx, target, manifest, token)
            verify_files(target, manifest['after'])
            verify_runtime(target, manifest['runtime'])
            if snapshot(target) != manifest['private']:
                raise DeploymentError('Private files changed during QA; no private restore was attempted.')
            checkpoint(tx, journal, 'committed', private_files_unchanged=True)
            unmark(target, manifest)
            return journal
        except BaseException as error:
            checkpoint(tx, journal, failure=type(error).__name__)
            rollback_locked(tx, target, manifest, journal, token, automatic=True)
            raise


def rollback(transaction, approved, recover=False, event=None):
    tx, target, manifest, journal = load(transaction, approved)
    with installation_lock(target):
        if journal['phase'] == 'rolled_back':
            verify_files(target, manifest['before'])
            return journal
        if recover and journal['phase'] in ('prepared', 'committed'):
            verify_files(target, manifest['before' if journal['phase'] == 'prepared' else 'after'])
            unmark(target, manifest)
            return journal
        assert_no_processes(target)
        with executable_lock(target) as release:
            # Held only to close the first-launch race; the same guard marker
            # remains while old app files and, finally, its launcher return.
            return rollback_locked(tx, target, manifest, journal, secrets.token_hex(32),
                                   automatic=recover, event=event, release_gate=release)


def build_receipt(root, build):
    root, build = map(boundary, (root, build))
    result = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root, capture_output=True, text=True)
    commit = result.stdout.strip() if result.returncode == 0 else None
    names = subprocess.run(['git', 'ls-files', '-z'], cwd=root, capture_output=True).stdout.split(b'\0') if commit else []
    inputs = {n.decode('utf-8'): fingerprint(root / n.decode('utf-8')) for n in names if n}
    outputs = {'Voxen.exe': fingerprint(build / 'Voxen.exe')}
    outputs.update({p.relative_to(build).as_posix(): fingerprint(p)
                    for p in (build / 'frontend/dist').rglob('*') if p.is_file()})
    clean = bool(commit) and not subprocess.check_output(['git', 'status', '--porcelain=v1', '--untracked-files=all'], cwd=root)
    receipt = {'format': 1, 'commit': commit, 'clean': clean, 'inputs': inputs, 'outputs': outputs}
    save(build / 'DEPLOY_BUILD.json', receipt)
    return receipt


def git_provenance(root, commit):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=root, text=True).strip()
    if not re.fullmatch('[0-9a-f]{40}', commit or '') or git('rev-parse', 'HEAD') != commit:
        raise DeploymentError('The exact source commit is required.')
    if git('status', '--porcelain=v1', '--untracked-files=all'):
        raise DeploymentError('Deployment requires a clean reviewed Git checkout.')
    return {'kind': 'git', 'checkout': str(boundary(root)), 'commit': commit}


def plan(root, build, target, transaction, baseline, runtime, commit, qa_root=None):
    root, build, target, tx, runtime = map(boundary, (root, build, target, transaction, runtime))
    provenance = git_provenance(root, commit)
    if tx.is_relative_to(root) or tx.exists():
        raise DeploymentError('Private transactions must be new and outside the source checkout.')
    sys.path.insert(0, str(root))
    from tools.check_licenses import check
    from tools.release import portable, validate_text
    receipt = json.loads((build / 'DEPLOY_BUILD.json').read_text(encoding='utf-8'))
    if receipt.get('commit') != commit or not receipt.get('clean'):
        raise DeploymentError('Build receipt does not attest the reviewed source commit.')
    tracked = {n for n in subprocess.check_output(['git', 'ls-files', '-z'], cwd=root).decode('utf-8').split('\0') if n}
    if set(receipt['inputs']) != tracked:
        raise DeploymentError('Build receipt source inventory is incomplete.')
    compiled = {'Voxen.exe'} | {p.relative_to(build).as_posix() for p in (build / 'frontend/dist').rglob('*') if p.is_file()}
    if set(receipt['outputs']) != compiled:
        raise DeploymentError('Build output inventory differs from its receipt.')
    for name, expected in receipt['inputs'].items():
        if fingerprint(member(root, name)) != expected:
            raise DeploymentError('Build source changed: ' + name)
    for name, expected in receipt['outputs'].items():
        app_path(name)
        if fingerprint(member(build, name)) != expected:
            raise DeploymentError('Compiled output differs from its build receipt: ' + name)
    check(root, publication=True, scope='source')
    # The private installed runtime is only read and verified. This is not a
    # public binary packaging approval and never clears its NVIDIA blockers.
    check(root, runtime=runtime, check_runtime=True)
    for name in COMPATIBILITY:
        if fingerprint(root / name) != fingerprint(target / name):
            raise DeploymentError('Code-only compatibility boundary changed: ' + name)
    entries = [(app_path(name), path) for name, path in portable(root, build, runtime)
               if not name.startswith('runtime/')]
    validate_text(entries)
    payload = tx.with_name(tx.name + '-payload')
    if payload.exists():
        raise DeploymentError('Payload output already exists.')
    payload.mkdir(parents=True)
    for name, path in entries:
        dest = member(payload, name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
    harness = root / 'tests/native_deploy.py'
    probe = {'native': True, 'harness': str(harness), 'sha256': sha(harness),
             'python': str(runtime / 'python/python.exe'), 'timeout': 150}
    result = prepare(payload, target, tx, baseline, provenance, probe, qa_root)
    if git_provenance(root, commit) != provenance:
        raise DeploymentError('Source changed while planning.')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    command = sub.add_parser('build-receipt')
    command.add_argument('--source', type=Path, required=True)
    command.add_argument('--build', type=Path, required=True)
    command = sub.add_parser('plan')
    for name in ('source', 'build', 'target', 'transaction', 'baseline', 'runtime'):
        command.add_argument('--' + name, type=Path, required=True)
    command.add_argument('--commit', required=True)
    command.add_argument('--qa-root', type=Path)
    for mode in ('validate', 'apply', 'rollback', 'recover'):
        command = sub.add_parser(mode)
        command.add_argument('--transaction', type=Path, required=True)
        command.add_argument('--approve', required=True, help='Reviewed manifest SHA-256')
    args = parser.parse_args()
    try:
        if args.mode == 'build-receipt':
            result = build_receipt(args.source, args.build)
        elif args.mode == 'plan':
            baseline = json.loads(args.baseline.read_text(encoding='utf-8'))
            result = {'manifest_sha256': plan(args.source, args.build, args.target, args.transaction,
                                             baseline, args.runtime, args.commit, args.qa_root)}
        elif args.mode == 'validate':
            tx, target, manifest, journal = load(args.transaction, args.approve)
            verify_files(tx / 'staged', manifest['after'])
            verify_files(target, manifest['before'])
            if manifest['qa_root']:
                result = apply(args.transaction, args.approve)
            else:
                result = {'ok': True, 'phase': journal['phase'], 'target_modified': False,
                          'native_qa_required': True}
        elif args.mode == 'apply':
            result = apply(args.transaction, args.approve)
        else:
            result = rollback(args.transaction, args.approve, recover=args.mode == 'recover')
        print(json.dumps(result, ensure_ascii=False))
    except (DeploymentError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
