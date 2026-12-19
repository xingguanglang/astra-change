"""Offline checks for the static review and its untrusted repository content."""
import base64
import hashlib
import re
import unittest
from html import escape
from html.parser import HTMLParser

from astra.report import render


def example():
    return {
        "base": "deadbeef",
        "stats": {"files": 5, "parsed": 1, "cached": 4, "symbols": 34, "edges": 20, "errors": []},
        "rules": 3,
        "violations": [],
        "impact": {
            "files": ["Services/RewardService.cs"],
            "changes": [dict(state="modified", path="Services/RewardService.cs", line=47,
                             name="RewardService.ClaimLocked", signature="ClaimResult ClaimLocked()")],
            "tests": [dict(name="Tests.SingleClaim", path="Tests/Rewards.cs", line=24,
                           chain=["RewardService.ClaimLocked", "RewardService.Claim", "Tests.SingleClaim"])],
            "reasons": ["可能有反射调用，需执行全量验证。"],
            "affected": 4,
        },
    }


class Tags(HTMLParser):
    def __init__(self, document):
        super().__init__()
        self.tags = []
        self.feed(document)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class ReportTests(unittest.TestCase):
    def test_impact_review(self):
        data = example()
        data["violations"] = [dict(path="Api/Controller.cs", line=21, rule="login-check",
                                   message="入口缺少登录校验。")]
        document = render(data)
        self.assertEqual(document, render(data))
        for value in ("deadbeef", "Api/Controller.cs:21", "login-check", "入口缺少登录校验。",
                      "Services/RewardService.cs:47", "ClaimResult ClaimLocked()", "Tests/Rewards.cs:24",
                      "复用缓存 4", "需执行全量验证", "未执行编译或测试", "建议优先执行", 'type="search"'):
            self.assertIn(value, document)
        chain = document.split('<ol class="trace"', 1)[1].split("</ol>", 1)[0]
        self.assertEqual(re.findall(r"<code>(.*?)</code>", chain), data["impact"]["tests"][0]["chain"])
        self.assertNotIn("已通过", document)

    def test_base_locations_and_partial_analysis(self):
        data = example()
        data["impact"]["tests"][0]["from_base"] = True
        data["impact"]["changes"][0]["state"] = "removed"
        data["stats"]["errors"].append("Broken.cs")
        document = render(data)
        for value in ("基线调用路径", "移除 · 基线", "检查不完整", "Broken.cs"):
            self.assertIn(value, document)
        self.assertNotIn("未发现规则问题", document)

    def test_no_baseline_and_no_rules(self):
        document = render(dict(example(), impact=None, base=None, rules=0))
        self.assertIn("未对比基线", document)
        self.assertIn("未配置规则", document)
        self.assertNotIn('id="tests"', document)
        self.assertNotIn("None", document)

    def test_no_tests_is_not_a_pass(self):
        data = example()
        data["impact"].update(files=[], changes=[], tests=[], reasons=[], affected=0)
        document = render(data)
        self.assertIn("未检测到文件变更", document)
        self.assertIn("没有定位到关联测试", document)
        self.assertNotIn('type="search"', document)
        self.assertNotIn("已通过", document)

    def test_repository_strings_cannot_create_markup_or_change_script(self):
        payload = '<script>text</script><img src="bad">&\'中文'
        data = example()
        data["base"] = payload
        data["stats"]["errors"].append(payload)
        data["violations"].append(dict(rule=payload, path=payload, line=1, message=payload))
        impact = data["impact"]
        impact.update(files=[payload], reasons=[payload])
        impact["tests"][0].update(name=payload, path=payload, chain=[payload])
        impact["changes"][0].update(path=payload, name=payload, signature=payload)
        document = render(data)
        self.assertNotIn(payload, document)
        self.assertEqual(document.count(escape(payload)), 13)
        tags = Tags(document).tags
        self.assertFalse(any(tag == "img" or "src" in attrs or
                             ("href" in attrs and not attrs["href"].startswith("#"))
                             for tag, attrs in tags))
        self.assertIn("default-src 'none'", document)
        for tag in ("script", "style"):
            blocks = re.findall(f"<{tag}>(.*?)</{tag}>", document, re.S)
            self.assertEqual(len(blocks), 1)
            digest = base64.b64encode(hashlib.sha256(blocks[0].encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{digest}'", document)


if __name__ == "__main__":
    unittest.main()
