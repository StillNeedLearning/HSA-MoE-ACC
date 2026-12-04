"""Safety bounds and real-width deterministic synthetic tensor generation."""
import importlib.util
from pathlib import Path
import unittest
import sys
import numpy as np

p=Path(__file__).resolve().parents[1]/'boards/zcu102/qwen35_layer_board.py'
s=importlib.util.spec_from_file_location('layer',p);M=importlib.util.module_from_spec(s);s.loader.exec_module(M)


class Tests(unittest.TestCase):
    def test_bounds(self):
        self.assertEqual(M.valid_range(64,128,192),(64,128))
        for args in ((-4,4,100),(4,100,100),(1,4,100),(0,0,100),(0,3,100),(2**64,4,2**30)):
            with self.assertRaises(RuntimeError):M.valid_range(*args)

    def test_tensors(self):
        w=M.Weights();n='model.layers.0.linear_attn.in_proj_a.weight'
        a=w[n];self.assertEqual(a.shape,(32,2048));np.testing.assert_array_equal(a,w[n])
        self.assertFalse(np.array_equal(a,w['model.layers.0.linear_attn.in_proj_b.weight']))
        self.assertEqual(w['model.layers.1.self_attn.k_proj.weight'].shape,(512,2048))

    def test_expert_runtime_argument(self):
        sys.path.insert(0,str(p.parents[2]/'third_party/opentpu'))
        from dataclasses import replace
        from opentpu import target
        from opentpu.compiler import arg_words
        from opentpu.llm.qwen35 import Spec
        root=p.parents[2]
        # target.load parses ':' as a variant separator, including Windows drive letters.
        import os
        cfg=target.config(os.path.relpath(root/'configs/zcu102-qwen3-d128.toml'))
        spec=replace(Spec.from_hf(root/'third_party/opentpu/tools/pf500_models/Qwen3.6-35B-A3B'),kinds=('linear','attn'),vocab=128,tied=False,state16=False)
        image=spec.image(cfg,128,wformat='fp4',lookup=True,experts=16,embed_host=True,prefill_rows=1)
        program=M.compile_phase(image,0,0,'experts')
        args=arg_words(program.run_args,{'rows':1,'entries':8})
        self.assertTrue(program.run_args)
        self.assertEqual(args[-1],1)  # R15: without this the expert loop silently has zero rows.

    def test_budget_does_not_double_count_experts(self):
        rows=[]
        for kind in ('delta','gqa'):
            for pos in (0,1):
                for phase,cost in (('mixer',1),('route_shared',2),('experts',1000),('combine',3)):
                    rows.append({'kind':kind,'pos':pos,'phase':phase,'device_ms':cost,
                        'pl_run':{'cycles':cost,'counters':{'before':{'values':{'RUNNING':0}},'after':{'values':{'RUNNING':cost}}}}})
        r=M.analyze({'records':rows},{'Hit':{'device_ms_mean':10},'Miss':{'device_ms_mean':100}})
        self.assertEqual(r['non_routed_expert_40_layer_reference_ms'],240)
        self.assertEqual(r['sensitivity'][-1]['combined_device_reference_ms'],240+320*10)
        self.assertEqual(r['sensitivity'][0]['combined_device_reference_ms'],240+320*100)


if __name__=='__main__':unittest.main()
