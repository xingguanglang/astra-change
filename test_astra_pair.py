"""Integration tests using real, isolated Git histories."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from astra.pair import audit


POLICY = """[[rules]]
id = "boundary"
kind = "forbid_type"
scope = "Api/**"
type = "Database"
"""
STRICT = POLICY + """
[[rules]]
id = "single-writer"
kind = "restrict_call"
type = "Inventory"
method = "TryAdd"
allow = ["Services/**"]
"""
BYPASS = "class Controller { void Claim() { Inventory.TryAdd(1); } }"
BAD = "class Legacy { Database storage; }"


class PairTest(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), "-c", "user.name=Fixture",
             "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
             "-c", "core.autocrlf=false", "-c", "core.hooksPath=" + str(self.repo / "no-hooks"),
             *args], encoding="utf-8").strip()

    def setUp(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.repo = Path(self.enterContext(TemporaryDirectory())) / "Astra pair"
        self.repo.mkdir()
        self.git("init", "-q")
        self.base = self.commit({
            "astra.toml": POLICY,
            "Inventory.cs": "static class Inventory { public static void TryAdd(int n) {} }",
        })

    def commit(self, changes, parent=None):
        if parent:
            self.git("switch", "--quiet", "--detach", parent)
        for path, value in changes.items():
            dest = self.repo / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            if value is None:
                dest.unlink()
            else:
                dest.write_text(value, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def cli(self, left, right, code):
        run = subprocess.run(
            [sys.executable, "-B", "-m", "astra", "pair", str(self.repo), left, right,
             "--json", "--no-cache"], cwd=Path(__file__).resolve().parent,
            capture_output=True, encoding="utf-8")
        self.assertEqual(run.returncode, code, run.stderr + run.stdout)
        return json.loads(run.stdout)

    def test_combined_only_never_touches_worktree_index_or_objects(self):
        a = self.commit({"astra.toml": STRICT})
        b = self.commit({"Api/Controller.cs": BYPASS}, self.base)
        self.git("branch", "strict", a)
        (self.repo / "astra.toml").write_text("invalid", encoding="utf-8")
        (self.repo / "Local.cs").write_text("untracked", encoding="utf-8")

        def snapshot():
            return {f: f.read_bytes() for f in self.repo.rglob("*") if f.is_file()}

        before = snapshot()
        result = audit(self.repo, "strict", "HEAD", self.repo.parent / "cache.db")
        self.assertEqual(snapshot(), before)
        self.assertEqual((result["base"], result["left"], result["right"]), (self.base, a, b))
        self.assertEqual(result["status"], "interaction")
        rows = result["findings"]
        for name in ("base", "left", "right"):
            self.assertEqual(rows[name], [])
        issue, = rows["combined"]
        self.assertEqual((issue["rule"], issue["path"]), ("single-writer", "Api/Controller.cs"))
        self.assertEqual(audit(self.repo, b, a)["findings"], rows)
        self.assertEqual(self.cli("strict", "HEAD", 1), result)

    def test_clean_identical_changes_and_authorized_call(self):
        a = self.commit({"astra.toml": STRICT})
        b = self.commit({"astra.toml": STRICT, "Services/Rewards.cs": BYPASS}, self.base)
        result = audit(self.repo, a, b)
        self.assertEqual(result["status"], "clean")
        self.assertFalse(any(result["findings"].values()))
        self.assertEqual(self.cli(a, b, 0), result)

    def test_conflicting_policy_and_source_do_not_guess(self):
        a = self.commit({"astra.toml": STRICT, "New.cs": BYPASS})
        b = self.commit({"astra.toml": POLICY + "# note", "New.cs": BYPASS + "\n"}, self.base)
        result = audit(self.repo, a, b)
        self.assertEqual(result["status"], "indeterminate")
        self.assertEqual(result["overlaps"], ["New.cs", "astra.toml"])
        self.assertEqual(result["findings"]["left"][0]["rule"], "single-writer")
        self.assertEqual(result["findings"]["combined"], [])
        self.assertEqual(self.cli(a, b, 2), result)

    def test_dirty_base_disqualifies_even_if_both_sides_fix_it(self):
        old = self.commit({"Api/Old.cs": BAD})
        a = self.commit({"Api/Old.cs": None, "astra.toml": STRICT})
        b = self.commit({"Api/Old.cs": None, "Api/Controller.cs": BYPASS}, old)
        result = audit(self.repo, a, b)
        self.assertEqual(result["status"], "preexisting")
        self.assertEqual({k for k, rows in result["findings"].items() if rows},
                         {"base", "combined"})
        self.assertEqual(self.cli(a, b, 1), result)

    def test_dirty_branch_and_delete_modify_conflict(self):
        a = self.commit({"Api/Old.cs": BAD})
        b = self.commit({"astra.toml": STRICT}, self.base)
        self.assertEqual(audit(self.repo, a, b)["status"], "preexisting")
        deleted = self.commit({"Api/Old.cs": None}, a)
        modified = self.commit({"Api/Old.cs": BYPASS}, a)
        self.assertEqual(audit(self.repo, deleted, modified)["overlaps"], ["Api/Old.cs"])

    def test_reject_unrelated_and_criss_cross_histories(self):
        a = self.commit({"A.cs": "class A {}"})
        b = self.commit({"B.cs": "class B {}"}, self.base)
        tree = self.git("rev-parse", "HEAD^{tree}")
        other = self.git("commit-tree", tree, "-m", "orphan")
        with self.assertRaises(ValueError):
            audit(self.repo, a, other)
        left = self.git("commit-tree", tree, "-p", a, "-p", b, "-m", "left")
        right = self.git("commit-tree", tree, "-p", b, "-p", a, "-m", "right")
        with self.assertRaisesRegex(ValueError, "唯一"):
            audit(self.repo, left, right)

    def test_file_directory_collision(self):
        a = self.commit({"Nested.cs": BYPASS})
        b = self.commit({"Nested.cs/More.cs": BYPASS}, self.base)
        result = audit(self.repo, a, b)
        self.assertEqual(result["status"], "indeterminate")
        self.assertEqual(result["overlaps"], ["Nested.cs", "Nested.cs/More.cs"])

    def test_conflicts_survive_missing_sources_and_malformed_policy(self):
        a = self.commit({"Inventory.cs": None, "astra.toml": STRICT})
        b = self.commit({"Inventory.cs": BYPASS, "astra.toml": "[invalid"}, self.base)
        result = audit(self.repo, a, b)
        self.assertEqual(result["status"], "indeterminate")
        self.assertEqual(result["overlaps"], ["Inventory.cs", "astra.toml"])
        for side in ("left", "right"):
            self.assertEqual(result["findings"][side][0]["rule"], "astra.unavailable")

    def test_reject_cache_in_checkout_and_incomplete_history(self):
        cache = self.repo / "cache.db"
        with self.assertRaisesRegex(ValueError, "缓存"):
            audit(self.repo, "HEAD", "HEAD", cache)
        self.assertFalse(cache.exists())
        (self.repo / ".git" / "shallow").write_text(self.base + "\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "浅克隆"):
            audit(self.repo, "HEAD", "HEAD")


if __name__ == "__main__":
    unittest.main()
