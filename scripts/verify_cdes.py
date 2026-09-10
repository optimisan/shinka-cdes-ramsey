"""Save a current, reproducible regression report and source fingerprints."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
TARGETS = [
    "tests/test_cdes.py",
    "tests/test_async_runner_recovery.py",
    "tests/test_proposal_oversubscription.py",
    "tests/test_edit_base.py",
]
result = subprocess.run(
    [sys.executable, "-m", "pytest", *TARGETS, "-q"],
    cwd=ROOT / "shinka-cdes",
    capture_output=True,
    text=True,
)
sources = list((ROOT / "shinka-cdes/shinka/cdes").glob("*.py"))
sources += [
    ROOT / "shinka-cdes/shinka/core" / name for name in ("config.py", "async_runner.py")
]
report = dict(
    command=[sys.executable, "-m", "pytest", *TARGETS, "-q"],
    cwd="shinka-cdes",
    returncode=result.returncode,
    stdout=result.stdout,
    stderr=result.stderr,
    sha256={
        str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sources
    },
)
destination = ROOT / "results/verification.json"
destination.parent.mkdir(parents=True, exist_ok=True)
destination.write_text(json.dumps(report, indent=2))
print(result.stdout)
if result.stderr:
    print(result.stderr, file=sys.stderr)
sys.exit(result.returncode)
