"""Offline tests for the bundled C# demo landing page."""
import base64
import hashlib
from html import escape
from html.parser import HTMLParser
import unittest

from astra.demo_page import render


def evidence():
    return {
        "query": "新增一键领取，保留单领逻辑",
        "context": 1062,
        "raw": 1686,
        "unit": "o200k_base",
        "runs": {
            "baseline": {"findings": [], "tests": ["PASS Single", "PASS Login"]},
            "bypass": {"findings": ["login-check", "single-writer"],
                       "tests": ["PASS Single", "FAIL Login"]},
            "duplicate": {"findings": [], "tests": ["FAIL SingleClaimKeepsExistingBehavior"]},
            "integrated": {"findings": [], "tests": ["PASS Single", "PASS Login", "PASS All"]},
        },
    }


class Markup(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.tags = []
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class DemoPageTests(unittest.TestCase):
    def test_replay_uses_each_recorded_result_and_relative_link(self):
        data = evidence()
        page = render(data, "public void Claim() {}")
        self.assertEqual(page, render(data, "public void Claim() {}"))
        targets = {attrs["href"] for tag, attrs in Markup(page).tags
                   if tag == "a" and not attrs["href"].startswith("#")}
        self.assertEqual(targets, {"baseline.html", "bypass.html", "duplicate.html",
                                  "integrated.html", "before.md", "evidence.json"})
        self.assertEqual(page.count('scope="row"'), 4)
        for text in [data["query"], "login-check", "single-writer", "2 条规则", "3 项通过",
                     "1 项通过 · 1 项失败", "首个失败", "旧单领测试却失败了", "固定的单机内存示例"]:
            self.assertIn(text, page)
        for row in data["runs"].values():
            for entry in row["tests"]:
                self.assertIn(escape(entry), page)

    def test_no_execution_is_not_a_success_or_an_observed_failure(self):
        data = evidence()
        for row in data["runs"].values():
            row["tests"] = None
        page = render(data, "")
        self.assertEqual(page.count("未执行"), 4)
        self.assertIn("没有行为测试记录", page)
        self.assertNotIn("失败了", page)
        self.assertNotIn("项通过", page)
        self.assertNotIn("项失败", page)
        data["runs"]["duplicate"]["tests"] = []
        self.assertIn("无测试记录", render(data, ""))

    def test_single_packet_does_not_claim_session_savings(self):
        data = evidence()
        page = render(data, "")
        self.assertIn("1,062 Token", page)
        self.assertIn("1,686 Token", page)
        self.assertIn("63.0%", page)
        self.assertIn("未测量完整会话", page)
        data.update(unit="chars", context=250, raw=200)
        page = render(data, "")
        self.assertIn("250 字符", page)
        self.assertIn("125.0%", page)
        self.assertIn("未测量 Token", page)
        self.assertNotIn("o200k_base", page)
        data["raw"] = 0
        self.assertNotIn("首包长度为基线的", render(data, ""))

    def test_inputs_are_escaped_and_network_resources_are_absent(self):
        data = evidence()
        payload = '</code><img src="bad"><script>text</script>&中文'
        data["query"] = payload
        data["runs"]["bypass"]["findings"].append(payload)
        data["runs"]["baseline"]["tests"] = ["PASS " + payload]
        page = render(data, payload)
        self.assertNotIn(payload, page)
        self.assertEqual(page.count(escape(payload)), 4)
        tags = Markup(page).tags
        self.assertFalse(any(tag in {"script", "img", "iframe", "link"} or "src" in attrs
                             for tag, attrs in tags))
        self.assertIn("default-src 'none'", page)
        style = page.split("<style>", 1)[1].split("</style>", 1)[0]
        sha = base64.b64encode(hashlib.sha256(style.encode()).digest()).decode("ascii")
        self.assertIn(f"style-src 'sha256-{sha}'", page)


if __name__ == "__main__":
    unittest.main()
