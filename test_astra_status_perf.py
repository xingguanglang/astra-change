"""Verify fast status reads retain the same branch and worktree checks."""
from collections import Counter
import subprocess
import unittest
from unittest.mock import patch

from astra import team
from tools.demo_team import FILE, commit, fixture


CLEAN = Counter({"rev-parse": 4, "worktree": 1, "for-each-ref": 1, "config": 3, "status": 3})


def measured(repo):
    counts = Counter()
    run = subprocess.run

    def track(cmd, *args, **kwargs):
        if cmd[0] == "git":
            op = next((s for s in cmd if s in CLEAN or s in ("diff", "rev-list")), "other")
            counts[op] += 1
        return run(cmd, *args, **kwargs)

    with patch("subprocess.run", track):
        data = team.status(repo, "trial")
    return counts, data


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.repo, self.work, self.base = self.enterContext(fixture())
        self.work = self.work.with_name("workers with spaces")
        self.state = team.start(self.repo, "trial", directory=self.work)
        self.integration = "refs/heads/" + self.state["integration"]

    def test_twelve_calls_without_skipping_dirty_and_note_checks(self):
        counts, result = measured(self.repo)
        self.assertEqual(counts, CLEAN)
        self.assertEqual(sum(counts.values()), 12)
        self.assertEqual(result["integration_head"], self.base)
        self.assertEqual(result["overlaps"], [])
        for row in result["workers"].values():
            self.assertEqual((row["head"], row["behind"], row["ahead"]), (self.base, 0, 0))
            self.assertEqual((row["dirty"], row["changed"]), ([], []))
        team.note(self.work / "claude", "trial", "review note", ["notes.txt"])
        (self.work / "codex" / "notes.txt").write_text("pending")
        counts, result = measured(self.work / "codex")
        self.assertEqual(counts, CLEAN)
        self.assertEqual(result["overlaps"], [{"path": "notes.txt", "agents": ["claude", "codex"]}])

    def test_different_heads_have_real_counts_and_diffs(self):
        for name in ("codex", "claude"):
            worker = self.work / name
            (worker / FILE).write_text(name)
            sha = commit(worker, name)
            if name == "codex":
                team.git(self.repo, "update-ref", self.integration, sha, self.base)
        (self.work / "antigravity" / FILE).write_text("pending")
        counts, state = measured(self.repo)
        self.assertEqual(counts, CLEAN + Counter({"rev-list": 2, "diff": 1}))
        workers = state["workers"]
        for name, expected in {"codex": (0, 0, [], []), "claude": (1, 1, [FILE], []),
                               "antigravity": (1, 0, [], [FILE])}.items():
            row = workers[name]
            self.assertEqual((row["behind"], row["ahead"], row["changed"], row["dirty"]), expected)
        self.assertEqual(state["overlaps"], [{"path": FILE, "agents": ["antigravity", "claude"]}])

    def test_symbolic_or_missing_integration_is_not_a_direct_commit(self):
        team.git(self.repo, "symbolic-ref", self.integration, "refs/heads/main")
        with self.assertRaises(ValueError):
            team.status(self.repo, "trial")
        team.git(self.repo, "symbolic-ref", "--delete", self.integration)
        with self.assertRaises(ValueError):
            team.status(self.repo, "trial")
        # for-each-ref patterns may return descendants of an absent exact name.
        team.git(self.repo, "update-ref", self.integration + "/other", self.base)
        with self.assertRaises(ValueError):
            team.status(self.repo, "trial")

    def test_worker_identity_is_still_checked_against_registration(self):
        worker = self.work / "codex"
        real_git = team.git
        branch = "refs/heads/astra/trial/codex"
        for fields in ((self.repo, self.repo / ".git", branch),
                       (worker, self.repo, branch), (worker, self.repo / ".git", "HEAD"),
                       (worker, self.repo / ".git", "refs/heads/main"),
                       (worker, self.repo / ".git", branch, "extra")):
            def respond(repo, *args, **kwargs):
                if repo == worker and args[0] == "rev-parse":
                    return ("\n".join(map(str, fields)) + "\n").encode()
                return real_git(repo, *args, **kwargs)
            with self.subTest(fields=fields), patch.object(team, "git", side_effect=respond):
                with self.assertRaises(ValueError):
                    team.status(self.repo, "trial")


if __name__ == "__main__":
    unittest.main()
