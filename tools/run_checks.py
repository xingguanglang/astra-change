"""Run the portable suite and store machine-readable, path-free test evidence."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import sys
from time import perf_counter
import unittest


ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from astra import __version__
from astra.cli import write_output


def source_digest():
    """Fingerprint only code and test inputs. Git line-ending conversion is harmless."""
    names = set(ROOT.glob("test_astra*.py"))
    for folder in ("astra", "examples/rewards", "tools"):
        names.update(p for p in (ROOT / folder).rglob("*")
                     if p.suffix in {".py", ".cs", ".toml", ".ps1"} and p.is_file())
    names.update(ROOT / name for name in ("pyproject.toml", "retrieval.py", "skeleton.py", "demo.py"))
    names.update(ROOT / name for name in ("docs/live-trial.json", "docs/fixtures/team_cli_v030.txt"))
    h = sha256()
    for file in sorted(names, key=lambda p: p.relative_to(ROOT).as_posix()):
        h.update(file.relative_to(ROOT).as_posix().encode() + b"\0")
        h.update(sha256(file.read_bytes().replace(b"\r\n", b"\n")).digest())
    return h.hexdigest()


class Evidence(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.modules = Counter()

    def addSuccess(self, test):
        super().addSuccess(test)
        self.modules[type(test).__module__] += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "verification.json")
    args = parser.parse_args()
    suite = unittest.defaultTestLoader.discover(str(ROOT), pattern="test_astra*.py")
    if suite.countTestCases() == 0:
        raise SystemExit("No tests discovered")
    digest = source_digest()
    started = datetime.now(timezone.utc)
    start = perf_counter()
    run = unittest.TextTestRunner(resultclass=Evidence, verbosity=1).run(suite)
    elapsed = perf_counter() - start
    if source_digest() != digest:
        raise SystemExit("Test inputs changed during the run. Please rerun.")
    data = dict(version=__version__, started_utc=started.isoformat(timespec="seconds"),
                platform=platform.system(), python=platform.python_version(),
                duration_seconds=round(elapsed, 3), tests_run=run.testsRun,
                passed=sum(run.modules.values()), failures=len(run.failures),
                errors=len(run.errors), skipped=len(run.skipped),
                expected_failures=len(run.expectedFailures),
                unexpected_successes=len(run.unexpectedSuccesses),
                passed_by_module=dict(sorted(run.modules.items())), source_digest=digest)
    write_output(args.out, ".json", json.dumps(data, indent=2) + "\n")
    return 0 if run.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
