"""Compare syntax and Roslyn on the same two isolated, local Git commits.

Checkout.Preview(1000) returns 10 cents on B and 25 cents after combining
with A. Both calls obey the checkout-only policy. No checkout or merge runs.
"""
import argparse
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astra import pair
from astra.index import git


POLICY = """[[rules]]
id = "checkout-only"
kind = "restrict_call"
type = "Ledger"
method = "Fee"
allow = ["Checkout.cs"]
"""

LEDGER = """public static class Ledger
{
    public static long Fee(long cents)
    {
        return cents / 100;
    }
"""

OVERLOAD = """
    // The new terminal API takes 32-bit amounts and charges at least 25 cents.
    public static long Fee(int cents)
    {
        return cents < 2500 ? 25 : cents / 100;
    }
"""

CHECKOUT = """public static class Checkout
{
    public static long Settle(long cents)
    {
        return Ledger.Fee(cents);
    }
"""

PREVIEW = """
    public static long Preview(int cents)
    {
        return Ledger.Fee(cents);
    }
"""

BASE = {"Ledger.cs": LEDGER + "}\n", "Checkout.cs": CHECKOUT + "}\n", "astra.toml": POLICY}
LEFT = {**BASE, "Ledger.cs": LEDGER + OVERLOAD + "}\n"}
RIGHT = {**BASE, "Checkout.cs": CHECKOUT + PREVIEW + "}\n"}


def _commit(repo, files, message, parent=None):
    entries = []
    for name, source in sorted(files.items()):
        blob = git(repo, "hash-object", "-w", "--stdin", stdin=source.encode()).decode().strip()
        entries.append(f"100644 blob {blob}\t{name}\n")
    tree = git(repo, "mktree", stdin="".join(entries).encode()).decode().strip()
    parents = ["-p", parent] if parent else []
    return git(repo, "commit-tree", tree, *parents, "-m", message).decode().strip()


@contextmanager
def fixture():
    """Yield a disposable repository and two sibling commit IDs for pair.audit."""
    # Isolate even when launched from a Git hook or a machine with a custom template.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    for role in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{role}_NAME"] = "Astra Demo"
        env[f"GIT_{role}_EMAIL"] = "demo@example.invalid"
        env[f"GIT_{role}_DATE"] = "2026-01-01T00:00:00+00:00"
    with tempfile.TemporaryDirectory(prefix="astra-pair-demo-") as tmp, patch.dict(
        os.environ, env, clear=True
    ):
        repo = Path(tmp).resolve()
        git(repo, "init", "-q", "--template=")
        base = _commit(repo, BASE, "Charge one percent through checkout")
        left = _commit(repo, LEFT, "A: add terminal fee overload", base)
        right = _commit(repo, RIGHT, "B: preview the checkout fee", base)
        yield repo, left, right


def measure_fees():
    """Run only the two literal, trusted teaching examples above, never Git data."""
    from astra.compiler import _folder, _run, _trusted
    if os.name != "nt":
        raise ValueError("The fee example requires Windows and .NET Framework.")
    windows = _folder(0x24)
    compiler = _trusted(windows / "Microsoft.NET/Framework64/v4.0.30319/csc.exe")
    driver = """
public class Probe {
    public static void Main() {
        System.Console.WriteLine(Checkout.Settle(1000));
        System.Console.WriteLine(Checkout.Preview(1000));
    }
}
"""
    result = {}
    with tempfile.TemporaryDirectory(prefix="astra-fees-", dir=_trusted(_folder(0x1C))) as work:
        root = Path(work)
        env = dict(SystemRoot=str(windows), WINDIR=str(windows), PATH=str(windows / "System32"),
                   TEMP=work, TMP=work)
        for label, ledger in [("right", RIGHT["Ledger.cs"]), ("combined", LEFT["Ledger.cs"])]:
            code = ledger + RIGHT["Checkout.cs"] + driver
            (root / "Probe.cs").write_text(code, encoding="utf-8")
            exe = root / (label + ".exe")
            _run([str(compiler), "-noconfig", "-nologo", "-target:exe", "-codepage:65001",
                  "-out:" + str(exe), "Probe.cs"], work, env)
            settled, preview = map(int, _run([str(exe)], work, env).splitlines())
            result[label] = dict(settled=settled, preview=preview)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-tests", action="store_true",
                        help="also compile and run the hardcoded payment examples")
    parser.add_argument("--html", type=Path, help="write the standalone comparison report")
    args = parser.parse_args()
    with fixture() as (repo, left, right):
        syntax = pair.audit(repo, left, right)
        roslyn = pair.audit(repo, left, right, use_compiler=True)
    result = {"syntax": syntax, "roslyn": roslyn}
    ok = (
        syntax["status"] == "clean"
        and roslyn["status"] == "interaction"
        and any(row["rule"] == "astra.binding_shift" for row in roslyn["findings"]["combined"])
    )
    if args.run_tests:
        result["fees_in_cents"] = fees = measure_fees()
        ok = ok and fees == {"right": dict(settled=10, preview=10),
                             "combined": dict(settled=10, preview=25)}
    if args.html and ok:
        from astra.cli import write_output
        from astra.pair_page import render
        write_output(args.html, ".html", render(result))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        sys.exit(f"demo_pair: {exc}")
