import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from backend import storage

class QAIsolationTests(unittest.TestCase):
    def test_normal_storage_stays_in_application_data(self):
        with patch.dict(os.environ,{},clear=False):
            os.environ.pop('VOXEN_QA_DATA_DIR',None)
            self.assertEqual(storage.data_directory(),storage.ROOT/'data')

    def test_qa_data_has_to_stay_in_a_dedicated_evidence_directory(self):
        with patch.dict(os.environ,{'VOXEN_QA_DATA_DIR':'evidence/qa-test'}):
            self.assertEqual(storage.data_directory(),(storage.ROOT/'evidence/qa-test').resolve())
        for value in ('data','evidence','../outside',str(Path(storage.ROOT.anchor)/'outside')):
            with self.subTest(value=value),patch.dict(os.environ,{'VOXEN_QA_DATA_DIR':value}):
                with self.assertRaises(ValueError):storage.data_directory()
