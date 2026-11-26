import base64
from contextlib import ExitStack
import hashlib
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError

from backend import model_download as download, model_paths as paths
from backend.model_manager import ModelManager
from backend.bridge import Bridge, core
from backend.storage import ROOT


class Response(io.BytesIO):
    def __init__(self, content, status=200, headers=None):
        super().__init__(content)
        self.status = status
        self.headers = headers or {}


def entry(content=b'Stage5B2 synthetic bytes'):
    return {'path': 'ollama/blobs/test', 'size': len(content), 'sha256': hashlib.sha256(content).hexdigest(),
            'url': 'https://huggingface.co/QA/pinned/test'}


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT/'evidence')
        self.addCleanup(self.temp.cleanup)
        self.part = Path(self.temp.name)/'test.part'
        self.stop = threading.Event()

    def test_resume_range_matches_pinned_hash(self):
        content = b'0123456789'
        self.part.write_bytes(content[:4])
        def opener(url, headers):
            self.assertEqual(headers['Range'], 'bytes=4-')
            return Response(content[4:],206,{'Content-Range':'bytes 4-9/10'})
        download.fetch(entry(content), self.part, self.stop, lambda n:None, opener)
        self.assertEqual(self.part.read_bytes(),content)

    def test_server_without_resume_restarts_full_file(self):
        self.part.write_bytes(b'old')
        content=b'0123456789'
        download.fetch(entry(content),self.part,self.stop,lambda n:None,lambda *a:Response(content))
        self.assertEqual(self.part.read_bytes(),content)

    def test_broken_range_and_checksum_are_not_published(self):
        self.part.write_bytes(b'0')
        with self.assertRaises(ValueError):
            download.fetch(entry(b'0123'),self.part,self.stop,lambda n:None,
                           lambda *a:Response(b'123',206,{'Content-Range':'bytes 0-2/4'}))
        self.part.unlink()
        with self.assertRaisesRegex(ValueError,'SHA-256'):
            download.fetch(entry(b'good'),self.part,self.stop,lambda n:None,lambda *a:Response(b'bad!'))
        self.assertFalse(self.part.exists())

    def test_disconnect_preserves_partial_then_resumes(self):
        calls=[]
        def opener(url,headers):
            calls.append(headers)
            if len(calls)==1:
                return Response(b'012')
            return Response(b'3456789',206,{'Content-Range':'bytes 3-9/10'})
        with patch.object(download.time,'sleep'):
            download.fetch(entry(b'0123456789'),self.part,self.stop,lambda n:None,opener)
        self.assertEqual(len(calls),2)
        self.assertEqual(calls[1]['Range'],'bytes=3-')

    def test_cancel_during_read_preserves_prefix(self):
        def progress(n):
            if n:self.stop.set()
        with self.assertRaises(download.TransferStopped):
            download.fetch(entry(),self.part,self.stop,progress,lambda *a:Response(b'Stage5B2 synthetic bytes'))
        self.assertTrue(self.part.exists())

    def test_only_allowlisted_https_sources(self):
        for url in ('http://huggingface.co/a','https://example.com/a','https://huggingface.co.evil.test/a',
                    'https://user@huggingface.co/a','https://huggingface.co:8443/a'):
            with self.subTest(url=url),self.assertRaises(ValueError):download.validate_url(url)

    def test_no_internet_attempt_count_is_bounded(self):
        opener=Mock(side_effect=URLError('QA offline'))
        stop=Mock()
        stop.is_set.return_value=False
        stop.wait.return_value=False
        with self.assertRaisesRegex(ValueError,'трёх попыток'):
            download.fetch(entry(),self.part,stop,lambda n:None,opener)
        self.assertEqual(opener.call_count,3)


class ManagerTests(unittest.TestCase):
    def tearDown(self):
        self.stack.close()
        paths.runtime_values()

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'evidence')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(paths,'CONFIG',self.root/'models.json'))
        paths.save({'directory':str(self.root/'models'),'active':dict(paths.DEFAULT_ACTIVE),
                    'onboarding_done':False,'cloud_model':'profile'})
        path=self.root/'qa.sqlite3'
        core.Store(path)
        self.bridge=Bridge(path)
        content=b'Synthetic manager fixture'
        self.spec=dict(paths.MODELS['qwen3-4b'])
        self.file=entry(content)
        self.file['path']='ollama/blobs/sha256-'+self.file['sha256']
        manifest=json.dumps({'config':{'digest':'sha256:'+self.file['sha256']},'layers':[]}).encode()
        self.commit={'path':'ollama/manifests/registry.ollama.ai/library/qwen3/4b-instruct-2507-q4_K_M',
                     'size':len(manifest),'sha256':hashlib.sha256(manifest).hexdigest(),
                     'inline':base64.b64encode(manifest).decode()}
        self.spec.update(files=[self.file,self.commit],commit=self.commit)
        self.manager=ModelManager(self.bridge,[self.spec])
        self.manager.hardware={'ram_total':16*1024**3,'ram_available':8*1024**3,'free_disk':10**12,'gpu':[],'cpu_count':4}
        self.addCleanup(self.manager.close)

    def finish(self):
        self.manager.thread.join(10)
        self.assertFalse(self.manager.active)
        return self.manager.jobs[self.spec['id']]

    def install(self):
        with patch.object(download,'open_https',side_effect=lambda *a:Response(b'Synthetic manager fixture')):
            self.manager.start([self.spec['id']])
            result=self.finish()
        self.assertEqual(result['phase'],'done',result)

    def test_empty_first_run_and_install_from_verified_fixture(self):
        self.assertTrue(self.manager.status()['first_run'])
        self.install()
        self.assertTrue(self.manager.status()['models'][0]['installed'])
        self.assertTrue(self.manager.status()['models'][0]['verified'])
        self.assertFalse(self.manager.status()['first_run'])

    def test_bad_checksum_preserves_existing_installed_files(self):
        self.install()
        target=paths.directory()/self.file['path']
        before=target.read_bytes()
        target.write_bytes(b'bad')
        with patch.object(download,'open_https',side_effect=lambda *a:Response(b'X'*self.file['size'])):
            self.manager.start([self.spec['id']])
            result=self.finish()
        self.assertEqual(result['phase'],'error')
        self.assertIn('SHA-256',result['error'])
        self.assertEqual(target.read_bytes(),b'bad')

    def test_no_space_and_permission_failure_are_reported(self):
        with patch('backend.model_manager.resources',return_value={'free_disk':0}):
            self.manager.start([self.spec['id']])
            self.assertIn('свободного места',self.finish()['error'])
        with patch.object(download,'fetch',side_effect=PermissionError('QA denied')):
            self.manager.start([self.spec['id']])
            self.assertEqual(self.finish()['phase'],'error')

    def test_close_pauses_and_new_manager_can_resume(self):
        entered=threading.Event()
        def fetch(spec,part,stop,progress):
            part.write_bytes(b'Syn')
            entered.set()
            stop.wait(5)
            download.check_stop(stop)
        with patch.object(download,'fetch',side_effect=fetch):
            self.manager.start([self.spec['id']])
            self.assertTrue(entered.wait(3))
            self.manager.close()
            self.assertEqual(self.finish()['phase'],'paused')
        other=ModelManager(self.bridge,[self.spec])
        other.hardware=self.manager.hardware
        self.assertEqual(other.jobs[self.spec['id']]['phase'],'paused')
        content=b'Synthetic manager fixture'
        def opener(url,headers):
            self.assertEqual(headers['Range'],'bytes=3-')
            return Response(content[3:],206,{'Content-Range':f'bytes 3-{len(content)-1}/{len(content)}'})
        with patch.object(download,'open_https',side_effect=opener):
            other.start([self.spec['id']])
            other.thread.join(5)
        self.assertEqual(other.jobs[self.spec['id']]['phase'],'done')

    def test_active_removal_blocked_and_inactive_removal_safe(self):
        self.install()
        with self.assertRaisesRegex(ValueError,'отключите'):self.manager.remove(self.spec['id'],True)
        self.manager.choose(self.spec['id'],False)
        with self.assertRaises(ValueError):self.manager.remove(self.spec['id'],False)
        self.manager.remove(self.spec['id'],True)
        self.assertFalse(paths.present(self.spec))

    def test_directory_change_and_corrupt_config(self):
        self.manager.change_directory(str(self.root/'custom'))
        self.assertEqual(paths.directory(),self.root/'custom')
        self.assertFalse(self.manager.status()['models'][0]['installed'])
        paths.CONFIG.write_text('{not json',encoding='utf-8')
        self.assertTrue(paths.configuration()[1])
        self.assertEqual(paths.directory(),paths.ROOT/'models')

    def test_directory_change_stops_services_using_old_model_paths(self):
        from backend import runtime, services
        runtime.load()
        import retrieval_local
        with patch.object(services,'stop') as ollama, patch.object(retrieval_local,'_stop_reranker') as reranker:
            self.manager.change_directory(str(self.root/'other-models'))
        ollama.assert_called_once()
        reranker.assert_called_once()
        self.assertEqual(paths.directory(),self.root/'other-models')

    def test_cloud_readiness_uses_selected_model_without_local_weights(self):
        from backend import runtime
        runtime.load()
        import cloud_groq
        self.manager.dispatch('cloud_model',{'model':'openai/gpt-oss-120b'})
        self.bridge._store.apply_model_mode('accurate')
        self.assertEqual(self.bridge._store.get('groq_model'),'openai/gpt-oss-120b')
        response=Response(json.dumps({'data':[{'id':'openai/gpt-oss-120b'},{'id':'whisper-large-v3'}]}).encode())
        with patch.object(paths,'present',return_value=False), patch.object(cloud_groq,'api_key',return_value='QA'), \
                patch('urllib.request.urlopen',return_value=response) as network:
            readiness=runtime.components(self.bridge._store,'accurate')
        self.assertTrue(readiness['ready'],readiness)
        self.assertFalse(next(row['ready'] for row in readiness['components'] if row['id']=='qwen'))
        self.assertEqual(next(row['label'] for row in readiness['components'] if row['id']=='groq'),
                         'Groq · openai/gpt-oss-120b')
        network.assert_called_once()
        self.assertEqual(network.call_args.args[0].full_url,cloud_groq.API+'/models')
        self.assertIsNone(network.call_args.args[0].data)

    def test_cancel_keeps_installation_and_can_be_retried(self):
        entered=threading.Event()
        def fetch(spec,part,stop,progress):
            entered.set()
            stop.wait(5)
            download.check_stop(stop)
        with patch.object(download,'fetch',side_effect=fetch):
            self.manager.start([self.spec['id']])
            self.assertTrue(entered.wait(3))
            self.manager.halt('cancelled')
            self.assertEqual(self.finish()['phase'],'cancelled')
        self.assertFalse(paths.present(self.spec))
        self.install()

    def test_shared_blob_is_retained_for_another_manifest(self):
        self.install()
        other=paths.directory()/'ollama/manifests/registry.ollama.ai/library/custom/qa'
        other.parent.mkdir(parents=True)
        other.write_bytes((paths.directory()/self.commit['path']).read_bytes())
        self.manager.choose(self.spec['id'],False)
        self.manager.remove(self.spec['id'],True)
        self.assertTrue((paths.directory()/self.file['path']).exists())
        self.assertTrue(other.exists())

    def test_cloud_availability_does_not_generate_or_expose_key(self):
        from backend.legacy import secret_store
        self.bridge._store.set('groq_api_key',secret_store.protect('gsk_SYNTHETIC'))
        response=Response(json.dumps({'data':[{'id':'openai/gpt-oss-120b'}]}).encode())
        with patch('urllib.request.urlopen',return_value=response) as network:
            result=self.manager.cloud_check()
        self.assertTrue(result['ok'])
        self.assertEqual(result['models'],['openai/gpt-oss-120b'])
        self.assertNotIn('gsk_',str(result))
        self.assertEqual(network.call_args.args[0].full_url,'https://api.groq.com/openai/v1/models')
        self.assertIsNone(network.call_args.args[0].data)

    def test_invalid_and_unknown_bridge_actions_are_rejected(self):
        for action,payload in [('unknown',{}),('remove',{'id':'../../data','confirmed':True}),('download',{'ids':['not-a-model']})]:
            self.assertFalse(self.bridge.models(action,payload)['ok'])
