"""The offline replay works with and without observed fees or compiler findings."""
from base64 import b64encode
from hashlib import sha256
from html import escape
from html.parser import HTMLParser
import json
import unittest

from astra.pair_page import render


def example():
    def view(status):
        return dict(status=status, base="00112233", left="abc", right="def", overlaps=[],
                    findings=dict(base=[], left=[], right=[], combined=[]))

    roslyn = view("interaction")
    roslyn["compiler"] = {"compared_sites": 2}
    roslyn["findings"]["combined"].append(dict(
        rule="astra.binding_shift", path="Checkout.cs", line=10,
        previous={"right": "M:Ledger.Fee(System.Int64)~System.Int64"},
        target="M:Ledger.Fee(System.Int32)~System.Int64",
    ))
    return dict(syntax=view("clean"), roslyn=roslyn,
                fees_in_cents=dict(right=dict(settled=10, preview=10),
                                   combined=dict(settled=10, preview=25)))


class SafeTags(HTMLParser):
    def handle_starttag(self, tag, attrs):
        if tag in {"script", "iframe", "img", "link", "object"}:
            raise AssertionError(tag)
        for key, value in attrs:
            if key in {"src", "href", "style"} or key.startswith("on"):
                raise AssertionError((key, value))


class PairPageTests(unittest.TestCase):
    def test_observations_and_raw_evidence(self):
        data = example()
        page = render(data)
        self.assertEqual(page, render(data))
        self.assertEqual(page.count("10 分"), 3)
        for label in ("两个分支各自通过", "专门构造", "Checkout.cs:10", "Ledger.Fee(long)",
                      "Ledger.Fee(int)", "25 分", "多 15 分", "比对了 2 处调用", "1 项发现"):
            self.assertIn(label, page)
        self.assertIn(escape(json.dumps(data, indent=2, ensure_ascii=False)), page)
        self.assertEqual(page.count('class="badge ok"'), 7)

    def test_fees_are_not_inferred_from_a_shift(self):
        data = example()
        del data["fees_in_cents"]
        page = render(data)
        self.assertIn("未执行", page)
        self.assertIn("Checkout.cs:10", page)
        self.assertNotIn("25 分", page)
        self.assertNotIn("多 15 分", page)

    def test_changed_input_changes_the_result(self):
        data = example()
        data["fees_in_cents"]["combined"].update(settled=22, preview=12)
        data["roslyn"]["findings"]["combined"][0].update(path="New.cs", line=26)
        page = render(data)
        self.assertIn("New.cs:26", page)
        self.assertIn("少 10 分", page)
        self.assertNotIn("25 分", page)
        data["fees_in_cents"]["combined"]["preview"] = 22
        self.assertIn("预览与结算一致", render(data))

    def test_indeterminate_or_preexisting_is_not_a_clean_interaction(self):
        data = example()
        data["roslyn"]["status"] = "indeterminate"
        data["roslyn"]["findings"]["combined"] = []
        page = render(data)
        self.assertIn("无法判定", page)
        self.assertNotIn("两个分支各自通过", page)
        self.assertNotIn("调用目标改变", page)
        data = example()
        data["roslyn"]["status"] = "preexisting"
        data["roslyn"]["findings"]["base"] = [{"rule": "astra.no_rules"}]
        self.assertNotIn("两个分支各自通过", render(data))

    def test_text_only_and_hash_pinned_styles(self):
        payload = '</code><script>danger()</script><img src="remote">&'
        data = example()
        data["roslyn"]["left"] = payload
        data["roslyn"]["findings"]["combined"][0].update(
            path=payload, line=payload, target=payload, previous={payload: payload})
        page = render(data)
        self.assertNotIn(payload, page)
        self.assertIn(escape(payload), page)
        parser = SafeTags()
        parser.feed(page)
        parser.close()
        self.assertIn("default-src 'none'", page)
        style = page.split("<style>")[1].split("</style>")[0]
        digest = b64encode(sha256(style.encode()).digest()).decode("ascii")
        self.assertIn(f"style-src 'sha256-{digest}'", page)
        data["fees_in_cents"]["right"]["preview"] = payload
        with self.assertRaises(ValueError):
            render(data)


if __name__ == "__main__":
    unittest.main()
