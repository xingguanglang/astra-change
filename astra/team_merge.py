"""Local integration of committed worker tips without checking out an integration tree."""
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory


class PreviewMoved(ValueError):
    """At least one source ref no longer identifies the inspected candidate."""


def _checkout_options(repo, env):
    """Honor Git's line-ending policy without enabling global hooks, filters or drivers."""
    query = subprocess.run(
        ["git", "-C", str(repo), "--no-pager", "config", "--null", "--get-regexp",
         r"^core\.(autocrlf|eol)$"],
        input=b"", stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=15,
    )
    if query.returncode not in (0, 1):
        raise ValueError("Unable to determine Git line-ending settings.")
    allowed = {
        b"core.autocrlf": {b"true", b"false", b"input", b"yes", b"no", b"on", b"off", b"1", b"0", b""},
        b"core.eol": {b"native", b"crlf", b"lf"},
    }
    effective = {}
    for row in query.stdout.split(b"\0"):
        if row:
            key, sep, value = row.partition(b"\n")
            effective[key] = value.lower() if sep else b"true"
    options = []
    for key, value in effective.items():
        if value not in allowed.get(key, ()):
            raise ValueError("Invalid Git line-ending setting.")
        options.extend(["-c", (key + b"=" + value).decode("ascii")])
    return options


def run_git(repo: Path, *args: str, stdin: bytes | None = None, ok=(0,),
            _objects=None, _timestamp=None) -> subprocess.CompletedProcess[bytes]:
    """Run local Git with explicit identity and no inherited Git overrides."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    options = []
    if args[:2] == ("worktree", "add") or args[0] in {"status", "merge", "add", "commit"}:
        try:
            options = _checkout_options(repo, env)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ValueError("Unable to check Git line-ending settings.") from exc
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1",
               GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0",
               GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
    for role in ("AUTHOR", "COMMITTER"):
        env[f"GIT_{role}_NAME"] = "Astra Local"
        env[f"GIT_{role}_EMAIL"] = "noreply@astra.invalid"
        if _timestamp is not None:
            env[f"GIT_{role}_DATE"] = f"@{_timestamp} +0000"
    if _objects is not None:
        env["GIT_OBJECT_DIRECTORY"] = _objects
    # The Python executable is a regular file and cannot contain hook scripts.
    cmd = ["git", "-C", str(repo), "-c", f"core.hooksPath={sys.executable}",
           "-c", f"core.attributesFile={os.devnull}",
           "-c", "core.fsmonitor=false", "-c", "commit.gpgSign=false",
           "-c", "gc.auto=0", "-c", "maintenance.auto=false", *options, *args]
    try:
        # An MCP server owns stdin. Do not give Git its client's protocol stream.
        result = subprocess.run(cmd, input=stdin if stdin is not None else b"", stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"无法运行本地 Git。{exc}") from exc
    if result.returncode not in ok:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise ValueError(detail or f"Git 退出码 {result.returncode}")
    return result


def git(repo: Path, *args: str, stdin: bytes | None = None, ok=(0,)) -> bytes:
    return run_git(repo, *args, stdin=stdin, ok=ok).stdout


def _previous(repo, branch, workers):
    # Reject symbolic refs even if their targets happen to have the expected IDs.
    rows = git(repo, "for-each-ref", "--format=%(refname) %(objectname) %(objecttype) %(symref)",
               branch, *workers)
    current = {}
    for line in rows.decode().splitlines():
        fields = line.split()
        if len(fields) != 3 or fields[2] != "commit":
            raise ValueError("协作分支必须直接指向提交。")
        current[fields[0]] = fields[1]
    if branch not in current or any(current.get(ref) != sha for ref, sha in workers.items()):
        raise PreviewMoved("协作分支不存在或已移动，请刷新后重试。")
    return current[branch]


def _publish(repo, branch, previous, commit, workers):
    worktrees = git(repo, "worktree", "list", "--porcelain", "-z").split(b"\0")
    if f"branch {branch}".encode() in worktrees:
        raise ValueError("集成分支已在工作树中检出，不能更新。")
    commands = ["start", *(f"verify {ref} {sha}" for ref, sha in workers.items()),
                f"update {branch} {commit} {previous}", "prepare", "commit"]
    git(repo, "update-ref", "--no-deref", "--stdin", stdin=("\n".join(commands) + "\n").encode())


def _markers(local, tree, paths, left, right):
    """Optional line hints in the hypothetical merge, never worker line numbers."""
    hints, remaining = [], 1024 * 1024
    labels = ("<<<<<<< " + left, "=======", ">>>>>>> " + right)
    for raw in sorted(set(filter(None, paths)))[:8]:
        if len(raw) > 4096:
            continue
        try:
            path = raw.decode("utf-8")
            row = local("--literal-pathspecs", "ls-tree", "-zl", tree, "--", path).stdout
            header, _, filename = row.partition(b"\t")
            if filename != raw + b"\0":
                continue
            mode, kind, oid, size = header.split()
            size = int(size)
            if (mode not in (b"100644", b"100755") or kind != b"blob"
                    or not 0 < size <= min(remaining, 256 * 1024)):
                continue
            remaining -= size
            data = local("cat-file", "blob", oid.decode("ascii")).stdout
            if b"\0" in data or len(data) != size:
                continue
            lines = []
            for number, line in enumerate(data.decode("utf-8").split("\n"), 1):
                if line.rstrip("\r") == labels[len(lines) % 3]:
                    lines.append(number)
            if lines and len(lines) % 3 == 0:
                hints.append(dict(path=path, lines=lines))
        except ValueError:
            # A non-UTF8 path, unavailable blob, or unusual tree cannot suppress a conflict.
            continue
    return hints


def integrate(repo: Path, session: str, base: str, tips: dict[str, str], *,
              publish: bool = False, expect: str | None = None, basis: str | None = None) -> dict:
    """Build an ordered chain of two-parent commits. Only publication changes refs."""
    if (not isinstance(tips, dict) or not tips or "integration" in tips
            or any(not isinstance(n, str) or not re.fullmatch("[a-z][a-z0-9-]{0,30}", n)
                   for n in (session, *tips)) or type(publish) is not bool):
        raise ValueError("协作会话、成员名称或发布参数无效。")
    tips = dict(sorted(tips.items()))
    fmt = git(repo, "rev-parse", "--show-object-format").decode().strip()
    width = {"sha1": 40, "sha256": 64}.get(fmt)
    if not width or any(not isinstance(sha, str) or not re.fullmatch(f"[0-9a-f]{{{width}}}", sha)
                        for sha in (base, *tips.values())):
        raise ValueError("需要完整的 Git 提交编号。")
    if expect is not None:
        if not publish:
            raise ValueError("--expect requires --apply.")
        if not isinstance(expect, str) or not re.fullmatch(f"[0-9a-fA-F]{{{width}}}", expect):
            raise ValueError("--expect requires the full preview commit ID.")
        expect = expect.lower()
    prefix = f"refs/heads/astra/{session}/"
    branch = prefix + "integration"
    workers = {prefix + agent: sha for agent, sha in tips.items()}
    previous = _previous(repo, branch, workers)
    if basis is not None and basis != previous:
        raise PreviewMoved("Integration moved during the status check. Refresh and preview again.")
    result = dict(status="unchanged", previous=previous, commit=previous,
                  conflicts=[], conflict_markers=[], agent=None)

    # A private bare Git directory isolates the merge from all worktrees,
    # indexes, attributes in the checkout, and repository-local merge drivers.
    # Only the object database is shared. Preview objects are unreferenced.
    objects = git(repo, "rev-parse", "--path-format=absolute", "--git-path", "objects").decode().rstrip("\n")
    current = previous
    with TemporaryDirectory(prefix="astra-integrate-") as folder:
        scratch = Path(folder)
        git(scratch, "init", "--bare", "--template=", f"--object-format={fmt}", "--quiet")

        def local(*args, **kwargs):
            return run_git(scratch, *args, _objects=objects, **kwargs)

        def ancestor(a, b):
            return local("merge-base", "--is-ancestor", a, b, ok=(0, 1)).returncode == 0

        if not all(ancestor(base, sha) for sha in {previous, *tips.values()}):
            raise ValueError("集成分支和所有协作分支都必须从会话基线派生。")
        for agent, tip in tips.items():
            if ancestor(tip, current):
                continue
            merged = local("merge-tree", "--write-tree", "--name-only", "--no-messages",
                           "-z", current, tip, ok=(0, 1))
            tree, *paths = merged.stdout.split(b"\0")
            if not re.fullmatch(rb"[0-9a-f]+", tree) or len(tree) != width:
                raise ValueError("无法识别 Git 合并结果。请检查 Git 版本和仓库完整性。")
            if merged.returncode:
                conflicts = sorted({p.decode("utf-8", "replace") for p in paths if p})
                markers = _markers(local, tree.decode(), paths, current, tip)
                return dict(result, status="conflict", commit=None, conflicts=conflicts,
                            conflict_markers=markers, agent=agent)
            # Stable parent-derived dates make identical previews reproducible.
            times = local("log", "--no-walk", "--format=%ct", current, tip).stdout.split()
            current = local("commit-tree", tree.decode(), "-p", current, "-p", tip,
                            "-m", f"Astra {session}: integrate {agent}",
                            _timestamp=max(map(int, times)) + 1).stdout.decode().strip()
    # Pin the result across two CLI invocations. _publish separately guards
    # changes to any ref between this computation and the Git transaction.
    if expect is not None and current != expect:
        return dict(result, status="stale", commit=None, expected=expect, actual=current)
    if current == previous:
        return result
    if publish:
        _publish(repo, branch, previous, current, workers)
    return dict(result, status="merged" if publish else "ready", commit=current)
