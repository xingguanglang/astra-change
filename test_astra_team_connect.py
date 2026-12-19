"""Client config generation never starts a model, MCP server or client process."""
import json
import os
from pathlib import Path
import sys
import subprocess
from tempfile import TemporaryDirectory
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from astra import team
from astra.team_connect import connect, probe
from astra.team_merge import git


class ConnectTests(unittest.TestCase):
    def test_settings_checks_do_not_execute_local_entries(self):
        worker = self.work / "alpha"
        for client in ("codex", "claude", "antigravity"):
            info = connect(worker, "sprint", client)
            location = worker / info["location"]
            location.parent.mkdir(exist_ok=True)
            source = info["config"]
            text = source if isinstance(source, str) else json.dumps(source)
            with self.subTest(client=client), patch("astra.team_connect._roundtrip", return_value="ready") as run:
                self.assertFalse(location.exists())
                try:
                    self.assertEqual(probe(worker, "sprint", client, saved=True)["status"], "missing_config")
                    for content, status in [
                            ("{bad file", "invalid_config"),
                            ("X"*1_048_577, "invalid_config"),
                            (text.replace("serve", "other") if client != "codex" else text.replace('"serve"', '"other"'),
                             "different_config")]:
                        location.write_text(content, encoding="utf8")
                        report = probe(worker, "sprint", client, saved=True)
                        self.assertEqual(report["status"], status)
                        self.assertFalse(report["ok"])
                        self.assertNotIn(self.root.name, json.dumps(report))
                        run.assert_not_called()
                    location.write_text(text, encoding="utf-8-sig")
                    report = probe(worker, "sprint", client, saved=True)
                    self.assertTrue(report["ok"])
                    self.assertFalse(report["vendor_started"])
                    run.assert_awaited_once()
                finally:
                    location.unlink(missing_ok=True)

    def test_no_saved_client_file_needed_for_direct_check(self):
        with patch("astra.team_connect._roundtrip", side_effect=RuntimeError(str(self.repo))):
            response = probe(self.work / "alpha", "sprint", "codex")
            self.assertEqual(response["status"], "server_failed")
            self.assertNotIn(self.root.name, json.dumps(response))
            self.assertFalse(response["checked_saved"])

    def test_standalone_zipapp_without_mcp_has_a_fixed_diagnostic(self):
        from tools.package_team import build
        path = self.root / "status-check.pyz"
        build(path)
        cmd = [sys.executable, "-I", "-S", str(path), "probe", str(self.work / "alpha"), "sprint", "claude", "--json"]
        p = subprocess.run(cmd, capture_output=True, timeout=60)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["status"], "mcp_missing")

    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory(prefix="astra-connect-")
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        cls.repo = cls.root / "main"
        cls.repo.mkdir()
        git(cls.repo, "init", "--quiet", "--template=", "-b", "main")
        git(cls.repo, "commit", "--quiet", "--allow-empty", "-m", "fixture")
        cls.work = cls.root / "协作 worktrees"
        team.start(cls.repo, "sprint", agents=["alpha", "beta"], directory=cls.work)
        cls.archive = cls.root / "Local 工具.pyz"
        with ZipFile(cls.archive, "w") as z:
            z.writestr("__main__.py", "raise AssertionError('must not run')")

    def test_codex_toml_preserves_arguments_and_escaping(self):
        worker = self.work / "alpha"
        nested = worker / "subdir"
        nested.mkdir()
        executable = str(self.root) + '\\unusual "name" 🚀\\python.exe'
        with patch("astra.team_connect.sys", SimpleNamespace(executable=executable)):
            info = connect(nested, "sprint", "codex", archive=self.archive)
        self.assertEqual(info["worker"], "alpha")
        self.assertEqual(info["cwd"], str(worker))
        self.assertEqual(info["location"], ".codex/config.toml")
        settings = tomllib.loads(info["config"])
        self.assertEqual(settings, {"mcp_servers": {"astra_live": {
            "command": executable, "args": ["-I", str(self.archive), "serve", str(worker), "sprint"],
            "enabled_tools": ["team_status"],
        }}})
        self.assertFalse((worker / info["location"]).exists())

    def test_json_clients_bind_the_requested_worker_only(self):
        for client, agent, location, extra in (
            ("claude", "alpha", ".mcp.json", {"type": "stdio"}),
            ("antigravity", "beta", ".agents/mcp_config.json", {"enabledTools": ["team_status"]}),
        ):
            with self.subTest(client=client):
                worker = self.work / agent
                info = connect(worker, "sprint", client)
                self.assertEqual(json.loads(json.dumps(info)), info)
                self.assertEqual((info["session"], info["client"], info["worker"], info["server"]),
                                 ("sprint", client, agent, "astra_live"))
                self.assertEqual(info["location"], location)
                self.assertIn("Do not commit", info["instructions"])
                self.assertEqual(info["config"], {"mcpServers": {"astra_live": {
                    "command": sys.executable,
                    "args": ["-I", "-m", "astra.team_entry", "serve", str(worker), "sprint"],
                    **extra,
                }}})
                self.assertFalse((worker / location).exists())
                self.assertEqual(git(worker, "status", "--porcelain"), b"")

    def test_unassigned_caller_unknown_session_or_client(self):
        with self.assertRaisesRegex(ValueError, "assigned worker"):
            connect(self.repo, "sprint", "codex")
        worker = self.work / "alpha"
        with self.assertRaises(ValueError):
            connect(worker, "unknown", "codex")
        for bad in ("other", "", None, []):
            with self.subTest(client=bad), self.assertRaises(ValueError):
                connect(worker, "sprint", bad)

    def test_archive_must_be_a_regular_pyz(self):
        folder = self.root / "folder.pyz"
        folder.mkdir()
        other = self.root / "other.zip"
        other.write_bytes(self.archive.read_bytes())
        bad = [self.root / "missing.pyz", folder, other, ""]
        link = self.root / "link.pyz"
        try:
            os.symlink(self.archive, link)
        except OSError:
            pass  # Some Windows accounts cannot create symlinks.
        else:
            bad.append(link)
        for path in bad:
            with self.subTest(path=path), self.assertRaises(ValueError):
                connect(self.work / "alpha", "sprint", "codex", archive=path)
