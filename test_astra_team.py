"""Local session boundaries, dirty files, concurrency and command handling."""
from contextlib import redirect_stdout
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
from astra.team_cli import run_team
from tools.demo_team import fixture, FILE, head


class SessionTests(unittest.TestCase):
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
