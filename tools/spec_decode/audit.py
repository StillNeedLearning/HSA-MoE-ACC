"""Audit completed natural gamma-one trials and count functional MM bytes."""
import json
import sys
from pathlib import Path


def audit(report):
    if report.get("state") != "passed" or not report.get("passed") or not report["cases"]:
        raise ValueError("Complete passing workload required")
    groups = {}
    for c in report["cases"]:
        ref, got = c["reference_steps"], c["committed_steps"]
        keys = ("position", "input_token", "decision", "logits_sha256", "state_sha256")
        if (not c["passed"] or len(ref) != len(got) or len(ref)+1 != len(c["generated_ids"])
                or any(a[k] != b[k] for a, b in zip(ref, got) for k in keys)):
            raise ValueError("Inconsistent decode trace: " + c["name"])
        domain = c.get("domain", c["name"])
        if domain == "total":
            raise ValueError("Reserved domain")
        for tag in (domain, "total"):
            g = groups.setdefault(tag, dict(samples=0, steps=0, rounds=0, proposals=0, hits=0,
                                            serial_weights=0, spec_weights=0, serial_kv=0, spec_kv=0))
            g["samples"] += 1
            g["steps"] += len(ref)
            g["rounds"] += c["verify_calls"]
            g["proposals"] += c["proposed_drafts"]
            g["hits"] += c["accepted_drafts"]
            for mode in ("serial", "spec"):
                counts = c[mode + "_decode_mm_read_bytes"]
                g[mode+"_weights"] += counts["backbone_matrix_bytes"] + counts["head_matrix_bytes"]
                g[mode+"_kv"] += counts["kv_matrix_bytes"]
    for g in groups.values():
        before = g["serial_weights"] + g["serial_kv"]
        after = g["spec_weights"] + g["spec_kv"]
        g["mm_reduction"] = 1-after/before if before else None
        g["acceptance"] = g["hits"]/g["proposals"] if g["proposals"] else None
    return groups


if __name__ == "__main__":
    print(json.dumps(audit(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))), indent=2))
