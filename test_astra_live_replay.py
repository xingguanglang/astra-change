"""Recorded edits are input bytes, never imported or executed."""
import unittest

from tools import replay_clients as replay


class LiveReplayTests(unittest.TestCase):
    def test_three_client_history(self):
        report = replay.run()
        self.assertTrue(report["ok"])
        self.assertTrue(report["original_untouched"])
        self.assertEqual(report["model_calls"], 0)
        self.assertFalse(report["recorded_code_executed"])
        clean, clash, repair = report["rounds"]
        self.assertEqual([r["dirty_apply"] for r in report["rounds"]], ["dirty"] * 3)
        self.assertEqual([r["preview"] for r in report["rounds"]], ["ready", "conflict", "ready"])
        self.assertEqual([r["apply"] for r in report["rounds"]], ["merged", "conflict", "merged"])
        self.assertEqual(clean["integrated_sha256"], replay.CLEAN_SHA256)
        self.assertTrue(clean["all_fast_forwarded"])
        self.assertTrue(clash["integration_unchanged"])
        self.assertTrue(clash["proposals_preserved"])
        self.assertEqual(clash["conflicts"], ["astra/team_cli.py"])
        self.assertEqual(len(set(clash["file_sha256"].values())), 3)
        self.assertTrue(repair["all_fast_forwarded"])
        self.assertTrue(repair["stale_preview_rejected"])
        self.assertEqual(set(repair["file_sha256"].values()), {replay.FINAL_SHA256})
        self.assertEqual(repair["consensus_seconds"], 3)

    def test_tampered_edit_or_path_fails_before_writing(self):
        base, rounds = replay.read_inputs()
        original = rounds[0]["agents"][0]
        lines = list(original["diff"])
        pos = next(i for i in range(5, len(lines)) if lines[i].startswith("+"))
        lines[pos] += "  # unexpected edit"
        with self.assertRaisesRegex(ValueError, "file_sha256"):
            replay.patch_file(base, dict(original, diff=lines))
        lines[3] = "+++ b/other.py"
        with self.assertRaisesRegex(ValueError, "target"):
            replay.patch_file(base, dict(original, diff=lines))


if __name__ == "__main__":
    unittest.main()
