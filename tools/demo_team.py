"""Three scripted clients, real Git worktrees and two concurrent rounds of C# edits.

No models are called and no C# code is executed. All repositories are disposable.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astra.index import git
from astra.team import note, pull, start, status, sync


SESSION = "shipping"
FILE = "DeliveryFees.cs"
AGENTS = ("codex", "claude", "antigravity")
BASE = {"Standard": 100, "Express": 250, "Pickup": 0}
SEPARATE = {"codex": ("Standard", 120), "claude": ("Express", 300), "antigravity": ("Pickup", 25)}
COMPETING = {"codex": ("Standard", 130), "claude": ("Standard", 140), "antigravity": ("Standard", 150)}


def source(fees):
    methods = [
        f"    public static int {name}()\n    {{\n        return {cents};\n    }}"
        for name, cents in fees.items()
    ]
    return ("public static class DeliveryFees\n{\n" + "\n\n".join(methods) + "\n}\n").encode()


class DemoFailure(AssertionError):
    """A fixed, path-free diagnostic safe to include in the JSON output."""


def verify(condition, message):
    # Keep validation active when invoked with python -O.
    if not condition:
        raise DemoFailure(message)


def head(repo, ref="HEAD"):
    return git(repo, "rev-parse", "--verify", ref).decode().strip()


def commit(repo, label):
    git(repo, "add", "--", FILE)
    git(repo, "commit", "--no-verify", "--quiet", "-m", label)
    return head(repo)


@contextmanager
def fixture():
    """Use a fresh repo, no Git templates, no global config, no network transports."""
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="")
    for role in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{role}_NAME"] = "Astra Demo"
        env[f"GIT_{role}_EMAIL"] = "demo@example.invalid"
        env[f"GIT_{role}_DATE"] = "2026-01-01T00:00:00+00:00"
    with TemporaryDirectory(prefix="astra-team-demo-") as tmp, patch.dict(os.environ, env, clear=True):
        root = Path(tmp).resolve()
        repo = root / "main"
        repo.mkdir()
        git(repo, "init", "--quiet", "--template=", "--initial-branch=main")
        git(repo, "config", "core.autocrlf", "false")
        (repo / FILE).write_bytes(source(BASE))
        initial = commit(repo, "Base shipping fees")
        yield repo, root / "workers", initial


def concurrent_edits(workers, expected, edits):
    # All participants read the same starting version before any writes. No
    # participant commits until all three have written and recorded their notes.
    barrier = Barrier(len(AGENTS), timeout=30)

    def edit(agent):
        path = workers[agent]
        method, cents = edits[agent]
        try:
            verify((path / FILE).read_bytes() == source(expected), "Different starting text")
            barrier.wait()
            (path / FILE).write_bytes(source({**expected, method: cents}))
            note(path, SESSION, f"Set {method} to {cents} cents", [FILE])
            barrier.wait()
            return commit(path, f"{agent} edits {method}")
        except Exception:
            barrier.abort()
            raise

    with ThreadPoolExecutor(max_workers=len(AGENTS)) as pool:
        pending = {agent: pool.submit(edit, agent) for agent in AGENTS}
        revisions = {agent: future.result() for agent, future in pending.items()}
    verify(len(set(revisions.values())) == len(AGENTS), "Expected three independent commits")
    return revisions


def overlap(repo):
    entries = status(repo, SESSION)["overlaps"]
    verify(len(entries) == 1 and entries[0]["path"] == FILE
           and set(entries[0]["agents"]) == set(AGENTS), "Missing three-way path overlap")
    return {"path": FILE, "agents": list(AGENTS)}


def run():
    """Return only fixture metadata and verified observations, never local paths."""
    with fixture() as (repo, directory, original):
        team = start(repo, SESSION, agents=AGENTS, directory=directory)
        workers = {a: Path(team["workers"][a]["path"]) for a in AGENTS}
        ref = "refs/heads/" + team["integration"]
        verify(len(set(workers.values())) == 3
               and all(p.resolve().parent == directory.resolve() for p in workers.values()),
               "Worktrees not isolated")
        verify(head(repo, ref) == original, "Integration did not start at the base")

        first = concurrent_edits(workers, BASE, SEPARATE)
        same_file = overlap(repo)
        preview = sync(repo, SESSION, publish=False)
        verify(preview["status"] == "ready" and head(repo, ref) == original, "Preview advanced a ref")
        published = sync(repo, SESSION, publish=True)
        merged = head(repo, ref)
        expected = dict(SEPARATE.values())
        verify(published["status"] == "merged" and published["commit"] == merged
               and merged != original, "Combined commit was not published")
        verify(git(repo, "show", f"{ref}:{FILE}") == source(expected), "A fee edit was lost")
        for agent, path in workers.items():
            git(repo, "merge-base", "--is-ancestor", first[agent], merged)
            pull(path, SESSION)
            verify(head(path) == merged and (path / FILE).read_bytes() == source(expected),
                   "Worker did not fast-forward to the merged version")

        second = concurrent_edits(workers, expected, COMPETING)
        same_line = overlap(repo)
        blocked = sync(repo, SESSION, publish=True)
        verify(blocked["status"] == "conflict" and FILE in blocked["conflicts"], "Conflict missed")
        verify(head(repo, ref) == merged, "Conflict moved the integration branch")
        for agent, path in workers.items():
            verify(head(path) == second[agent] and not git(path, "status", "--porcelain"),
                   "A conflicting proposal was lost or changed")
        verify(head(repo) == original and git(repo, "symbolic-ref", "HEAD").strip() == b"refs/heads/main"
               and (repo / FILE).read_bytes() == source(BASE) and not git(repo, "status", "--porcelain"),
               "Original checkout or HEAD changed")

        return {
            "ok": True,
            "mode": "scripted_git_worktrees",
            "model_calls": 0,
            "csharp_executed": False,
            "workers": list(AGENTS),
            "different_methods": {
                "overlap": same_file, "edits": {a: method for a, (method, _) in SEPARATE.items()},
                "preview": preview["status"], "preview_ref_unchanged": True,
                "status": published["status"], "integrated_cents": expected,
                "fast_forwarded": list(AGENTS),
            },
            "same_line": {
                "overlap": same_line, "method": "Standard",
                "proposed_cents": {a: cents for a, (_, cents) in COMPETING.items()},
                "status": blocked["status"], "conflicts": [FILE],
                "integration_ref_unchanged": True, "worker_commits_preserved": True,
            },
            "main": {"head_unchanged": True, "worktree_unchanged": True},
        }


if __name__ == "__main__":
    try:
        print(json.dumps(run(), indent=2))
    except Exception as exc:
        # Git errors can contain private absolute paths. Only expose our own checks.
        detail = str(exc) if isinstance(exc, DemoFailure) else type(exc).__name__
        print(json.dumps({"ok": False, "error": detail}))
        sys.exit(1)
