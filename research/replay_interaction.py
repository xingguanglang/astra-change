"""Offline replay of the reviewed cross-file trial, using a trusted current checkout.

Run python -I -S research/replay_interaction.py in a clone containing v0.4.0.
Only read historical blobs by ID. All commits and tests run in disposable directories.
No model calls, client transcripts, network fetches or publication.
"""
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from astra import team
from astra.team_verify import verify


REVISION = "0dc181e13c32e717c8af4d82db0238a259a2f91f"
SESSION = "replay"
FILES = {"codex": "astra/team_cli.py", "claude": "astra/team.py", "antigravity": "astra/team_mcp.py"}
BASE = {
    "astra/__init__.py": "2f05042cc4877d221d7ee40c2b4a66716b4694f9e23046d113f9736861ccd5c9",
    "astra/team.py": "d1a298154d1a9af3e641b42fe838468cb2f3e7fd0423232546ed0a1f35691935",
    "astra/team_cli.py": "8dc63c6ff049f03bf64f5b56cdb812eea1f76aafdf466a35371248675874ec8c",
    "astra/team_mcp.py": "a344a5753242f661f9d1b14816d994c0e74b8d616ed6b25892d572d03f7ef306",
    "astra/team_merge.py": "a3c4c9b2955fcbf3d877c028bb092a6cda85208b2da3a29d4b2e0a888154fb6c",
    "astra/storage.py": "e8eccd238000f05c5ebb4cedcbac2a4cb4a55dccfe68a1043c7bc7f7bd129d23",
}
CHANGED = {
    "codex": "654a6728895f539cda3fd570e39cfce9b5620fc2ef715f37c805a4eb46bda114",
    "claude": "10262382ed700f0bcffb86bb219e895ac9cb2dfe9c84890afa4a17bdf7791d7e",
    "antigravity": "b4be438c4270979731bb295b4dacdd5c005be49168d5ebe2224e23add2511e14",
    "repair": "73de87cdf4a8f95f6ddacdf6222be8ada8eb7101926bad7697936922dd606268",
}
# Intentionally verbatim. Keep this test outside every Git snapshot.
CONTRACT_SHA = "5f8819cef92ddf47d0ab9ecde09b214b76568e608210e5a547fd25fd8750fb35"
CONTRACT = b'''"""Constant external regression contract for the reviewed public sources. Run only in a temporary snapshot."""
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import redirect_stdout
import argparse,io,sys,unittest,json
snapshot=Path.cwd().resolve()
assert not (snapshot/'.git').exists()
sys.path.insert(0,str(snapshot))
from astra import team,team_cli


class NoteContract(unittest.TestCase):
    def test_round_trip(self):
        with TemporaryDirectory(prefix="astra-legacy-contract-") as d:
            root=Path(d).resolve()/"source"
            root.mkdir()
            team.git(root,"init","--quiet","--template=","-b","main")
            team.git(root,"commit","--quiet","--allow-empty","-m","sample")
            st=team.start(root,"compat",agents=["first","second"])
            work=Path(st["workers"]["first"]["path"])
            parser=argparse.ArgumentParser()
            team_cli.configure(parser)
            for text in ("n"*250, ""):
                out=io.StringIO()
                args=parser.parse_args(["note",str(work),"compat",text,"--json"])
                with redirect_stdout(out):
                    self.assertEqual(team_cli.run_team(args),0)
                saved=json.loads(out.getvalue())["note"]
                self.assertTrue(saved.endswith(text) if text else saved=="")
                self.assertEqual(team.status(root,"compat")["workers"]["first"]["note"],saved)
if __name__=="__main__":
    unittest.main(verbosity=1)
'''


class ReplayError(Exception):
    """Only fixed, non-local diagnostic strings are safe to print."""


def require(condition, message):
    if not condition:
        raise ReplayError(message)


def sources():
    try:
        base = {path: team.git(ROOT, "cat-file", "blob", f"{REVISION}:{path}") for path in BASE}
    except ValueError:
        raise ReplayError("Missing local v0.4.0 Git objects or Git unavailable.") from None
    require(all(sha256(raw).hexdigest() == BASE[path] for path, raw in base.items()),
            "Unexpected baseline source.")
    cli = base[FILES["codex"]]
    # The repair restores the original write and moves the prefix to human-readable output.
    status_line = b'            print(f"    {row[\'head\']'
    changes = {
        "codex": cli.replace(
            b"team.note(repo, session, args.message, args.files)",
            b"team.note(repo, session, ('[team] ' + args.message if args.message else ''), args.files)",
        ),
        "claude": (base[FILES["claude"]].replace(b"len(message) > 1000", b"len(message) > 256")
                   .replace(b"1,000 characters", b"256 characters")),
        "antigravity": base[FILES["antigravity"]].replace(b"min(200, budget // 6)", b"min(160, budget // 6)"),
        "repair": cli.replace(
            status_line,
            b'            note = "[team] " + _safe(row["note"]) if row["note"] else ""\n' + status_line,
        ).replace(b"{_safe(row['note'])}", b"{note}"),
    }
    require(all(sha256(raw).hexdigest() == CHANGED[name] for name, raw in changes.items()),
            "Unexpected trial patch.")
    require(sha256(CONTRACT).hexdigest() == CONTRACT_SHA, "Unexpected external test.")
    return base, changes


def commit(repo, name, files):
    for path, raw in files.items():
        (repo / path).write_bytes(raw)
    team.git(repo, "add", "--", *files)
    team.git(repo, "commit", "--quiet", "-m", name)
    for path, raw in files.items():
        require(team.git(repo, "cat-file", "blob", "HEAD:" + path) == raw, "Git altered a source file.")


def evaluate(repo, test, *, repaired):
    refs = team.git(repo, "show-ref")
    agents = sorted(FILES)
    require(not team.status(repo, SESSION)["overlaps"], "Unexpected file overlap.")
    preview = team.sync(repo, SESSION, require_changes=agents)
    require(preview["status"] == "ready", "Could not merge the trial edits.")
    argv = [sys.executable, "-I", "-B", "-S", str(test)]
    result = verify(repo, SESSION, preview["commit"], argv, require_changes=agents, pairs=True)
    require(team.git(repo, "show-ref") == refs, "Verification moved a temporary ref.")

    expected = [("baseline", [], 0)] + [("worker", [agent], 0) for agent in agents]
    expected.append(("candidate", agents, int(not repaired)))
    failed_pair = ["claude", "codex"]
    if not repaired:
        for pair in combinations(agents, 2):
            expected.append(("pair", list(pair), int(list(pair) == failed_pair)))
    checks = [{key: row[key] for key in ("kind", "agents", "exit_code", "outcome")} for row in result["checks"]]
    require([(row["kind"], row["agents"], row["exit_code"]) for row in checks] == expected
            and result["status"] == ("passed" if repaired else "possible_interaction")
            and result["failing_pairs"] == ([] if repaired else [failed_pair])
            and result["pairs"] == ("not_applicable" if repaired else "completed"),
            "Observed outcomes differ from the trial.")
    return dict(status=result["status"], preview=preview["status"], checks=checks, overlaps=[],
                pairs=result["pairs"], failing_pairs=result["failing_pairs"], refs_unchanged=True)


def run():
    base, changes = sources()
    with TemporaryDirectory(prefix="astra-replay-") as folder:
        root = Path(folder).resolve()
        repo, workers, test = root / "repo", root / "workers", root / "contract.py"
        test.write_bytes(CONTRACT)
        (repo / "astra").mkdir(parents=True)
        team.git(repo, "init", "--quiet", "--template=", "-b", "main")
        team.git(repo, "config", "core.autocrlf", "false")
        commit(repo, "baseline", base)
        team.start(repo, SESSION, agents=list(FILES), directory=workers)
        for name, path in FILES.items():
            commit(workers / name, name, {path: changes[name]})
        before = evaluate(repo, test, repaired=False)
        commit(workers / "codex", "repair", {FILES["codex"]: changes["repair"]})
        after = evaluate(repo, test, repaired=True)
        return dict(mode="offline_replay", models_called=False, published=False,
                    source_revision=REVISION, source_files=list(BASE), changed_sha256=CHANGED,
                    contract_sha256=CONTRACT_SHA, evidence="exit_code_only", before=before, after=after)


if __name__ == "__main__":
    try:
        report = run()
    except Exception as exc:
        message = str(exc) if isinstance(exc, ReplayError) else "Local replay could not complete."
        print(json.dumps(dict(mode="offline_replay", error=message)))
        sys.exit(1)
    print(json.dumps(report, indent=2))
