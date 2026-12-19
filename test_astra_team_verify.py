"""Differential checks run real Git on disposable repositories only."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from astra import team, team_verify as gate
from tools.demo_team_verify import COMMAND, SESSION, example, head, run
from tools.package_team import build


class PreviewTests(unittest.TestCase):
    def test_independent_files_pass_alone_fail_as_pair_then_repair(self):
        report = run()
        self.assertEqual(report["overlaps"], [])
        self.assertEqual([x["exit_code"] for x in report["before"]["checks"]], [0, 0, 0, 0, 1, 0, 0, 1])
        self.assertEqual(report["before"]["failing_pairs"], [["claude", "codex"]])
        self.assertEqual(report["before"]["pairs"], "completed")
        self.assertEqual(len(report["after"]["checks"]), 5)
        self.assertEqual(report["after"]["commit"], report["applied"])

    def test_stale_dirty_previews_run_nothing(self):
        with example() as (repo, work, state), patch.object(gate, "_check") as invoked:
            with self.assertRaises(ValueError):
                gate.verify(repo, SESSION, "a" * 7, COMMAND)
            rejected = gate.verify(repo, SESSION, state["base"], COMMAND)
            self.assertEqual(rejected["status"], "stale")
            sha = rejected["actual"]
            (work / "claude" / "pending.txt").write_bytes(b"local")
            self.assertEqual(gate.verify(repo, SESSION, sha, COMMAND)["status"], "dirty")
            invoked.assert_not_called()
            self.assertEqual(head(repo, state["integration"]), state["base"])

    def test_edit_during_checks_invalidates_even_a_passing_command(self):
        with example() as (repo, work, state):
            sha = team.sync(repo, SESSION)["commit"]

            def pretend(repo, revision, kind, agents, *args):
                if kind == "candidate":
                    (work / "codex" / "late").write_bytes(b"new")
                return dict(kind=kind, outcome="passed")

            with patch.object(gate, "_check", side_effect=pretend):
                result = gate.verify(repo, SESSION, sha, COMMAND)
            self.assertEqual(result["status"], "stale")
            self.assertIsNone(result["commit"])
            self.assertEqual(head(repo, state["integration"]), state["base"])

    def test_standalone_cli_keeps_json_clean_and_can_test_a_lagging_worker(self):
        with example() as (repo, work, state):
            app = repo.parent / "tool.pyz"
            build(app)
            # Only the voucher change reaches integration. Others are still at the earlier base.
            initial = team.status(repo, SESSION)
            old = initial["workers"]["claude"]["head"]
            team.integrate(repo, SESSION, state["base"], {"claude": old}, publish=True)
            preview = team.sync(repo, SESSION)
            command = [sys.executable, "-I", "-S", str(app), "verify", str(repo), SESSION,
                       "--expect", preview["commit"], "--show-output", "--json", "--run", *COMMAND]
            process = subprocess.run(command, capture_output=True, timeout=120)
            self.assertEqual(process.returncode, 1, process.stderr)
            result = json.loads(process.stdout)
            self.assertEqual(result["status"], "worker_failed")
            self.assertIn(b"test_combined_savings_cap", process.stderr)
            failed = [r["agents"] for r in result["checks"] if r["outcome"] == "failed"]
            self.assertEqual(failed, [["codex"], ["antigravity", "codex"]])
            self.assertEqual(head(repo, state["integration"]), preview["previous"])
            missing = gate.verify(repo, SESSION, preview["commit"], COMMAND, require_changes=["claude"])
            self.assertEqual((missing["status"], missing["checks"]), ("incomplete", []))

    def test_snapshot_bytes_not_checkout_filters_and_no_git_metadata(self):
        with TemporaryDirectory() as folder:
            repo = Path(folder).resolve()
            team.git(repo, "init", "--quiet", "--template=")
            team.git(repo, "config", "core.autocrlf", "false")
            (repo / ".gitattributes").write_bytes(b"blob.bin -text export-ignore\n")
            (repo / "blob.bin").write_bytes(b"\x00\r\n\xff")
            (repo / "empty").touch()
            team.git(repo, "add", ".")
            team.git(repo, "commit", "-qm", "raw")
            dest = repo / "test"
            dest.mkdir()
            gate._export(repo, head(repo), dest)
            self.assertFalse((dest / ".git").exists())
            self.assertEqual((dest / "blob.bin").read_bytes(), b"\x00\r\n\xff")
            self.assertEqual((dest / "empty").read_bytes(), b"")

    def test_unsupported_entries_fail_closed(self):
        for mode, name in ((b"120000", b"link"), (b"160000", b"module"), (b"100644", b"../x"),
                           (b"100644", b"x/.git/info"), (b"100644", b"danger:alternate")):
            with self.subTest(name=name), patch.object(gate, "git", return_value=(
                    mode + b" blob " + b"0"*40 + b" 1\t" + name + b"\0")):
                with self.assertRaises(ValueError):
                    list(gate._batches(None, "commit"))

    def test_command_errors_are_not_interactions(self):
        for args in ([], "shell command", [""], ["./wrapper"], ["missing-program-with-no-extension-astra"]):
            with self.assertRaises(ValueError):
                gate._command(args)
        with patch.object(gate, "_export"), patch.object(gate.subprocess, "run") as execute:
            for exc, label in ((subprocess.TimeoutExpired("check", 1), "timeout"),
                               (OSError("unavailable"), "launch_error")):
                execute.side_effect = exc
                result = gate._check(None, "a"*40, "candidate", [], COMMAND, 1, False)
                self.assertEqual(result["outcome"], label)
                self.assertFalse(execute.call_args.kwargs["shell"])
                self.assertEqual(gate._classify([result], ["a", "b"]), "inconclusive")

    def test_no_interaction_claim_for_baseline_or_single_failure(self):
        ok, bad = dict(outcome="passed"), dict(outcome="failed")
        self.assertEqual(gate._classify([bad, ok, bad], ["a", "b"]), "baseline_failed")
        self.assertEqual(gate._classify([ok, bad, ok], ["a", "b"]), "worker_failed")
        self.assertEqual(gate._classify([ok, ok, bad], ["a"]), "candidate_failed")
        self.assertEqual(gate._classify([ok, ok, ok], ["a", "b"]), "passed")

    def test_ref_moving_before_subset_preserves_completed_evidence(self):
        with example() as (repo, work, state):
            preview = team.sync(repo, SESSION)
            with patch.object(gate, "_check", return_value={"outcome": "passed"}), \
                    patch.object(gate, "integrate", side_effect=gate.PreviewMoved()):
                got = gate.verify(repo, SESSION, preview["commit"], COMMAND)
            self.assertEqual((got["status"], len(got["checks"]), got["commit"]), ("stale", 1, None))

    def test_same_count_replacement_is_detected_in_the_standalone_program(self):
        with example() as (repo, work, state):
            tree = work / "antigravity"
            path = tree / "test_checkout.py"
            path.write_bytes(path.read_bytes().replace(b"test_combined_savings_cap", b"test_changed_identity"))
            team.git(tree, "add", "--", path.name)
            team.git(tree, "commit", "-qm", "rename a test")
            app = repo.parent / "test.pyz"
            build(app)
            preview = team.sync(repo, SESSION)
            command = [sys.executable, "-I", "-S", str(app), "verify", str(repo), SESSION,
                       "--expect", preview["commit"], "--pairs-on-failure", "--json",
                       "--unittest-pattern", "test_*.py"]
            proc = subprocess.run(command, capture_output=True, timeout=120)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result["status"], "suite_changed")
            self.assertEqual(result["evidence"], "unittest_ids")
            self.assertEqual({row["tests_run"] for row in result["checks"]}, {5})
            self.assertEqual(len({row["suite_digest"] for row in result["checks"]}), 2)
            self.assertEqual(result["pairs"], "not_applicable")
            self.assertEqual(head(repo, state["integration"]), state["base"])

    def test_strict_mode_refuses_empty_skipped_and_missing_evidence(self):
        for content, expected in (("", "no_tests"), ("import unittest\nclass X(unittest.TestCase):\n"
                "    @unittest.skip('example')\n    def test_one(self): pass\n", "incomplete_suite"),
                ("raise SystemExit(0)\n", "test_error")):
            def write(repo, revision, dest):
                (dest / "test_sample.py").write_text(content, encoding="utf-8")
            with self.subTest(outcome=expected), patch.object(gate, "_export", side_effect=write):
                row = gate._check(None, "a"*40, "baseline", [], gate._unittest_command("test*.py"), 20, False)
                self.assertEqual(row["outcome"], expected)
                self.assertEqual(gate._classify([row], []), "inconclusive")
        with TemporaryDirectory() as folder:
            self.assertEqual(gate._read_evidence(Path(folder) / "missing", {}), "missing_report")
