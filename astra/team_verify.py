"""Run an explicit trusted command on independent, immutable Git inputs. No refs are updated."""
from itertools import combinations
from importlib.resources import files as resources
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from typing import NamedTuple

from . import team
from .team_merge import git, integrate, PreviewMoved


def _batches(repo, revision):
    """Only ordinary files. Keep each raw batch bounded rather than reading the whole repository."""
    names = git(repo, "ls-tree", "-r", "-z", "-l", "--full-tree", revision)
    files = []
    total = 0
    for item in names.split(b"\0"):
        if not item:
            continue
        header, _, name = item.partition(b"\t")
        mode, kind, oid, size = header.split()
        if mode not in (b"100644", b"100755") or kind != b"blob":
            raise ValueError("Verification requires regular files. Links and submodules are unsupported.")
        parts = name.decode("utf-8").split("/")
        if any(not p or p in {".", ".."} or p.casefold() == ".git" or "\\" in p or ":" in p
               or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved()
               or any(ord(c) < 32 for c in p) for p in parts):
            raise ValueError("Unsupported path in verification snapshot.")
        length = int(size)
        if not 0 <= length <= 64 * 1024 * 1024:
            raise ValueError("Verification supports blobs of at most 64 MiB.")
        if files and (total + length > 8 * 1024 * 1024 or len(files) >= 1024):
            yield files
            files, total = [], 0
        files.append((parts, mode, oid, length))
        total += length
    if files:
        yield files


def _export(repo, revision, dest):
    # Avoid git archive (export-ignore, export-subst), checkout filters and shared .git metadata.
    for files in _batches(repo, revision):
        data = git(repo, "cat-file", "--batch", stdin=b"".join(oid + b"\n" for _, _, oid, _ in files))
        pos = 0
        for parts, mode, oid, length in files:
            header = oid + b" blob " + str(length).encode() + b"\n"
            end = pos + len(header) + length
            if not data.startswith(header, pos) or data[end:end+1] != b"\n":
                raise ValueError("Incomplete blob in verification snapshot.")
            path = dest.joinpath(*parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(memoryview(data)[pos + len(header):end])
            if mode == b"100755":
                path.chmod(0o755)
            pos = end + 1
        if pos != len(data):
            raise ValueError("Unexpected data in verification snapshot.")


def _command(argv):
    if (not isinstance(argv, (tuple, list)) or not argv or not argv[0]
            or any(not isinstance(x, str) or "\0" in x for x in argv)):
        raise ValueError("Pass an explicit trusted foreground command after --run.")
    name = argv[0]
    # A project wrapper resolved here might silently test the original checkout.
    if os.path.dirname(name) and not os.path.isabs(name):
        raise ValueError("Use a PATH command or absolute interpreter, then a snapshot-relative script.")
    program = shutil.which(name)
    if not program or (os.name == "nt" and Path(program).suffix.lower() in {".cmd", ".bat"}):
        raise ValueError("Use a native executable or an explicit interpreter for --run.")
    # Resolve before entering a snapshot. Preserve the venv interpreter symlink.
    return [os.path.abspath(program), *argv[1:]]


class _Suite(NamedTuple):
    argv: list[str]


def _unittest_command(pattern):
    if (not isinstance(pattern, str) or not pattern or any(c in pattern for c in "/\\\0")
            or len(pattern) > 255):
        raise ValueError("Use a unittest filename pattern, e.g. test_*.py.")
    # Load the controller's runner even when the project under test is itself Astra.
    runner = resources("astra").joinpath("team_unittest.py").read_text(encoding="utf-8")
    runner += "\nimport sys\nsys.path.insert(0, str(Path.cwd()))\nraise SystemExit(run_suite(*sys.argv[1:]))\n"
    return _Suite([sys.executable, "-I", "-B", "-c", runner, pattern])


def _read_evidence(path, row):
    counts = ("tests_run", "skipped", "errors", "failures", "expected_failures", "unexpected_successes")
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            return "missing_report"
        data = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or set(data) != {*counts, "suite_digest"}
                or any(type(data[key]) is not int or data[key] < 0 for key in counts)
                or not isinstance(data["suite_digest"], str)
                or not re.fullmatch("[0-9a-f]{64}", data["suite_digest"])):
            return "invalid_report"
    except (OSError, ValueError, RecursionError):
        return "invalid_report"
    row.update(data)
    if not data["tests_run"]:
        return "no_tests"
    if data["skipped"] or data["expected_failures"] or data["unexpected_successes"]:
        return "incomplete_suite"
    if data["errors"]:
        return "test_error"
    if row["exit_code"] != int(bool(data["failures"])):
        return "invalid_report"
    return "failed" if data["failures"] else "passed"


def _check(repo, revision, kind, agents, command, timeout, show_output):
    row = dict(kind=kind, agents=list(agents), commit=revision, exit_code=None)
    if revision is None:
        return dict(row, outcome="merge_conflict")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    with TemporaryDirectory(prefix="astra-check-") as folder:
        snapshot = Path(folder) / "tree"
        snapshot.mkdir()
        _export(repo, revision, snapshot)
        report = Path(folder) / "suite.json"
        native = isinstance(command, _Suite)
        argv = [*command.argv, str(report)] if native else command
        stream = sys.stderr if show_output else subprocess.DEVNULL
        if show_output:
            print(f"[{kind} {' '.join(agents)} {revision[:12]}]", file=sys.stderr, flush=True)
        start = monotonic()
        try:
            proc = subprocess.run(argv, cwd=snapshot, env=env, stdin=subprocess.DEVNULL,
                                  stdout=stream, stderr=stream, shell=False, timeout=timeout)
            row.update(exit_code=proc.returncode, outcome={0: "passed", 1: "failed"}.get(
                proc.returncode, "command_error"))
            if native:
                row["outcome"] = _read_evidence(report, row)
        except subprocess.TimeoutExpired:
            row.update(outcome="timeout")
        except OSError:
            row.update(outcome="launch_error")
        row["elapsed_ms"] = round((monotonic() - start) * 1000)
    return row


def _classify(checks, changed):
    if len({r["suite_digest"] for r in checks if "suite_digest" in r}) > 1:
        return "suite_changed"
    if any(r["outcome"] not in {"passed", "failed"} for r in checks):
        return "inconclusive"
    if checks[0]["outcome"] == "failed":
        return "baseline_failed"
    if any(r["outcome"] == "failed" for r in checks[1:-1]):
        return "worker_failed"
    if checks[-1]["outcome"] == "passed":
        return "passed"
    return "possible_interaction" if len(changed) >= 2 else "candidate_failed"


def verify(repo, session, expect, argv=None, *, timeout=120, require_changes=(), pairs=False,
           show_output=False, unittest_pattern=None):
    """Compare against the *current integration*, including for workers that are behind it."""
    repo = Path(repo).resolve()
    if not isinstance(expect, str) or not re.fullmatch(r"[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?", expect):
        raise ValueError("--expect requires the full preview commit ID.")
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("Use a per-command timeout of 1–3600 seconds.")
    if unittest_pattern is not None and argv is not None:
        raise ValueError("Select only one test runner.")
    command = _unittest_command(unittest_pattern) if unittest_pattern is not None else _command(argv)
    checks = []
    try:
        return _compare(repo, session, expect, command, timeout, require_changes, pairs, show_output, checks)
    except PreviewMoved:
        return dict(status="stale", expected=expect, commit=None, checks=checks)


def _compare(repo, session, expect, command, timeout, require_changes, pairs, show_output, checks):
    state = team.status(repo, session)
    preview = team._sync_state(repo, state, require_changes=require_changes)
    if preview["status"] != "ready":
        return dict(preview, checks=[])
    if preview["commit"] != expect.lower():
        return dict(status="stale", expected=expect, actual=preview["commit"], commit=None, checks=[])
    basis = state["integration_head"]
    heads = {name: worker["head"] for name, worker in state["workers"].items()}
    agents = sorted(name for name, w in state["workers"].items() if w["ahead"])
    changed = [name for name in agents if state["workers"][name]["changed"]]

    def check(kind, names, revision=None):
        if revision is None:
            subset = {name: heads[name] for name in names}
            part = integrate(repo, session, state["base"], subset, basis=basis)
            revision = part["commit"]
        checks.append(_check(repo, revision, kind, names, command, timeout, show_output))
        if kind == "pair" and checks[-1].get("suite_digest") != checks[0].get("suite_digest"):
            checks[-1]["outcome"] = "suite_changed"

    check("baseline", [], basis)
    for name in agents:
        check("worker", [name])
    check("candidate", agents, preview["commit"])
    result = _classify(checks, changed)
    pair_status = "not_requested" if not pairs else "not_applicable"
    if pairs and result == "possible_interaction" and len(agents) >= 3:
        if len(agents) > 6:
            pair_status = "limit_exceeded"
        else:
            for pair in combinations(agents, 2):
                check("pair", pair)
            pair_status = "completed" if all(
                c["outcome"] in {"passed", "failed"} for c in checks if c["kind"] == "pair"
            ) else "inconclusive"

    # A stable candidate alone cannot identify all refs, e.g. an already merged tip.
    after = team.status(repo, session)
    now = {name: w["head"] for name, w in after["workers"].items()}
    if (now != heads or after["integration_head"] != basis
            or any(w["dirty"] for w in after["workers"].values())
            or team._sync_state(repo, after, require_changes=require_changes) != preview):
        return dict(status="stale", expected=expect, commit=None, checks=checks)
    return dict(status=result, commit=preview["commit"], previous=basis, checks=checks,
                evidence="unittest_ids" if isinstance(command, _Suite) else "exit_code_only",
                pairs=pair_status, failing_pairs=[c["agents"] for c in checks
                                                 if c["kind"] == "pair" and c["outcome"] == "failed"])
