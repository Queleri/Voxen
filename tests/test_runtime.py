import unittest
from backend.runtime import AudioLease
from tools.audit_runtime import owned_processes

class AudioLeaseTests(unittest.TestCase):
    def test_process_inventory_rejects_reused_parent_pids(self):
        records=[{'ProcessId':1,'ParentProcessId':0,'Created':100},
                 {'ProcessId':2,'ParentProcessId':1,'Created':120},
                 {'ProcessId':3,'ParentProcessId':2,'Created':80},
                 {'ProcessId':4,'ParentProcessId':2,'Created':130}]
        self.assertEqual({p['ProcessId'] for p in owned_processes(records,1)},{1,2,4})
        with self.assertRaises(ValueError):owned_processes(records,999)

    def test_same_native_mutex_blocks_second_owner_then_releases(self):
        first,second=AudioLease(),AudioLease()
        try:
            first.acquire()
            with self.assertRaisesRegex(ValueError,'Voxen'):
                second.acquire()
            self.assertIsNone(second.handle)
            first.release()
            second.acquire()
            self.assertIsNotNone(second.handle)
        finally:
            first.release(); second.release()

if __name__=='__main__': unittest.main()
