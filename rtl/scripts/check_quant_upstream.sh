#!/usr/bin/env bash
# QUANT Spec §8.3. Run only the unmodified OpenTPU snapshot, in an isolated tree.
# Requires Linux/WSL, Python with NumPy and pytest, Verilator and a C++ toolchain.
set -euo pipefail
cd "$(dirname "$0")/../.."
python3 -B - <<'PY'
from collections import Counter
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

import numpy
import pytest

root = Path.cwd()
out = root / "output/upstream-quant"
out.mkdir(parents=True, exist_ok=True)
out = Path(tempfile.mkdtemp(prefix="run-", dir=out))
versions = (subprocess.check_output(["verilator", "--version"], text=True).strip()
            + f"\nPython {sys.version.split()[0]}, NumPy {numpy.__version__}, pytest {pytest.__version__}")
print(versions)
print(f"Logs, JUnit XML and summary: {out}", flush=True)
groups = {
    "reference": ["tests/test_quant.py", "tests/test_waits.py"],
    "rtl": ["tests/test_quant_rtl.py", "-k",
            "quantizer_modes or ties or wide_pass1 or rscale_once or qst_sww or qstb or mm_mx_replay"],
}


def describe(case, tree):
    for tag in ("error", "failure", "skipped"):
        event = case.find(tag)
        if event is not None:
            # Keep each compiler's first diagnostic distinct from assertion failures.
            message = event.get("message") or tag
            for line in (event.text or "").splitlines():
                if "%Error" in line:
                    message = line[line.index("%Error"):]
                    break
            return tag, message.replace(str(tree) + "/", "").splitlines()[0]
    return "passed", ""


status = 0
with tempfile.TemporaryDirectory(prefix="quant-upstream-") as work:
    tree = Path(work) / "opentpu"
    shutil.copytree(root / "third_party/opentpu", tree,
                    ignore=shutil.ignore_patterns("build", "__pycache__", ".pytest_cache"))
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", OTPU_SIM_TMP=work)
    with (out / "summary.txt").open("w") as summary:
        print(versions, file=summary)
        for name, args in groups.items():
            xml = out / (name + ".xml")
            cmd = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider",
                   "--tb=short", "-q", "-rs", f"--junitxml={xml}", *args]
            print(f"Running {name} ...", flush=True)
            with (out / (name + ".log")).open("w") as log:
                run = subprocess.run(cmd, cwd=tree, env=env, stdout=log, stderr=subprocess.STDOUT)
            if run.returncode:
                status = 1
            print(f"{name}: pytest exit {run.returncode}, selection {args}", file=summary)
            if not xml.exists():
                print(f"No JUnit results, inspect {name}.log", file=summary)
                status = 1
                continue
            counts = Counter((c.get("classname"), *describe(c, tree))
                             for c in ET.parse(xml).iter("testcase"))
            for (suite, result, detail), count in sorted(counts.items()):
                print(f"{suite} {count} {result} {detail}".rstrip(), file=summary)
            summary.flush()
            # A skip may be a missing dependency. Do not silently call that full coverage.
            if not counts or any(result != "passed" for _, result, _ in counts):
                status = 1
print((out / "summary.txt").read_text(), end="")
sys.exit(status)
PY
