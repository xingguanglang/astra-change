"""Isolate concurrent writers in Git worktrees. Shared notes stay inside the common Git dir."""
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path, PureWindowsPath
import re
import unicodedata

from .team_merge import git, integrate

AGENTS = ("codex", "claude", "antigravity")
_ID = re.compile(r"[a-z][a-z0-9-]{0,30}")


def _id(name):
    if (not isinstance(name, str) or not _ID.fullmatch(name)
            or re.fullmatch(r"con|prn|aux|nul|com[1-9]|lpt[1-9]", name)):
        raise ValueError("Use 1–31 lowercase letters, digits and hyphens, starting with a letter.")
    return name


def _value(repo, *args):
    return git(repo, *args).decode("utf-8").rstrip("\r\n")


def _workspace(repo, *, expected_branch=None):
    repo = Path(repo).resolve(strict=True)
    extra = ("--symbolic-full-name", "HEAD") if expected_branch else ()
    raw = git(repo, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir", *extra)
    # Git prints one unescaped value per line. Reject ambiguous paths rather
    # than splitting a newline in a directory name into a different field.
    rows = raw.decode().removesuffix("\n").split("\n")
    if len(rows) != (3 if extra else 2) or b"\r" in raw:
        raise ValueError("Unexpected Git workspace identity.")
    root, common = map(Path, rows[:2])
    if not root.is_absolute() or not common.is_absolute() or (extra and rows[2] != expected_branch):
        raise ValueError("Invalid Git workspace or worker branch.")
    return root.resolve(strict=True), common.resolve(strict=True)


def _folder(common, name):
    folder = common / "astra-sessions" / _id(name)
    if any(p.is_symlink() or p.is_junction() for p in (folder, folder.parent)):
        raise ValueError("Refusing a linked session directory.")
    return folder


def _read(path):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 1_000_000:
        raise ValueError(f"Missing or invalid session record {path.name}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid session record")
    return data


def _save(path, data):
    from .storage import write_output
    write_output(path, ".json", json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _branch(name, agent):
    return f"astra/{_id(name)}/{_id(agent)}"


def _dirty(root):
    raw = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    return sorted(p[3:].decode("utf-8") for p in raw.split(b"\0") if p)


def _registered(root):
    records = git(root, "worktree", "list", "--porcelain", "-z").split(b"\0\0")
    result = {}
    for record in records:
        rows = dict(line.split(b" ", 1) for line in record.split(b"\0") if b" " in line)
        if b"branch" in rows and b"worktree" in rows:
            result[rows[b"branch"].decode()] = Path(rows[b"worktree"].decode()).resolve()
    return result


def start(repo: Path, session: str, *, agents=AGENTS, base="HEAD", directory=None):
    """Create sibling worktrees from the same committed base. Never copy dirty files."""
    root, common = _workspace(repo)
    folder = _folder(common, session)
    agents = tuple(_id(n) for n in agents)
    if len(set(agents)) != len(agents) or not 2 <= len(agents) <= 10 or "integration" in agents:
        raise ValueError("Choose 2–10 unique agents. The name integration is reserved.")
    if folder.exists():
        raise ValueError("Session already exists. Inspect it with team status.")
    branch = _branch(session, "integration")
    sha = _value(root, "rev-parse", "--verify", "--end-of-options", base + "^{commit}")
    if _value(root, "for-each-ref", "--format=%(refname)", f"refs/heads/astra/{session}"):
        raise ValueError("Existing session branches would collide. Choose another name.")
    path = (Path(directory) if directory is not None else
            root.parent / (root.name + "-astra") / session).resolve()
    if (path.is_relative_to(common) or path.is_relative_to(root)
            or any(path.is_relative_to(p) for p in _registered(root).values())):
        raise ValueError("Create worker directories outside the repository and its Git directory.")
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise ValueError("The worktree parent must be empty or absent.")
    # A unique directory reservation prevents concurrent starts with the same name.
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    path.mkdir(parents=True, exist_ok=True)
    state = dict(session=session, base=sha, integration=branch, workers={})
    try:
        git(root, "update-ref", "refs/heads/" + branch, sha, "0" * len(sha))
        for agent in agents:
            work = path / agent
            worker = _branch(session, agent)
            git(root, "worktree", "add", "--quiet", "--no-track", "-b", worker, str(work), sha)
            state["workers"][agent] = dict(path=str(work), branch=worker)
        _save(folder / "session.json", state)
    except (ValueError, OSError) as exc:
        # A writer may already have opened a new worktree. Never remove it automatically.
        raise ValueError(f"Setup incomplete for {session}. Check git worktree list and {folder}. {exc}") from exc
    return dict(state, original_dirty=bool(_dirty(root)))


def _load(repo, session):
    root, common = _workspace(repo)
    folder = _folder(common, session)
    state = _read(folder / "session.json")
    workers = state.get("workers")
    if (state.get("session") != session or state.get("integration") != _branch(session, "integration")
            or not isinstance(workers, dict) or not 2 <= len(workers) <= 10
            or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", str(state.get("base")))):
        raise ValueError("Invalid session metadata.")
    registered = _registered(root)
    for agent, row in workers.items():
        branch = _branch(session, agent)
        if (agent == "integration" or not isinstance(row, dict) or row.get("branch") != branch
                or not isinstance(row.get("path"), str)):
            raise ValueError("Invalid worker metadata.")
        path = Path(row["path"])
        if (not path.is_absolute() or not path.is_dir() or path.is_symlink() or path.is_junction()
                or registered.get("refs/heads/" + branch) != path
                or _workspace(path, expected_branch="refs/heads/" + branch) != (path, common)):
            raise ValueError(f"{agent} is missing or on a different branch. Check git worktree list.")
    return root, folder, state


def _caller(root, state):
    for agent, row in state["workers"].items():
        if Path(row["path"]) == root:
            return agent
    raise ValueError("Run this command from the assigned worker worktree.")


def _note_data(message, files):
    if (not isinstance(files, list) or len(files) > 128 or not isinstance(message, str)
            or len(message) > 1000 or any(unicodedata.category(c) == "Cc" for c in message)):
        raise ValueError("Use a single-line note of at most 1,000 characters and up to 128 paths.")
    paths = set()
    for raw in files:
        if not isinstance(raw, str) or len(raw) > 1024:
            raise ValueError("Invalid file name")
        path = raw.replace("\\", "/")
        if (PureWindowsPath(path).drive or ":" in path or not path.isprintable()
                or any(s in ("", ".", "..", ".git") for s in path.lower().split("/"))):
            raise ValueError("Use repository-relative paths without traversal.")
        paths.add(path)
    return dict(note=message, files=sorted(paths))


def note(worktree: Path, session: str, message: str, files: list[str]):
    """Publish intentions without locking files or writing source."""
    root, folder, state = _load(worktree, session)
    agent = _caller(root, state)
    data = dict(_note_data(message, files), agent=agent,
                updated=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    _save(folder / ("note-" + agent + ".json"), data)
    return data


def _tips(root, state):
    branches = {state["integration"], *(row["branch"] for row in state["workers"].values())}
    refs = {"refs/heads/" + name: name for name in branches}
    raw = git(root, "for-each-ref", "--format=%(refname)%00%(objectname)%00%(objecttype)%00%(symref)",
              *sorted(refs))
    tips = {}
    for line in raw.splitlines():
        fields = line.decode().split("\0")
        if (len(fields) != 4 or fields[0] not in refs or fields[2:] != ["commit", ""]
                or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", fields[1])):
            raise ValueError("Team branches must refer directly to commits.")
        tips[refs.pop(fields[0])] = fields[1]
    if refs:
        raise ValueError("Missing team branch.")
    return tips


def status(repo: Path, session: str):
    root, folder, state = _load(repo, session)
    tips = _tips(root, state)
    head = tips[state["integration"]]
    touched = defaultdict(set)
    for agent, row in state["workers"].items():
        tip = tips[row["branch"]]
        behind = ahead = 0
        if tip != head:
            behind, ahead = map(int, _value(root, "rev-list", "--left-right", "--count",
                                             head + "..." + tip).split())
        dirty = _dirty(Path(row["path"]))
        changed = []
        if ahead:
            names = git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                        "--name-only", "-z", head + "..." + tip, "--")
            changed = sorted(p.decode() for p in names.split(b"\0") if p)
        path = folder / ("note-" + agent + ".json")
        data = _read(path) if path.exists() else {}
        row.update(_note_data(data.get("note", ""), data.get("files", [])))
        row.update(head=tip, behind=behind, ahead=ahead, dirty=dirty, changed=changed)
        for name in (*dirty, *changed, *row["files"]):
            touched[name].add(agent)
    overlaps = [dict(path=p, agents=sorted(ids)) for p, ids in sorted(touched.items()) if len(ids) > 1]
    return dict(state, integration_head=head, overlaps=overlaps)


def sync(repo: Path, session: str, *, publish=False, expect: str | None = None, require_changes=()):
    if expect is not None and not publish:
        raise ValueError("--expect requires --apply.")
    state = status(repo, session)
    return _sync_state(repo, state, publish=publish, expect=expect, require_changes=require_changes)


def _sync_state(repo, state, *, publish=False, expect=None, require_changes=()):
    """Use one status snapshot for delivery checks and the exact tips passed to Git."""
    rows = state["workers"]
    if not isinstance(require_changes, (list, tuple)) or not all(
            isinstance(agent, str) and agent in rows for agent in require_changes):
        raise ValueError("--require-changes must name registered workers.")
    dirty = {a: row["dirty"] for a, row in rows.items() if row["dirty"]}
    if dirty:
        return dict(status="dirty", dirty=dirty, commit=None, conflicts=[],
                    previous=state["integration_head"])
    # Notes, empty commits and a successful process exit are not file changes.
    missing = sorted({agent for agent in require_changes if not rows[agent]["changed"]})
    if missing:
        return dict(status="incomplete", missing=missing, commit=None, conflicts=[],
                    previous=state["integration_head"])
    tips = {a: row["head"] for a, row in rows.items()}
    return integrate(Path(repo).resolve(), state["session"], state["base"], tips, publish=publish,
                     expect=expect, basis=state["integration_head"])


def pull(worktree: Path, session: str):
    """An explicit fast-forward affects only the clean calling worker."""
    root, _, state = _load(worktree, session)
    agent = _caller(root, state)
    if _dirty(root):
        raise ValueError("Commit or set aside current edits before pulling the integrated version.")
    ref = "refs/heads/" + state["integration"]
    target = _value(root, "rev-parse", "--verify", ref)
    git(root, "merge", "--no-edit", "--ff-only", target)
    # Another writer can publish during the fast-forward. Report the new tip
    # without automatically pulling more code into the caller's working tree.
    head = _value(root, "rev-parse", "HEAD")
    latest = _value(root, "rev-parse", "--verify", ref)
    behind = 0 if head == latest else int(_value(root, "rev-list", "--count", head + ".." + latest))
    result = dict(agent=agent, head=head, integration_head=latest, behind=behind)
    if behind:
        result.update(status="behind", target=target)
    return result
