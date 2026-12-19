"""Exercise the portable artifact without access to site-packages or the source tree."""
import json
from pathlib import Path
import subprocess
import sys
import tomllib
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from astra import __version__
from astra.team_merge import git
from tools import package_team


class TeamZipTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.app = self.root / "portable tools" / "astra-team.pyz"

    def isolated(self, *args):
        proc = subprocess.run([sys.executable, "-I", "-S", *args], cwd=self.root,
                              capture_output=True, timeout=90)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        return proc.stdout

    def test_exact_members_and_repeatable_script_build(self):
        package_team.build(self.app)
        first = self.app.read_bytes()
        self.isolated(package_team.ROOT / "tools/package_team.py", "--out", self.app)
        self.assertEqual(first, self.app.read_bytes())
        members = {"LICENSE", "astra/__init__.py", "astra/team.py", "astra/team_cli.py",
                   "astra/team_merge.py", "astra/team_mcp.py", "astra/team_entry.py", "astra/storage.py",
                   "astra/team_connect.py", "astra/team_verify.py", "astra/team_unittest.py"}
        with ZipFile(self.app) as archive:
            self.assertEqual(archive.namelist(), sorted(members | {"__main__.py"}))
            for name in members:
                self.assertEqual(archive.read(name), (package_team.ROOT / name).read_bytes())
        version = self.isolated(self.app, "--version").decode().strip()
        self.assertEqual(version, f"astra-team {__version__}")

    def test_isolated_start_note_status(self):
        package_team.build(self.app)
        repo = self.root / "repo"
        work = self.root / "agent worktrees"
        repo.mkdir()
        git(repo, "init", "--quiet", "--template=", "-b", "main")
        git(repo, "commit", "--quiet", "--allow-empty", "-m", "baseline")
        state = json.loads(self.isolated(self.app, "start", repo, "demo", "--dir", work, "--json"))
        self.assertEqual(set(state["workers"]), {"claude", "codex", "antigravity"})
        settings = tomllib.loads(self.isolated(self.app, "connect", work / "codex", "demo", "codex").decode())
        server = settings["mcp_servers"]["astra_live"]
        self.assertEqual(server["args"], ["-I", str(self.app.resolve()), "serve", str((work/"codex").resolve()), "demo"])
        self.assertEqual(server["enabled_tools"], ["team_status"])
        wrapper = json.loads(self.isolated(self.app, "connect", work/"claude", "demo", "claude", "--json"))
        self.assertEqual(wrapper["worker"], "claude")
        self.assertEqual(wrapper["config"]["mcpServers"]["astra_live"]["args"][1], str(self.app.resolve()))
        note = json.loads(self.isolated(self.app, "note", work / "codex", "demo", "Review fees",
                                        "--files", "Pricing.cs", "--json"))
        self.assertEqual(note["agent"], "codex")
        status = json.loads(self.isolated(self.app, "status", work / "claude", "demo", "--json"))
        self.assertEqual(status["workers"]["codex"]["note"], "Review fees")
        self.assertEqual(status["workers"]["codex"]["files"], ["Pricing.cs"])
        self.assertEqual(status["integration_head"], state["base"])

    def test_failed_replace_preserves_prior_build(self):
        self.app.parent.mkdir()
        self.app.write_bytes(b"existing archive")
        with patch.object(package_team.os, "replace", side_effect=OSError("busy")):
            with self.assertRaises(OSError):
                package_team.build(self.app)
        self.assertEqual(self.app.read_bytes(), b"existing archive")
        self.assertEqual(list(self.app.parent.iterdir()), [self.app])
        with self.assertRaises(ValueError):
            package_team.build(self.app.with_suffix(".py"))


if __name__ == "__main__":
    unittest.main()
