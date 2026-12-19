"""Replay fixed C# commit pairs with and without Roslyn. No network or project build."""
import argparse
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "results" / "binding_replay.json"
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))

from astra import pair
from astra.index import git
from tools import demo_pair as demo


PURE = """[[rules]]
id = "no-console"
kind = "forbid_type"
scope = "**"
type = "Console"
"""


@dataclass(frozen=True)
class Case:
    name: str
    base: dict
    a: dict  # Only added or replaced files
    b: dict
    compared: int
    syntax: str = "clean"
    roslyn: str = "clean"
    # Expected call spelling, declaring symbol on B, declaring symbol on A+B.
    shift: tuple[str, str, str] | None = None
    errors: dict[str, str] = field(default_factory=dict)  # snapshot -> diagnostic
    policy: str | None = None
    overlap: str | None = None


def cases():
    terminal = {"Ledger.cs": demo.LEFT["Ledger.cs"]}
    preview = {"Checkout.cs": demo.RIGHT["Checkout.cs"]}
    yield Case("overload", demo.BASE, terminal, preview, 2, roslyn="interaction",
               shift=("Ledger.Fee(cents)", "M:Ledger.Fee(System.Int64)~System.Int64",
                      "M:Ledger.Fee(System.Int32)~System.Int64"))

    yield Case("extension", {
        "Coupon.cs": "public class Coupon {}",
        "Legacy.cs": "static class Legacy { public static int Apply(this Coupon c) => 5; }",
    }, {"Coupon.cs": "public class Coupon { public int Apply() => 12; }"},
        {"Cart.cs": "class Cart { int Saving(Coupon c) => /* 折扣🪙 */ c.Apply(); }"},
        1, roslyn="interaction",
        shift=("c.Apply()", "M:Legacy.Apply(Coupon)~System.Int32", "M:Coupon.Apply~System.Int32"))

    parcel = "public class Parcel { public long Grams; public Parcel(long g) { Grams = g; }"
    yield Case("constructor", {"Parcel.cs": parcel + " }"},
               {"Parcel.cs": parcel + " public Parcel(int kg) { Grams = kg * 1000L; } }"},
               {"Order.cs": "class Order { Parcel Pack(int n) => new Parcel(n); }"},
               1, roslyn="interaction",
               shift=("new Parcel(n)", "M:Parcel.#ctor(System.Int64)", "M:Parcel.#ctor(System.Int32)"))

    tag = "public static class Tag { public static int Read(string s) => 1;"
    yield Case("ambiguous_null", {"Tag.cs": tag + " }"},
               {"Tag.cs": tag + " public static int Read(byte[] b) => 2; }"},
               {"Import.cs": "class Import { int Empty() => Tag.Read(null); }"},
               0, roslyn="interaction", errors={"combined": "CS0121"})

    # Both branches carry the identical caller. A already binds it to Fee(int).
    yield Case("one_side_only", demo.RIGHT, terminal,
               {"Receipt.cs": "class Receipt { public int Id { get; set; } }"}, 2)
    # Move Fee(long) to a new offset. Both overloads exist in the base already.
    reordered = demo.LEDGER.replace("    public static long Fee", demo.OVERLOAD + "    public static long Fee")
    yield Case("reordered", demo.LEFT, {"Ledger.cs": reordered + "}\n"}, preview, 2)

    yield Case("overlap", demo.BASE, terminal,
               {"Ledger.cs": demo.LEDGER.replace("/ 100", "/ 200") + "}\n"},
               0, "indeterminate", "indeterminate", overlap="Ledger.cs")
    yield Case("broken_side", demo.BASE,
               {"Ledger.cs": demo.LEDGER.replace("cents / 100", "missing") + "}\n"},
               preview, 0, roslyn="indeterminate", errors={"left": "CS0103", "combined": "CS0103"})

    # A restricts an existing entry point. B introduces an independently legal caller.
    yield Case("policy", {**demo.BASE, "astra.toml": PURE},
               {"astra.toml": PURE + demo.POLICY},
               {"Ad.cs": "class Ad { long Cost(long cents) => Ledger.Fee(cents); }"},
               2, "interaction", "interaction", policy="checkout-only")

    # Contract counterexample. A changes units, B assumes the old unit. Same method ID.
    yield Case("units_blind_spot",
               {"Clock.cs": "public static class Clock { public static int Timeout() => 30; }"},
               {"Clock.cs": "public static class Clock { public static int Timeout() => 30000; }"},
               {"Retry.cs": "class Retry { int TimeoutMs() => Clock.Timeout() * 1000; }"}, 1)


@contextmanager
def history(case):
    """Create only loose objects. No refs, worktree checkouts, hooks or user identity."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    for role in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{role}_NAME"] = "Astra Replay"
        env[f"GIT_{role}_EMAIL"] = "replay@example.invalid"
        env[f"GIT_{role}_DATE"] = "2026-01-01T00:00:00+00:00"
    with tempfile.TemporaryDirectory(prefix="astra-replay-") as tmp, patch.dict(
        os.environ, env, clear=True
    ):
        repo = Path(tmp).resolve()
        git(repo, "init", "-q", "--template=")
        files = {"astra.toml": PURE} | case.base
        base = demo._commit(repo, files, case.name)
        left = demo._commit(repo, files | case.a, "A", base)
        right = demo._commit(repo, files | case.b, "B", base)
        yield repo, base, left, right


def check(case, syntax, roslyn):
    """Check evidence as well as labels, including controls with comparable call sites."""
    problems = []
    overlaps = [case.overlap] if case.overlap else []
    for mode, output in (("syntax", syntax), ("roslyn", roslyn)):
        if output["status"] != getattr(case, mode) or output["overlaps"] != overlaps:
            problems.append(f"{mode}: status or overlaps")
        expected = []
        if case.policy:
            expected.append(("combined", case.policy))
        if mode == "roslyn":
            if case.shift:
                expected.append(("combined", "astra.binding_shift"))
            expected.extend((side, "astra.compiler_error") for side in case.errors)
        actual = [(side, f["rule"]) for side, rows in output["findings"].items() for f in rows]
        if sorted(actual) != sorted(expected):
            problems.append(f"{mode}: findings")

    compiler = roslyn["compiler"]
    views = ["base", "left", "right"] + ([] if overlaps else ["combined"])
    errors = {v: int(v in case.errors) for v in views}
    if {v: info["errors"] for v, info in compiler["views"].items()} != errors:
        problems.append("compiler errors by snapshot")
    if compiler["compared_sites"] != case.compared:
        problems.append("comparable calls")
    for view, code in case.errors.items():
        if not any(code in f["message"] for f in roslyn["findings"][view]):
            problems.append(f"missing {code}")
    if case.shift:
        call, old, new = case.shift
        for f in roslyn["findings"]["combined"]:
            if f["rule"] != "astra.binding_shift":
                continue
            raw = case.b.get(f["path"], "").encode()
            if (f["previous"] != {"right": old} or f["target"] != new
                    or raw[f["start"]:f["end"]] != call.encode()
                    or raw[:f["start"]].count(b"\n") + 1 != f["line"]):
                problems.append("shift identity or source span")
    return problems


def replay(case):
    with history(case) as (repo, base, left, right):
        syntax = pair.audit(repo, left, right)
        roslyn = pair.audit(repo, left, right, use_compiler=True)
    for report in (syntax, roslyn):
        if (report["base"], report["left"], report["right"]) != (base, left, right):
            raise ValueError("Unexpected commit IDs")
    problems = check(case, syntax, roslyn)
    expected = dict(syntax=case.syntax, roslyn=case.roslyn, compared_sites=case.compared,
                    shift=case.shift, errors=case.errors, policy=case.policy, overlap=case.overlap)
    return dict(case=case.name, expected=expected, syntax=syntax, roslyn=roslyn, problems=problems)


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    rows = []
    for case in cases():
        row = replay(case)
        rows.append(row)
        status = f"{row['syntax']['status']} -> {row['roslyn']['status']}"
        print(f"{case.name:<18} {status:<34} {', '.join(row['problems']) or 'OK'}", flush=True)
    passed = sum(not row["problems"] for row in rows)
    result = dict(dataset="synthetic-csharp-pairs-v1", total=len(rows),
                  matched_expectations=passed, cases=rows)
    OUTPUT.parent.mkdir(exist_ok=True)
    if (OUTPUT.parent.is_symlink() or OUTPUT.parent.is_junction() or OUTPUT.is_symlink()
            or (OUTPUT.exists() and OUTPUT.stat().st_nlink != 1)):
        raise ValueError("Refusing a linked output path")
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{passed}/{len(rows)} matched expectations. See results/binding_replay.json")
    return int(passed != len(rows))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        sys.exit(f"binding_replay: {exc}")
