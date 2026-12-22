"""Rebuild the pilot under a new directory, or check it in temporary storage."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def build(folder):
    for script in ("samples", "build_train", "contrast", "transfer", "focus"):
        subprocess.run([sys.executable, "-B", "-X", "utf8", HERE / f"{script}.py"],
                       cwd=folder, check=True)
    for line in (HERE / "data.sha256").read_text().splitlines():
        expected, name = line.split()
        if sha256((folder / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Historical data mismatch: {name}")

    def rows(key, kind):
        path = folder / f"{key}.{kind}.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]

    texts = {}
    for name, count in (("train", 100), ("diverse", 200), ("focus", 200),
                        ("dev", 64), ("hold", 24)):
        labels, packets = rows(name, "reference"), rows(name, "input")
        assert len(labels) == len(packets) == len({p["id"] for p in packets}) == count
        texts[name] = {row["text"] for row in labels}
        for row, packet in zip(labels, packets, strict=True):
            assert row["id"] == packet["id"]
            assert ("answer" in packet) == (name not in ("dev", "hold"))
    assert not texts["dev"] & texts["hold"]
    assert not (texts["dev"] | texts["hold"]) & (texts["diverse"] | texts["focus"])
    print("Historical digests, annotations, splits and evaluation inputs verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Keep generated data in a NEW directory")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without -O to enable integrity checks")
    if args.out:
        args.out.mkdir(parents=True, exist_ok=False)
        build(args.out)
    else:
        with TemporaryDirectory() as tmp:
            build(Path(tmp))
