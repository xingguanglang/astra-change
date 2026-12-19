"""Synthetic check output only. No repository, schema download, or upload needed."""
from copy import deepcopy
import json
import unittest

from astra.sarif import export


def issue(rule="checkout-only", path="Api/Checkout.cs", line=7, message="未经授权的调用", **extra):
    return dict(rule=rule, path=path, line=line, message=message, **extra)


def review(*issues):
    return dict(base=None, stats={"errors": [], "compiler": None}, rules=1,
                violations=list(issues), impact=None)


class SarifTests(unittest.TestCase):
    def test_clean_review_has_an_empty_run(self):
        output = export(review())
        self.assertEqual(output["version"], "2.1.0")
        self.assertEqual(len(output["runs"]), 1)
        run = output["runs"][0]
        self.assertEqual(run["tool"]["driver"]["name"], "Astra")
        self.assertEqual(run["tool"]["driver"]["rules"], [])
        self.assertEqual(run["results"], [])
        self.assertEqual(run["properties"]["unlocated"], 0)

    def test_stable_rule_indexes_keep_all_findings_and_plain_text(self):
        message = '要求 "guard" {0} <tag>\n第二行'
        data = review(issue("zz", message=message), issue("aa"), issue("zz", line=9))
        saved = deepcopy(data)
        first = json.dumps(export(data), ensure_ascii=False)
        self.assertEqual(first, json.dumps(export(data), ensure_ascii=False))
        self.assertEqual(data, saved)
        run = json.loads(first)["runs"][0]
        rules = run["tool"]["driver"]["rules"]
        self.assertEqual([r["id"] for r in rules], ["aa", "zz"])
        self.assertEqual([r["ruleIndex"] for r in run["results"]], [1, 0, 1])
        self.assertEqual(run["results"][0]["message"], {"text": message})
        for row in run["results"]:
            self.assertEqual(row["ruleId"], rules[row["ruleIndex"]]["id"])
            self.assertEqual(row["level"], "error")

    def test_uri_is_relative_and_escaped_exactly_once(self):
        path = "Src" + chr(92) + "奖 励/#?100%+%20.cs"
        row = export(review(issue(path=path)))["runs"][0]["results"][0]
        loc = row["locations"][0]["physicalLocation"]
        self.assertEqual(loc["artifactLocation"]["uri"],
                         "Src/%E5%A5%96%20%E5%8A%B1/%23%3F100%25%2B%2520.cs")
        self.assertEqual(loc["region"], {"startLine": 7})

    def test_invalid_paths_are_neither_exposed_nor_linked(self):
        slash = chr(92)
        for path in (None, "", ".", "..", "/bad.cs", "../bad.cs", "a/../bad.cs",
                     "a" + slash + ".." + slash + "bad.cs", slash * 2 + "host/share/bad.cs",
                     "X:" + "/bad.cs", "X:bad.cs", "file:" + "///bad.cs", "https://host/bad.cs",
                     "a//bad.cs", "a/./bad.cs", "x\nbad.cs", "x\0bad.cs", "\udc80bad.cs"):
            with self.subTest(path=path):
                run = export(review(issue(path=path)))["runs"][0]
                self.assertEqual(run["properties"]["unlocated"], 1)
                row = run["results"][0]
                self.assertNotIn("locations", row)
                self.assertEqual(row["properties"], {"locationStatus": "invalid_path"})
                self.assertNotIn("bad.cs", json.dumps(run))

    def test_no_fabricated_line_numbers(self):
        for bad in (None, True, 0, -1, 1.0, "10", 2**63):
            with self.subTest(line=bad):
                row = export(review(issue(line=bad)))["runs"][0]["results"][0]
                self.assertNotIn("locations", row)
                self.assertEqual(row["properties"]["locationStatus"], "invalid_line")

    def test_baseline_findings_never_point_to_the_current_checkout(self):
        data = review(issue(from_base=True), issue("astra.public_api"),
                      issue("astra.missing_test"), issue("astra.base_parse_error"))
        data["base"] = "a" * 40
        run = export(data)["runs"][0]
        self.assertEqual(run["properties"]["base"], data["base"])
        self.assertEqual(run["properties"]["unlocated"], 4)
        for row in run["results"]:
            self.assertNotIn("locations", row)
            self.assertTrue(row["properties"]["from_base"])
            self.assertEqual(row["properties"]["path"], "Api/Checkout.cs")
        self.assertEqual(run["results"][0]["properties"]["line"], 7)
        self.assertNotIn("line", run["results"][-1]["properties"])

    def test_missing_policy_and_unparsed_files_stay_blocking(self):
        data = review(issue("astra.no_rules", "astra.toml", 1),
                      issue("astra.parse_error", "Broken.cs", 1))
        data.update(rules=0, stats={"errors": ["Broken.cs"]})
        run = export(data)["runs"][0]
        policy, broken = run["results"]
        self.assertEqual([policy["level"], broken["level"]], ["error", "error"])
        self.assertNotIn("locations", policy)
        self.assertEqual(policy["properties"]["locationStatus"], "policy")
        self.assertEqual(broken["locations"][0]["physicalLocation"],
                         {"artifactLocation": {"uri": "Broken.cs"}})

    def test_roslyn_shift_uses_current_call_and_preserves_target_evidence(self):
        change = issue("astra.binding_shift", previous={"base": "M:Ledger.Fee(System.Int64)"},
                       target="M:Ledger.Fee(System.Int32)", start=88, end=99)
        data = review(change)
        data.update(compared_sites=4, stats={"compiler": {"matched": 4}})
        run = export(data)["runs"][0]
        self.assertTrue(run["properties"]["roslyn"])
        self.assertEqual(run["properties"]["comparedSites"], 4)
        row = run["results"][0]
        self.assertEqual(row["properties"]["target"], change["target"])
        self.assertEqual(row["properties"]["previous"], change["previous"])
        self.assertEqual(row["locations"][0]["physicalLocation"]["region"], {"startLine": 7})


if __name__ == "__main__":
    unittest.main()
