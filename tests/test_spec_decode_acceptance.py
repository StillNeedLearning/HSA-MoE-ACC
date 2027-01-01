import unittest

from tools.spec_decode.workload import compare, summarize
from tools.spec_decode.lfm3_target import LFM3ISATarget, RandomWeights, reduced_architecture
from tools.spec_decode.rows import RowsKernel


class Acceptance(unittest.TestCase):
    def test_no_proposal_and_eos(self):
        case = dict(name="a", passed=True, rounds=[])
        self.assertIsNone(summarize([case])["a"]["pi1"])
        case["rounds"] = [dict(draft_ids=[], accepted_drafts=0, emitted_ids=[4])]
        m = summarize([case])["a"]
        self.assertIsNone(m["acceptance"])
        self.assertEqual(m["proposal_coverage"], 0)
        case["rounds"].append(dict(draft_ids=[5], accepted_drafts=1, emitted_ids=[5]))
        m = summarize([case])["a"]
        self.assertEqual((m["acceptance"], m["pi1"], m["emitted_per_round"]), (1, .5, 1))
        self.assertEqual(m["discarded"], 1)

    def test_natural_trace(self):
        a = reduced_architecture()
        target = LFM3ISATarget(a, RandomWeights(a))
        case = compare(target, RowsKernel(target, 2), [1, 2, 3, 4, 5, 6], 7)
        case.update(name="trial", domain="chat")
        m = summarize([case])["chat"]
        self.assertEqual(m["emitted"], 6)
        self.assertEqual(m["accepted"], case["accepted_drafts"])
        self.assertEqual(m["discarded"], case["discarded_rows"])
        self.assertGreater(case["draft_cpu_ns"], 0)

    def test_audit_rejects_bad_state_and_incomplete_run(self):
        from tools.spec_decode.audit import audit
        a = reduced_architecture()
        target = LFM3ISATarget(a, RandomWeights(a))
        case = compare(target, RowsKernel(target, 2), [1, 2], 3)
        case.update(name="trial", domain="chat")
        report = dict(state="running", passed=False, cases=[case])
        with self.assertRaises(ValueError):
            audit(report)
        report.update(state="passed", passed=True)
        self.assertEqual(audit(report)["total"]["steps"], 2)
        case["committed_steps"][0]["state_sha256"] = "bad"
        with self.assertRaises(ValueError):
            audit(report)
