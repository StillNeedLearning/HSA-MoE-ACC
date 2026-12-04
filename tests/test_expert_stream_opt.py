"""Streaming correctness and commit gating without a board or network."""
import hashlib
import importlib.util
import io
from pathlib import Path
import sys
import unittest
import zlib

sys.dont_write_bytecode=True
ROOT=Path(__file__).resolve().parents[1]
s=importlib.util.spec_from_file_location('opt',ROOT/'boards/zcu102/expert_stream_opt.py')
O=importlib.util.module_from_spec(s);s.loader.exec_module(O)
E=O.E_local()


class Fragmented:
    def __init__(self,data):self.f=io.BytesIO(data)
    def recv_into(self,v):return self.f.readinto(v[:min(len(v),4093)])


class Streaming(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.body=(bytes(range(256))*(O.SIZE//256+1))[:O.SIZE]
        cls.case={'sha256':hashlib.sha256(cls.body).hexdigest(),'crc32':zlib.crc32(cls.body)&0xffffffff}
    def run_receive(self,group,body):
        written=bytearray();calls=[]
        def writer(b,at):
            self.assertEqual(at,len(written));self.assertEqual(len(b)%4,0)
            written.extend(b);calls.append((at,len(b)))
        r=O.receive_payload(Fragmented(body),self.case,group,writer,E.recv_exact)
        return r,bytes(written),calls
    def test_exact_fragmented_receive_all_modes(self):
        for group in O.GROUPS:
            with self.subTest(group=group):
                r,w,calls=self.run_receive(group,self.body)
                self.assertTrue(r['valid']);self.assertEqual(w,self.body)
                self.assertEqual(sum(n for _,n in calls),O.SIZE)
                self.assertEqual(len(calls),1 if group=='baseline' else (O.SIZE+O.CHUNK-1)//O.CHUNK)
                self.assertGreaterEqual(r['timing']['application_gap_ms'],-.001)
    def test_bad_payload_cannot_publish(self):
        bad=bytearray(self.body);bad[O.SIZE//2]^=1
        for group in O.GROUPS:
            with self.subTest(group=group):
                r,w,_=self.run_receive(group,bad);self.assertFalse(r['valid'])
                published=[]
                with self.assertRaises(RuntimeError):O.publish(r['valid'],lambda:published.append(1))
                self.assertEqual(published,[])
                self.assertEqual(len(w),0 if group=='baseline' else O.SIZE)
    def test_truncation_never_reports_success(self):
        for group in O.GROUPS:
            with self.subTest(group=group):
                with self.assertRaises(RuntimeError):self.run_receive(group,self.body[:-4])
    def test_model_units_and_endpoints(self):
        b=O.budget({'baseline':50,'pipeline_sha':30,'pipeline_crc32':20})
        self.assertEqual(b['expert_read_bytes_per_token'],320*O.SIZE)
        self.assertAlmostEqual(b['single_slot_wire_lower_bound_ms'],13.533184)
        self.assertEqual(b['sensitivity'][0]['serial_refill_ms']['baseline'],16000)
        self.assertAlmostEqual(b['sensitivity'][-1]['expected_misses_per_token'],3.2)
        for r in b['reservations']:
            self.assertGreaterEqual(r['slots'],0)
            self.assertLessEqual(r['slots']*O.SIZE,r['available_slot_bytes'])
    def test_pc_measurement_clock_precision(self):
        c=O.clock_info('perf_counter')
        self.assertTrue(c['monotonic']);self.assertLessEqual(c['resolution_seconds'],1e-6)
        values=[O.pc_now() for _ in range(100)]
        self.assertGreater(values[-1],values[0]);self.assertEqual(values,sorted(values))


if __name__=='__main__':unittest.main()
