"""Read C# snapshots without executing build scripts or changing the checkout."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import zlib

import skeleton
from . import csharp

SKIP = {".git", ".hg", ".svn", ".vs", ".idea", ".venv", "bin", "obj", "node_modules",
        "Library", "Temp", "Logs", "UserSettings", "Builds", "Build", ".astra"}
VERSION = hashlib.sha256(Path(csharp.__file__).read_bytes() +
                         Path(skeleton.__file__).read_bytes()).hexdigest()[:16]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked_root(repo):
    root = Path(repo).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("指定的项目根目录不存在。")
    return root


def _raise(error):
    raise error


def working_sources(repo):
    """Read all supported inputs. Do not silently ignore unreadable source paths."""
    root = checked_root(repo)
    sources = {}
    for folder, dirs, names in root.walk(on_error=_raise):
        dirs[:] = sorted(d for d in dirs if d not in SKIP
                         and not (folder / d).is_symlink() and not (folder / d).is_junction())
        for name in sorted(names):
            if not name.endswith(".cs"):
                continue
            path = folder / name
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"无法验证链接或非普通文件 {path}")
            sources[path.relative_to(root).as_posix()] = path.read_bytes()
    return sources


def git(repo, *args, stdin=None):
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE",
                 "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        env.pop(name, None)
    process = subprocess.run(["git", "-C", str(repo), *args], input=stdin if stdin is not None else b"",
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if process.returncode:
        raise ValueError(process.stderr.decode("utf-8", "replace").strip())
    return process.stdout


def git_snapshot(repo, rev, *, prefix=None):
    """Read base sources + trusted policy in a single batch, including for subprojects."""
    root = checked_root(repo)
    sha = git(root, "rev-parse", "--verify", "--end-of-options", rev + "^{commit}").decode().strip()
    paths, hashes = [], []
    entries = git(root, "ls-tree", "-rz", sha, "--", ".")
    for entry in entries.split(b"\0"):
        if not entry:
            continue
        meta, filename = entry.split(b"\t", 1)
        name = filename.decode()
        if name != "astra.toml" and not name.endswith(".cs"):
            continue
        if prefix and not name.startswith(prefix):
            continue
        if any(d in SKIP for d in name.split("/")[:-1]):
            continue
        if not meta.startswith(b"100"):
            raise ValueError(f"无法验证非常规 Git 文件 {name}")
        paths.append(name)
        hashes.append(meta.split()[-1])
    raw = git(root, "cat-file", "--batch", stdin=b"".join(h + b"\n" for h in hashes))
    pos, data = 0, {}
    for path, expected in zip(paths, hashes):
        end = raw.index(b"\n", pos)
        actual, kind, size = raw[pos:end].split()
        if actual != expected or kind != b"blob":
            raise ValueError(f"Git 无法读取 {path}")
        pos = end + 1
        data[path] = raw[pos:pos+int(size)]
        pos += int(size) + 1
    return sha, data.pop("astra.toml", None), data


@dataclass
class Snapshot:
    sources: dict[str, str]
    files: dict[str, dict]
    hashes: dict[str, str]
    hits: int
    memory_hits: int = 0
    reusable: bool = True

    def stats(self):
        return dict(files=len(self.sources), parsed=len(self.files)-self.hits, cached=self.hits,
                    memory_hits=self.memory_hits,
                    symbols=sum(len(f["symbols"]) for f in self.files.values()),
                    errors=[p for p, f in self.files.items() if f["error"]])


def cache_path(root):
    base = Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME")
                or Path.home() / ".cache")
    return base / "AstraChange" / (digest(str(root.resolve()).encode())[:24] + ".sqlite3")


def build(raw_files, cache=None, *, previous: Snapshot | None = None):
    """Rehash all inputs. Reuse only immutable syntax, never prior compiler bindings."""
    if not raw_files:
        raise ValueError("项目范围内没有找到 C# 源文件。")
    if cache is not None:
        cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    snap = Snapshot({}, {}, {}, 0)
    with closing(sqlite3.connect(cache or ":memory:", timeout=30)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS ast (key TEXT PRIMARY KEY, payload BLOB NOT NULL)")
        for path, raw in sorted(raw_files.items()):
            text = raw.decode("utf-8-sig").replace("\r\n", "\n")
            fingerprint = digest(text.encode())
            if (previous is not None and previous.reusable
                    and previous.hashes.get(path) == fingerprint):
                snap.sources[path] = previous.sources[path]
                snap.hashes[path] = fingerprint
                snap.files[path] = previous.files[path]
                snap.hits += 1
                snap.memory_hits += 1
                continue
            snap.sources[path] = text
            snap.hashes[path] = fingerprint
            key = digest(f"{VERSION}\0{path}\0{fingerprint}".encode())
            row = db.execute("SELECT payload FROM ast WHERE key=?", (key,)).fetchone()
            if row:
                try:
                    snap.files[path] = json.loads(zlib.decompress(row[0]))
                    snap.hits += 1
                    continue
                except (zlib.error, ValueError):
                    pass
            result = csharp.analyze(path, text)
            snap.files[path] = result
            payload = zlib.compress(json.dumps(result, ensure_ascii=False).encode(), level=2)
            db.execute("INSERT OR REPLACE INTO ast VALUES (?,?)", (key, payload))
    return snap
