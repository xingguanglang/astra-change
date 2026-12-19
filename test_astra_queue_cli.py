"""Offline test-plan CLI with a committed baseline, uncommitted body and real tests."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

from astra.cli import durations_from_file
from tools.demo_pair import fixture, _commit, BASE


class QueueCLI(unittest.TestCase):
    def test_budget_with_read_only_history(self):
        with fixture() as (repo, _, _):
            tests = """class LedgerTests {
    [Fact] void Old() { Checkout.Settle(900); }
    [Fact] void Fast() { Checkout.Settle(300); }
}"""
            sources = {**BASE, "LedgerTests.cs": tests}
            base = _commit(repo, sources, "baseline")
            for name, src in sources.items():
                (repo / name).write_text(src.replace("cents / 100", "cents / 110"), encoding="utf-8")
            stats = repo / "times.json"
            stats.write_text(json.dumps({"LedgerTests.Old": 800, "LedgerTests.Fast": 70}))
            cmd = [sys.executable, "-B", "-m", "astra", "test-plan", str(repo), "--base", base,
                   "--durations", str(stats), "--no-cache", "--budget-ms", "100"]
            packet = json.loads(subprocess.check_output(cmd + ["--json"]))
            self.assertEqual(packet["used_ms"], 70)
            self.assertEqual(packet["base"], base)
            self.assertEqual(packet["selected"][0]["name"], "LedgerTests.Fast")
            self.assertEqual(packet["deferred"][0]["name"], "LedgerTests.Old")
            self.assertTrue(packet["full_regression"])
            self.assertIn("LedgerTests.Fast", subprocess.check_output(cmd).decode("utf-8"))
            stats.write_text('{"LedgerTests.Fast":false}')
            bad = subprocess.run(cmd, capture_output=True)
            self.assertEqual(bad.returncode, 2)
            self.assertNotIn(b"Traceback", bad.stderr)

    def test_duration_file_is_strict_data(self):
        self.assertIsNone(durations_from_file(None))
        with fixture() as (repo, _, _):
            with self.assertRaises(ValueError):
                durations_from_file(Path(repo))
            file = repo / "times.json"
            for raw in ("[]", "null", '{"t":1,"t":2}', " " * 2_000_001, "[" * 2000):
                file.write_text(raw)
                with self.assertRaises(ValueError):
                    durations_from_file(file)
