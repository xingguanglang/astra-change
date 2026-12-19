"""Exercise the scripted clients against actual isolated Git worktrees."""
import json
import os
import shutil
import unittest
from unittest.mock import patch

from tools import demo_team


class TeamDemoTests(unittest.TestCase):
    def test_fixture_edits_each_change_exactly_one_line(self):
        for fees, changes in ((demo_team.BASE, demo_team.SEPARATE),
                              (dict(demo_team.SEPARATE.values()), demo_team.COMPETING)):
            original = demo_team.source(fees).splitlines()
            indexes = []
            for method, cents in changes.values():
                proposed = demo_team.source({**fees, method: cents}).splitlines()
                changed = [i for i, (a, b) in enumerate(zip(original, proposed, strict=True)) if a != b]
                self.assertEqual(len(changed), 1)
                indexes.extend(changed)
            self.assertEqual(len(set(indexes)), 3 if changes is demo_team.SEPARATE else 1)

    @unittest.skipUnless(shutil.which("git"), "Git is required for the worktree demo")
    def test_three_concurrent_edits_then_conflict_leave_main_untouched(self):
        with patch.dict(os.environ, GIT_DIR="not-a-repo", GIT_AUTHOR_NAME="PRIVATE_DEMO_ID",
                        GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="commit.gpgSign",
                        GIT_CONFIG_VALUE_0="true"):
            previous = dict(os.environ)
            report = demo_team.run()
            self.assertEqual(dict(os.environ), previous)
        self.assertTrue(report["ok"])
        self.assertEqual(report["model_calls"], 0)
        self.assertFalse(report["csharp_executed"])
        self.assertEqual(report["workers"], ["codex", "claude", "antigravity"])
        first, second = report["different_methods"], report["same_line"]
        self.assertEqual(first["overlap"], {"path": "DeliveryFees.cs", "agents": report["workers"]})
        self.assertEqual(first["overlap"], second["overlap"])
        self.assertEqual(first["preview"], "ready")
        self.assertTrue(first["preview_ref_unchanged"])
        self.assertEqual(first["status"], "merged")
        self.assertEqual(first["integrated_cents"], {"Standard": 120, "Express": 300, "Pickup": 25})
        self.assertEqual(first["fast_forwarded"], report["workers"])
        self.assertEqual(second["status"], "conflict")
        self.assertEqual(second["conflicts"], ["DeliveryFees.cs"])
        self.assertEqual(len(set(second["proposed_cents"].values())), 3)
        self.assertTrue(second["integration_ref_unchanged"])
        self.assertTrue(second["worker_commits_preserved"])
        self.assertEqual(report["main"], {"head_unchanged": True, "worktree_unchanged": True})
        text = json.dumps(report)
        for fragment in ("PRIVATE_DEMO_ID", "astra-team-demo-", "/", "\\", "@"):
            self.assertNotIn(fragment, text)


if __name__ == "__main__":
    unittest.main()
