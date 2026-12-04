"""Run the upstream expert-cache/timing-model tests without hardware or checkpoints."""
from datetime import datetime, timezone
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "third_party" / "opentpu"


def git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New output directory (must not exist)")
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    out = (args.output or ROOT / "output" / "expert-cache" / now.strftime("%Y%m%dT%H%M%S%fZ")).resolve()
    out.mkdir(parents=True, exist_ok=False)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(UPSTREAM) + os.pathsep + env.get("PYTHONPATH", "")
    command = [sys.executable, "-m", "pytest", "--noconftest", "-q", "-p", "no:cacheprovider",
               "--junitxml=" + str(out / "tests.xml"), "tests/test_offload.py"]
    report = dict(created_utc=now.isoformat(), scope="upstream synthetic expert-cache tests",
                  backend="python-cache-and-timing-model", real_routing_trace=False,
                  hardware_performance_measured=False, passed=False, command=command,
                  python=sys.version, executable=sys.executable)
    try:
        report["git_commit"] = git("rev-parse", "HEAD")
        report["git_status"] = git("status", "--short")
        paths = [Path(__file__), UPSTREAM / "tests/test_offload.py",
                 UPSTREAM / "tools/offload/cachesim.py", *sorted((UPSTREAM / "opentpu").rglob("*.py"))]
        manifest = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        (out / "source-sha256.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        result = subprocess.run(command, cwd=UPSTREAM, env=env, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=120)
        (out / "tests.log").write_text(result.stdout + result.stderr, encoding="utf-8")
        cases = ET.parse(out / "tests.xml").getroot().findall(".//testcase")
        report["tests"] = [dict(name=c.attrib["name"],
                                passed=all(c.find(tag) is None for tag in ("failure", "error", "skipped")))
                           for c in cases]
        report.update(returncode=result.returncode,
                      passed=result.returncode == 0 and bool(cases) and all(c["passed"] for c in report["tests"]))
        print(result.stdout, flush=True)
    except Exception as exc:
        report["error"] = repr(exc)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Report: {out / 'report.json'}", flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
