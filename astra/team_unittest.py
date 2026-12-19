"""Run trusted unittest discovery and record counts plus a path-free suite digest."""
from hashlib import sha256
import json
from pathlib import Path
import unittest


class _RecordingResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started_ids = []

    def startTest(self, test):
        self.started_ids.append(test.id())
        super().startTest(test)


def run_suite(pattern: str, report: str) -> int:
    """Observe actual startTest events. The caller controls the runner's stderr."""
    output = Path(report).absolute()
    suite = unittest.defaultTestLoader.discover(".", pattern=pattern)
    run = unittest.TextTestRunner(resultclass=_RecordingResult).run(suite)
    # Sorting ignores discovery order, while JSON framing keeps duplicate IDs
    # and distinguishes a single name containing a newline from two names.
    identity = json.dumps(sorted(run.started_ids), ensure_ascii=True, separators=(",", ":"))
    summary = {
        "tests_run": run.testsRun,
        "suite_digest": sha256(identity.encode("ascii")).hexdigest(),
        "skipped": len(run.skipped),
        "errors": len(run.errors),
        "failures": len(run.failures),
        "expected_failures": len(run.expectedFailures),
        "unexpected_successes": len(run.unexpectedSuccesses),
    }
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(summary, stream, allow_nan=False, separators=(",", ":"))
        stream.write("\n")
    return 0 if run.wasSuccessful() else 1
