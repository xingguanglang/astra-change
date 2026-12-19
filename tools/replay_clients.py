"""Replay nine recorded file edits in a disposable one-file Git repository.

No model, MCP client, recorded Python code or original checkout is executed.
Historical commit IDs, process timings and client output are not reproduced.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT))

from astra import team
from astra.team_merge import git, integrate


RECORD = ROOT / "docs/live-trial.json"
FIXTURE = ROOT / "docs/fixtures/team_cli_v030.txt"
REVISION = "46b232d8d556dcf870811f5f5b79594234112e77"
BASE_SHA256 = "84ed0475e91899596084276f7c8f2f539b83ea2b7941b97925c3443c0fe4b39d"
CLEAN_SHA256 = "fd82aa96d1bb5873bf417041bf8572ee4b039a04e30156b0fbe7f22795be3272"
FINAL_SHA256 = "f95e2b9ac3d986e83c348def4f41dae5838d661ad98201199adf1a659039e61d"
FILE = "astra/team_cli.py"
SESSION = "replay"
AGENTS = ("codex", "claude", "antigravity")
ROUNDS = ("clean", "clash", "repair")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def patch_file(raw, entry):
    """Accept only the recorded single-hunk format, never pass diff text to a shell."""
    lines = entry["diff"]
    require(isinstance(lines, list) and len(lines) >= 6 and all(
        isinstance(s, str) and "\n" not in s and "\r" not in s for s in lines
    ), "Invalid diff lines")
    require(lines[0] == f"diff --git a/{FILE} b/{FILE}"
            and re.fullmatch(r"index [0-9a-f]{7}\.\.[0-9a-f]{7} 100644", lines[1])
            and lines[2:4] == [f"--- a/{FILE}", f"+++ b/{FILE}"], "Unexpected patch target")
    header = re.fullmatch(r"@@ -(\d+),(\d+) \+(\d+),(\d+) @@.*", lines[4])
    require(header and all(s and s[0] in " +-" for s in lines[5:]), "Invalid hunk")
    start, old_count, new_start, new_count = map(int, header.groups())
    original = raw.decode().splitlines(keepends=True)
    old = [s[1:] + "\n" for s in lines[5:] if s[0] != "+"]
    new = [s[1:] + "\n" for s in lines[5:] if s[0] != "-"]
    # The recorder trimmed up to two blank lines of final context.
    missing = old_count - len(old)
    require(1 <= start == new_start and 0 <= missing <= 2 and new_count - len(new) == missing
            and original[start-1:start-1+old_count] == old + ["\n"] * missing,
            "Old hunk content mismatch")
    original[start-1:start-1+len(old)] = new
    result = "".join(original).encode()
    require(digest(result) == entry["file_sha256"], "Recorded file_sha256 mismatch")
    return result


def read_inputs():
    base = FIXTURE.read_bytes()
    require(digest(base) == BASE_SHA256, "Baseline fixture digest mismatch")
    record = json.loads(RECORD.read_text(encoding="utf-8"))
    require(record["target"] == FILE and record["revision"] == REVISION, "Unexpected trial base")
    rounds = record["rounds"]
    require([r["round"] for r in rounds] == list(ROUNDS), "Unexpected trial sequence")
    for row in rounds:
        require(sorted(a["client"] for a in row["agents"]) == sorted(AGENTS), "Unexpected client set")
    return base, rounds


def head(repo, ref="HEAD"):
    return git(repo, "rev-parse", "--verify", ref).decode().strip()


def replay(root, base, rounds):
    repo = root / "original"
    (repo / "astra").mkdir(parents=True)
    git(repo, "init", "-q", "--template=", "-b", "main")
    git(repo, "config", "core.autocrlf", "false")
    (repo / FILE).write_bytes(base)
    git(repo, "add", "--", FILE)
    git(repo, "commit", "-qm", "Recorded baseline")
    initial = head(repo)
    session = team.start(repo, SESSION, agents=AGENTS, directory=root / "workers")
    workers = {a: root / "workers" / a for a in AGENTS}
    ref = "refs/heads/" + session["integration"]
    last = initial
    evidence = []
    for row in rounds:
        name = row["round"]
        edited = {}
        for entry in row["agents"]:
            agent = entry["client"]
            file = workers[agent] / FILE
            edited[agent] = patch_file(file.read_bytes(), entry)
            file.write_bytes(edited[agent])
        dirty = team.sync(repo, SESSION, publish=True)
        require(dirty["status"] == row["dirty_apply"] == "dirty"
                and dirty["dirty"] == {a: [FILE] for a in AGENTS} and head(repo, ref) == last,
                "Uncommitted edits did not block publication")
        tips = {}
        for agent, path in workers.items():
            git(path, "commit", "-qm", f"{name} {agent}", "--", FILE)
            tips[agent] = head(path)

        # Use the same merge engine as sync, with the three just-committed tips.
        preview = integrate(repo, SESSION, initial, tips)
        require(preview["status"] == row["preview"] and head(repo, ref) == last,
                "Preview mismatch or unexpected ref change")
        if name == "repair":
            stale = integrate(repo, SESSION, initial, tips, publish=True, expect=last)
            require(stale["status"] == "stale" and head(repo, ref) == last, "Stale preview accepted")
        applied = integrate(repo, SESSION, initial, tips, publish=True, expect=preview["commit"])
        require(applied["status"] == row["apply"], "Apply status mismatch")
        item = dict(round=name, dirty_apply="dirty", preview=preview["status"], apply=applied["status"],
                    file_sha256={a: digest(edited[a]) for a in AGENTS})
        if name == "clash":
            require(preview["status"] == applied["status"] == "conflict"
                    and preview["conflicts"] == applied["conflicts"] == row["conflicts"] == [FILE]
                    and head(repo, ref) == last, "Conflict moved integration or changed paths")
            require(all(head(path) == tips[a] and (path / FILE).read_bytes() == edited[a]
                        for a, path in workers.items()), "Conflicting edit lost")
            item.update(integration_unchanged=True, proposals_preserved=True, conflicts=[FILE])
        else:
            last = head(repo, ref)
            require(preview["status"] == "ready" and applied["status"] == "merged"
                    and last == preview["commit"] == applied["commit"], "Unexpected published revision")
            merged = git(repo, "show", f"{ref}:{FILE}")
            require(digest(merged) == (CLEAN_SHA256 if name == "clean" else FINAL_SHA256),
                    "Integrated file digest mismatch")
            for path in workers.values():
                pulled = team.pull(path, SESSION)
                require(pulled["head"] == last and not pulled["behind"]
                        and (path / FILE).read_bytes() == merged, "Fast-forward failed")
            if name == "repair":
                require(set(edited.values()) == {merged} and row["consensus_seconds"] == 3,
                        "Repair did not converge")
                item.update(consensus_seconds=3, stale_preview_rejected=True)
            item.update(integrated_sha256=digest(merged), all_fast_forwarded=True)
        require(head(repo) == initial and (repo / FILE).read_bytes() == base
                and not git(repo, "status", "--porcelain"), "Original checkout changed")
        evidence.append(item)
    return dict(ok=True, mode="offline_diff_replay", model_calls=0, recorded_code_executed=False,
                revision=REVISION, target=FILE, original_untouched=True, rounds=evidence)


def run():
    base, rounds = read_inputs()
    with TemporaryDirectory(prefix="astra-replay-") as tmp:
        root = Path(tmp).resolve()
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_ALLOW_PROTOCOL="", GIT_CONFIG_NOSYSTEM="1",
                   GIT_CONFIG_GLOBAL=os.devnull)
        with patch.dict(os.environ, env, clear=True):
            return replay(root, base, rounds)


if __name__ == "__main__":
    try:
        print(json.dumps(run(), indent=2))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        sys.exit(f"replay_clients: {exc}")
