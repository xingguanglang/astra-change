"""Native Coverlet JSON, path isolation and the line-evidence import boundary."""
from pathlib import PureWindowsPath
import unittest
from unittest.mock import patch

from astra.coverlet import from_coverlet
from astra.graph import Graph, impact
from astra.index import build
from astra.observed import import_observations


PATH = "src/Fee.cs"
HASHES = {PATH: "a"*64, "Tests.cs": "b"*64}
WIN = str(PureWindowsPath("Q:", "\\", "ci", "source"))


def document(lines):
    return {"App.Fee": {"System.Int32 App.Fee::Get()": {
        "Lines": lines, "Branches": [{"Line": 17, "Hits": 5}]}}}


def report(path, lines):
    return {"App.dll": {path: document(lines)}}


class CoverletTests(unittest.TestCase):
    def test_join_within_a_test_only_and_keep_all_baseline_hashes(self):
        first = report(PATH, {"20": 1, "4": 0, "8": 3})
        first["App.dll"][PATH]["App.Fee"]["Overload"] = {"Lines": {"8": 9, "2": 1}}
        first["App.dll"][PATH]["Other"] = {"OtherMethod": {"Lines": {"7": 2}}}
        first["App.dll"]["generated/Fee.cs"] = document({"888": 1})
        first["Second.dll"] = {"src\\Fee.cs": document({"10": 1, "7": 1})}
        reports = {"Suite.Pay": first, "Suite.Check": report(PATH, {"4": 1}),
                   "Suite.None": report(PATH, {"4": 0})}
        result = from_coverlet(HASHES, reports)
        self.assertEqual(result, {
            "schema": 1, "hashes": HASHES,
            "tests": {"Suite.Pay": {PATH: [2, 7, 8, 10, 20]}, "Suite.Check": {PATH: [4]},
                      "Suite.None": {}},
        })
        self.assertIsNot(result["hashes"], HASHES)

    def test_explicit_windows_and_posix_roots_without_file_access(self):
        with patch("builtins.open", side_effect=AssertionError("no file reads")), \
                patch("pathlib.Path.resolve", side_effect=AssertionError("no resolution")):
            for root, name in (
                    (WIN + "\\", WIN.lower() + "\\src\\Fee.cs"),
                    (WIN, WIN.replace("\\", "/") + "/" + PATH),
                    ("/ci/源码/", "/ci/源码/" + PATH), ("/", "/" + PATH),
                    ("", "./src/Fee.cs"), ("/ci/源码", PATH)):
                with self.subTest(name=name):
                    result = from_coverlet(HASHES, {"Suite.Pay": report(name, {"9": 1})},
                                           source_root=root)
                    self.assertEqual(result["tests"]["Suite.Pay"], {PATH: [9]})

    def test_no_case_guess_basename_guess_or_suffix_matching(self):
        for path in ("Fee.cs", "src/fee.cs", "other/src/Fee.cs"):
            raw = from_coverlet(HASHES, {"Suite.Pay": report(path, {"7": 2})})
            self.assertEqual(raw["tests"], {"Suite.Pay": {}})

    def test_no_traversal_prefix_confusion_or_implicit_root(self):
        for root, name in (
                ("", "/ci/" + PATH), ("", WIN + "/" + PATH), ("", "../" + PATH),
                ("", "src\\..\\Fee.cs"), ("", "Q:src/Fee.cs"), ("", "\\src\\Fee.cs"),
                ("", "https://example.invalid/src/Fee.cs"), ("", "src/\0Fee.cs"),
                ("/ci", "/ci-other/" + PATH), ("/ci", "/CI/" + PATH),
                ("/ci", "/ci/../ci/" + PATH), ("/ci", WIN + "/" + PATH),
                (WIN, WIN + "-other/" + PATH), ("relative", PATH), ("/ci/../ci", PATH)):
            with self.subTest(root=root, name=name), self.assertRaises(ValueError):
                from_coverlet(HASHES, {"Suite.Pay": report(name, {"1": 1})}, source_root=root)

    def test_malformed_or_unlabelled_reports_fail(self):
        for reports in ([], report(PATH, {"1": 7}), {" ": {}}, {"Suite.Pay": []},
                        {"Suite.Pay": {"App.dll": {PATH: {"Class": {"Method": {}}}}}}):
            with self.subTest(reports=reports), self.assertRaises(ValueError):
                from_coverlet(HASHES, reports)
        for lines in (None, [], {"0": 1}, {"-1": 2}, {"1.5": 2}, {"1": -1},
                      {"1": True}, {"1": "2"}, {"1": 1.5}, {"2147483648": 1}):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                from_coverlet(HASHES, {"Suite.Pay": report(PATH, lines)})

    def test_passes_observations_to_real_graph_without_inventing_a_call(self):
        files = {PATH: b"class Fee {\n int Get() => 10;\n}",
                 "Tests.cs": b"class Suite { [Fact] void Pay() {} }"}
        old = Graph(build(files))
        files[PATH] = files[PATH].replace(b"10", b"25")
        new = Graph(build(files))
        raw = from_coverlet(old.snap.hashes, {"Suite.Pay": report(PATH, {"2": 1})})
        candidates = {}
        hits, unmatched = import_observations(old, new, impact(old, new), raw, candidates)
        self.assertEqual(unmatched, 0)
        key, = hits
        self.assertEqual(hits[key], {(PATH, 2)})
        self.assertEqual(candidates[key]["chain"], [])
        with self.assertRaisesRegex(ValueError, "基线"):
            import_observations(new, old, impact(new, old), raw, {})


if __name__ == "__main__":
    unittest.main()
