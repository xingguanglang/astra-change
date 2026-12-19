"""Local session boundaries, dirty files, concurrency and command handling."""
from contextlib import redirect_stdout, redirect_stderr
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from argparse import Namespace

from astra import team
from astra.team_cli import run_team, _display, configure
from tools.demo_team import commit, fixture, FILE, head


class SessionTests(unittest.TestCase):
    def test_claims_and_empty_commits_do_not_satisfy_required_changes(self):
        with fixture() as (repo, work, initial):
            state = team.start(repo, "gate", directory=work, agents=["a", "b"])
            a, b = work / "a", work / "b"
            team.note(b, "gate", "editing", [FILE])
            team.git(b, "commit", "-qm", "no output", "--allow-empty")
            (a / FILE).write_bytes((a / FILE).read_bytes().replace(b"100;", b"101;"))
            commit(a, "change")
            args = ["sync", repo, "gate", "--require-changes", "a", "b"]
            result = self.cli(*args, "--apply", code=1)
            self.assertEqual((result["status"], result["missing"]), ("incomplete", ["b"]))
            self.assertEqual(head(repo, state["integration"]), initial)
            with self.assertRaises(ValueError):
                team.sync(repo, "gate", require_changes=["unknown"])
            self.assertEqual(team.sync(repo, "gate", require_changes=["a"])["status"], "ready")
            (b / FILE).write_bytes((b / FILE).read_bytes().replace(b"250;", b"251;"))
            self.assertEqual(team.sync(repo, "gate", require_changes=["b"])["status"], "dirty")
            commit(b, "second change")
            preview = self.cli(*args)
            self.assertEqual(preview["status"], "ready")
            applied = self.cli(*args, "--apply", "--expect", preview["commit"])
            self.assertEqual(applied["status"], "merged")
            self.assertEqual(team.sync(repo, "gate")["status"], "unchanged")

    def test_worker_summary_is_only_in_human_output(self):
        row = dict(path="worker", head="1"*40, behind=0, ahead=0, note="", files=[], changed=[], dirty=[])
        data = dict(session="test", base="1"*40, integration="local",
                    workers={"a": row, "b": dict(row, dirty=["example.py", "other.py"])},
                    overlaps=[dict(path="example.py", agents=["a", "b"])])
        with redirect_stdout(io.StringIO()) as out:
            _display(data, False)
        self.assertIn("Workers: 2 | With uncommitted files: 1 | Overlapping paths: 1", out.getvalue())
        with redirect_stdout(io.StringIO()) as out:
            _display(data, True)
        self.assertEqual(json.loads(out.getvalue()), data)

    def test_watch_interrupt_and_preview_help(self):
        import argparse
        parser = argparse.ArgumentParser()
        configure(parser)
        self.assertIn("local integration branch", " ".join(parser.format_help().split()))
        for machine in (False, True):
            args = parser.parse_args(["watch", ".", "live"] + (["--json"] if machine else []))
            with patch.object(team, "status", side_effect=KeyboardInterrupt), \
                    redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                self.assertEqual(run_team(args), 0)
            self.assertEqual(out.getvalue(), "")
            if machine:
                self.assertEqual(err.getvalue(), "")
            else:
                self.assertIn("Stopped watching", err.getvalue())

    def test_external_git_crlf_commits_are_clean_but_real_edits_block_sync(self):
        with fixture() as (repo, work, _):
            home = repo.parent / "isolated-home"
            home.mkdir()
            (home / ".gitconfig").write_text("[core]\n  autocrlf = true\n[commit]\n  gpgSign = true\n")
            team.git(repo, "config", "--unset", "core.autocrlf")
            with patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home)):
                team.start(repo, "lines", directory=work, agents=["a", "b"])
                file = work / "a" / FILE
                self.assertIn(b"\r\n", file.read_bytes())
                file.write_bytes(file.read_bytes().replace(b"100;", b"101;"))
                # Use a separate Git invocation as an editor would. The fixture
                # disables global config, so give this client its CRLF setting.
                subprocess.run(["git", "-C", str(file.parent), "-c", "core.autocrlf=true",
                                "commit", "-qam", "edit in client"], check=True, input=b"")
                os.utime(file, (1_700_000_000, 1_700_000_000))
                self.assertEqual(team.sync(repo, "lines", publish=True)["status"], "merged")
                team.pull(work / "b", "lines")
                self.assertEqual((work / "b" / FILE).read_bytes(), file.read_bytes())
                file.write_bytes(file.read_bytes() + b"// new edit\r\n")
                self.assertEqual(team.sync(repo, "lines")["status"], "dirty")

    def test_repository_line_endings_take_precedence_over_user_defaults(self):
        with fixture() as (repo, work, _):
            home = repo.parent / "isolated-home"
            home.mkdir()
            (home / ".gitconfig").write_text("[core]\n  autocrlf = true\n")
            with patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home)):
                # The fixture explicitly sets core.autocrlf=false.
                team.start(repo, "local", directory=work, agents=["a", "b"])
                self.assertNotIn(b"\r", (work / "a" / FILE).read_bytes())

    def cli(self, *args, code=0):
        out = subprocess.run([sys.executable, "-B", "-m", "astra", "team", *args, "--json"],
                             capture_output=True)
        self.assertEqual(out.returncode, code, out.stderr.decode())
        self.assertNotIn(b"Traceback", out.stderr)
        return json.loads(out.stdout) if out.stdout else None

    def test_dirty_files_claims_and_untracked_stay_private(self):
        with fixture() as (repo, work, initial):
            (repo/"private.txt").write_text("not committed")
            state = self.cli("start", repo, "feature", "--dir", work, "--agents", "a", "b")
            self.assertTrue(state["original_dirty"])
            a, b = work/"a", work/"b"
            self.assertFalse((a/"private.txt").exists())
            (a/FILE).write_text("uncommitted")
            self.cli("note", b, "feature", "working on fees", "--files", FILE)
            data = self.cli("status", repo, "feature")
            self.assertEqual(data["overlaps"], [dict(path=FILE,agents=["a","b"])])
            self.assertEqual(data["workers"]["a"]["dirty"], [FILE])
            self.assertNotIn("uncommitted", json.dumps(data))
            self.assertEqual(self.cli("sync", repo, "feature", "--apply", code=1)["status"], "dirty")
            self.cli("pull", a, "feature", code=2)
            self.assertEqual(head(repo, state["integration"]), initial)
            self.assertEqual((a/FILE).read_text(), "uncommitted")
            self.assertEqual((repo/"private.txt").read_text(), "not committed")

    def test_cli_pin_rejects_later_non_conflicting_worker_commit(self):
        with fixture() as (repo, work, initial):
            state = team.start(repo, "review", directory=work, agents=["a", "b"])
            integration = state["integration"]
            a, b = work / "a", work / "b"
            original = (repo / FILE).read_bytes()
            (a / FILE).write_bytes(original.replace(b"100;", b"110;"))
            commit(a, "reviewed edit")
            preview = self.cli("sync", repo, "review")["commit"]
            self.cli("sync", repo, "review", "--expect", preview, code=2)

            (b / FILE).write_bytes(original.replace(b"250;", b"280;"))
            commit(b, "later edit to another method")
            rejected = self.cli("sync", repo, "review", "--apply", "--expect", preview, code=1)
            self.assertEqual(rejected["status"], "stale")
            self.assertIsNone(rejected["commit"])
            self.assertEqual(rejected["expected"], preview)
            self.assertNotEqual(rejected["actual"], preview)
            self.assertEqual(head(repo, integration), initial)

            current = self.cli("sync", repo, "review")["commit"]
            self.assertEqual(current, rejected["actual"])
            applied = self.cli("sync", repo, "review", "--apply", "--expect", current)
            self.assertEqual(applied["status"], "merged")
            self.assertEqual(head(repo, integration), current)
            self.assertEqual(head(repo), initial)

    def test_pull_reports_a_publish_during_fast_forward_without_chasing_it(self):
        with fixture() as (repo, work, initial):
            state = team.start(repo, "review", directory=work, agents=["a", "b"])
            ref = "refs/heads/" + state["integration"]
            a, b = work / "a", work / "b"
            first = (a / FILE).read_bytes().replace(b"100;", b"110;")
            (a / FILE).write_bytes(first)
            target = commit(a, "first revision")
            (a / FILE).write_bytes(first.replace(b"110;", b"120;"))
            later = commit(a, "second revision")
            git = team.git
            git(repo, "update-ref", ref, target, initial)

            def race(root, *args, **kwargs):
                data = git(root, *args, **kwargs)
                if args == ("merge", "--no-edit", "--ff-only", target):
                    git(repo, "update-ref", ref, later, target)
                return data

            args = Namespace(repo=b, operation="pull", session="review", json=True)
            stream = io.StringIO()
            with patch.object(team, "git", side_effect=race), redirect_stdout(stream):
                self.assertEqual(run_team(args), 1)
            result = json.loads(stream.getvalue())
            self.assertEqual(result["status"], "behind")
            self.assertEqual(result["behind"], 1)
            self.assertEqual(result["target"], target)
            self.assertEqual(result["head"], target)
            self.assertEqual(result["integration_head"], later)
            self.assertEqual((b / FILE).read_bytes(), first)
            pulled = self.cli("pull", b, "review")
            self.assertEqual(pulled["behind"], 0)
            self.assertEqual(pulled["head"], later)
            self.assertEqual(head(repo), initial)

    def test_invalid_names_paths_and_duplicate_starts(self):
        with fixture() as (repo, work, first):
            for name in ("", "-x", "folder/a", "..", "CON", "aux"):
                with self.assertRaises(ValueError):
                    team.start(repo, name, directory=work)
            for agents in (["a","a"], ["a","integration"], ["a"]):
                with self.assertRaises(ValueError):
                    team.start(repo, "case", agents=agents, directory=work)
            with self.assertRaises(ValueError):
                team.start(repo, "case", directory=repo/"workers")
            team.start(repo, "case", agents=["a","b"], directory=work)
            with self.assertRaises(ValueError):
                team.start(repo, "case", directory=work)
            with self.assertRaises(ValueError):
                team.note(repo, "case", "wrong worker", [])
            for path in ("a/../a.cs", "/a", ".git/config", "x\nz", "d:bad", "d:" + "/abs"):
                with self.assertRaises(ValueError):
                    team._note_data("test", [path])
            self.assertEqual(head(repo), first)

    def test_detached_worker_cannot_impersonate_assigned_agent(self):
        with fixture() as (repo, work, first):
            team.start(repo, "case", agents=["a","b"], directory=work)
            team.git(work/"a", "switch", "--detach", first)
            with self.assertRaises(ValueError):
                team.status(repo, "case")
            with self.assertRaises(ValueError):
                team.sync(repo, "case", publish=True)

    def test_watch_reports_transitions_only(self):
        args = Namespace(repo=Path("."), operation="watch", session="x", json=True, interval=1)
        stream = io.StringIO()
        with patch.object(team, "status", side_effect=[{"v":1},{"v":1},{"v":2},KeyboardInterrupt]), \
                patch("astra.team_cli.time.sleep"), redirect_stdout(stream):
            self.assertEqual(run_team(args), 0)
        self.assertEqual([json.loads(line) for line in stream.getvalue().splitlines()],
                         [{"v":1}, {"v":2}])
