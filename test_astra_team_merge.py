"""All refs, object writes, worktrees and indexes in these tests are disposable."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from astra.team_merge import git, integrate, run_git


PREFIX = "refs/heads/astra/demo/"
BRANCH = PREFIX + "integration"
FILE = "总账 模块.cs"
ORIGINAL = b"one\n2\n3\n4\n5\n6\n7\n8\nnine\n"


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="astra-merge-test-")
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "temporary repo"
        self.repo.mkdir()
        self.git("init", "--quiet", "--template=", "-b", "main")
        self.files = {FILE: ORIGINAL, "blob.bin": b"\0original", "old.cs": b"base\n",
                      ".gitattributes": b"*.cs merge=custom\n"}
        self.base = self.commit(self.files)
        self.git("update-ref", "refs/heads/main", self.base)
        self.git("update-ref", BRANCH, self.base)
        self.git("read-tree", "HEAD")
        self.git("checkout-index", "--all")
        self.tips = {}

    def git(self, *args, **kw):
        return git(self.repo, *args, **kw)

    def commit(self, files, parent=None):
        entries = []
        for path, content in sorted(files.items()):
            blob = self.git("hash-object", "-w", "--stdin", stdin=content).strip()
            entries.append(b"100644 blob " + blob + b"\t" + path.encode() + b"\0")
        tree = self.git("mktree", "-z", stdin=b"".join(entries)).decode().strip()
        parents = ["-p", parent] if parent else []
        return self.git("commit-tree", tree, *parents, "-m", "fixture").decode().strip()

    def worker(self, agent, edits):
        files = {k: v for k, v in {**self.files, **edits}.items() if v is not None}
        tip = self.commit(files, self.tips.get(agent, self.base))
        self.git("update-ref", PREFIX + agent, tip)
        self.tips[agent] = tip
        return tip

    def integrate(self, publish=False):
        return integrate(self.repo, "demo", self.base, self.tips, publish=publish)

    def test_three_agents_same_file_dirty_checkout_preview_and_incremental_publish(self):
        self.worker("codex", {FILE: ORIGINAL.replace(b"one", b"ONE")})
        self.worker("claude", {FILE: ORIGINAL.replace(b"5", b"middle")})
        self.worker("antigravity", {FILE: ORIGINAL.replace(b"nine", b"NINE")})
        expected = b"ONE\n2\n3\n4\nmiddle\n6\n7\n8\nNINE\n"
        dirty = self.repo / FILE
        dirty.write_bytes(b"unrelated staged content\n")
        self.git("add", "--", FILE)
        dirty.write_bytes(b"and an unstaged change\n")
        index = self.repo / ".git" / "index"
        initial = (dirty.read_bytes(), index.read_bytes(), self.git("rev-parse", "HEAD"))
        refs = self.git("show-ref")
        # Neither an external merge driver nor a reference-transaction hook may run.
        self.git("config", "merge.custom.driver", "exit 1")
        hook = self.repo / ".git" / "hooks" / "reference-transaction"
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(b"#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        with patch.dict(os.environ, {"GIT_INDEX_FILE": str(index.parent / "foreign-index"),
                                     "GIT_DIR": str(self.repo / "wrong")}):
            preview = self.integrate()
        self.assertEqual(preview["status"], "ready")
        self.assertEqual(preview["previous"], self.base)
        self.assertEqual(self.git("show-ref"), refs)
        self.assertEqual(self.git("cat-file", "blob", preview["commit"] + ":" + FILE), expected)
        self.tips = dict(reversed(self.tips.items()))
        published = self.integrate(True)
        self.assertEqual(published, dict(preview, status="merged"))
        first = published["commit"]
        self.assertEqual(self.git("rev-parse", BRANCH).decode().strip(), first)
        current = first
        for agent in sorted(self.tips, reverse=True):
            parent, worker = self.git("log", "-1", "--format=%P", current).decode().split()
            self.assertEqual(worker, self.tips[agent])
            current = parent
        self.assertEqual(current, self.base)
        self.assertEqual(self.integrate(True)["status"], "unchanged")
        updated = self.worker("codex", {FILE: ORIGINAL.replace(b"one", b"ONE-again")})
        second = self.integrate(True)
        self.assertEqual(second["previous"], first)
        self.assertEqual(self.git("log", "-1", "--format=%P", BRANCH).decode().split(), [first, updated])
        self.assertEqual(self.git("cat-file", "blob", BRANCH + ":" + FILE),
                         expected.replace(b"ONE", b"ONE-again"))
        self.assertEqual(initial, (dirty.read_bytes(), index.read_bytes(), self.git("rev-parse", "HEAD")))
        self.assertFalse((index.parent / "foreign-index").exists())

    def test_conflicts_are_not_published_and_only_text_gets_marker_hints(self):
        self.worker("antigravity", {"new.cs": b"independent\n"})
        edits = {FILE: ORIGINAL.replace(b"5", b"left"), "blob.bin": b"\0left",
                 "old.cs": None, "large.cs": b"a" * 270000}
        self.worker("claude", edits)
        self.worker("codex", {FILE: ORIGINAL.replace(b"5", b"right"), "blob.bin": b"\0right",
                              "old.cs": b"changed\n", "large.cs": b"b" * 270000})
        refs = self.git("show-ref")
        outcome = self.integrate(True)
        self.assertEqual(outcome["status"], "conflict")
        self.assertIsNone(outcome["commit"])
        self.assertEqual(outcome["agent"], "codex")
        self.assertEqual(outcome["conflicts"], sorted(edits))
        self.assertEqual(outcome["conflict_markers"], [dict(path=FILE, lines=[5, 7, 9])])
        self.assertEqual(self.git("show-ref"), refs)

    def test_checked_out_integration_in_another_worktree_is_protected(self):
        self.worker("codex", {FILE: b"updated\n"})
        checkout = self.repo.parent / "linked"
        self.git("worktree", "add", "--quiet", str(checkout), "astra/demo/integration")
        self.assertEqual(self.integrate()["status"], "ready")
        with self.assertRaisesRegex(ValueError, "工作树"):
            self.integrate(True)
        self.assertEqual(git(checkout, "rev-parse", "HEAD").decode().strip(), self.base)

    def test_expected_commit_is_full_and_still_checked_on_unchanged_publish(self):
        self.worker("codex", {FILE: b"updated\n"})
        preview = self.integrate()["commit"]
        for invalid in (preview[:8], "HEAD", "", False, "x" * len(preview)):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "--expect"):
                integrate(self.repo, "demo", self.base, self.tips, publish=True, expect=invalid)
        with self.assertRaisesRegex(ValueError, "--apply"):
            integrate(self.repo, "demo", self.base, self.tips, expect=preview)
        self.assertEqual(self.git("rev-parse", BRANCH).decode().strip(), self.base)
        result = integrate(self.repo, "demo", self.base, self.tips, publish=True, expect=preview.upper())
        self.assertEqual(result["commit"], preview)
        repeat = integrate(self.repo, "demo", self.base, self.tips, publish=True, expect=preview)
        self.assertEqual(repeat["status"], "unchanged")
        stale = integrate(self.repo, "demo", self.base, self.tips, publish=True, expect=self.base)
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(stale["actual"], preview)
        self.assertEqual(self.git("rev-parse", BRANCH).decode().strip(), preview)

    def test_transaction_refuses_worker_or_integration_race(self):
        tip = self.worker("codex", {FILE: b"new\n"})
        self.git("update-ref", PREFIX + "idle", self.base)
        self.tips["idle"] = self.base
        for moving in (PREFIX + "idle", BRANCH):
            with self.subTest(branch=moving):
                def race(repo, *args, **kwargs):
                    if args[0] == "update-ref" and "--stdin" in args:
                        git(repo, "update-ref", moving, tip, self.base)
                    return git(repo, *args, **kwargs)

                with patch("astra.team_merge.git", side_effect=race), self.assertRaises(ValueError):
                    self.integrate(True)
                expected = tip if moving == BRANCH else self.base
                self.assertEqual(self.git("rev-parse", BRANCH).decode().strip(), expected)
                self.git("update-ref", moving, self.base, tip)

    def test_ref_and_ancestry_validation(self):
        tip = self.worker("codex", {FILE: b"new\n"})
        for name, value in (("codex", self.base), ("codex", "HEAD"),
                            ("integration", self.base), ("x\nstart", tip)):
            with self.subTest(name=name), self.assertRaises(ValueError):
                integrate(self.repo, "demo", self.base, {name: value}, publish=True)
        self.git("symbolic-ref", PREFIX + "codex", "refs/heads/main")
        with self.assertRaises(ValueError):
            integrate(self.repo, "demo", self.base, {"codex": self.base})
        foreign = self.commit({"other": b"unrelated"})
        self.git("update-ref", PREFIX + "other", foreign)
        with self.assertRaises(ValueError):
            integrate(self.repo, "demo", self.base, {"other": foreign})
        self.assertEqual(run_git(self.repo, "merge-base", "--is-ancestor", self.base, foreign,
                                 ok=(0, 1)).returncode, 1)


if __name__ == "__main__":
    unittest.main()
