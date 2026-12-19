"""Materialize a tiny checkout project in a disposable directory.

Run this file with DIRECTORY base, then apply worker scenarios in that directory.
Run python -B -m unittest -v test_checkout from the generated project.
"""
import argparse
from pathlib import Path


BASE = {
    "checkout.py": '''"""All amounts are integer cents. Combined savings may not exceed 250."""
from delivery import delivery_days
from loyalty import member_savings
from voucher import voucher_savings


def quote(subtotal, *, member=False, voucher=False, express=False):
    if subtotal < 0:
        raise ValueError("Negative subtotal")
    credit = member_savings(subtotal) if member else 0
    coupon = voucher_savings(subtotal, credit) if voucher else 0
    return subtotal - credit - coupon, delivery_days(express)
''',
    "loyalty.py": '''def member_savings(subtotal):
    return min(subtotal * 10 // 100, 100)
''',
    "voucher.py": '''def voucher_savings(subtotal, credit):
    return min(100, subtotal - credit)
''',
    "delivery.py": '''def delivery_days(express):
    return 1 if express else 5
''',
    "test_checkout.py": '''import unittest

from checkout import quote


class CheckoutTests(unittest.TestCase):
    def test_regular_price_and_delivery_window(self):
        due, days = quote(1000)
        self.assertEqual(due, 1000)
        self.assertIn(days, range(2, 6))
        self.assertEqual(quote(1000, express=True), (1000, 1))

    def test_each_offer_saves_at_least_one_dollar(self):
        for offer in ("member", "voucher"):
            with self.subTest(offer=offer):
                due, _ = quote(1000, **{offer: True})
                self.assertLessEqual(due, 900)

    def test_small_order_cannot_generate_a_refund(self):
        self.assertEqual(quote(50, member=True, voucher=True)[0], 0)

    def test_combined_savings_cap(self):
        due, _ = quote(1000, member=True, voucher=True)
        self.assertGreaterEqual(due, 750, "Combined savings exceed the 250-cent limit")

    def test_reject_negative_subtotal(self):
        with self.assertRaises(ValueError):
            quote(-1)
''',
}

SCENARIOS = {
    "base": BASE,
    "codex": {"loyalty.py": BASE["loyalty.py"].replace("* 10 // 100, 100", "* 15 // 100, 150")},
    "claude": {"voucher.py": BASE["voucher.py"].replace("min(100,", "min(150,")},
    "antigravity": {"delivery.py": BASE["delivery.py"].replace("else 5", "else 3")},
    "repair": {"voucher.py": '''def voucher_savings(subtotal, credit):
    remaining = max(0, 250 - credit)
    return min(150, subtotal - credit, remaining)
'''},
}


def materialize(root, scenario):
    """Write only the selected scenario's files and return their relative names."""
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario: {scenario}")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    files = SCENARIOS[scenario]
    for name in files:
        path = root / name
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_nlink != 1)):
            raise ValueError(f"Expected an ordinary fixture file: {name}")
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8", newline="\n")
    return list(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("scenario", choices=SCENARIOS)
    options = parser.parse_args()
    materialize(options.directory, options.scenario)
