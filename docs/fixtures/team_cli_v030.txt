"""Explicit local coordination commands. No background daemon or repository publishing."""
import json
from pathlib import Path
import time


def add_command(sub):
    team = sub.add_parser("team", help="Coordinate concurrent editors / 多助手同时开发")
    return configure(team)


def configure(team):
    subcommands = team.add_subparsers(dest="operation", required=True)
    commands = {}
    for name, help_text in (
        ("start", "Create an isolated worktree for each agent / 创建独立工作树"),
        ("note", "Share intent and relative paths / 声明任务和预计修改的路径"),
        ("status", "List changes and overlapping work / 查看改动及重叠"),
        ("watch", "Watch for changes until interrupted / 持续查看重叠改动"),
        ("sync", "Preview committed changes, optionally update the local integration branch / 预览或应用"),
        ("pull", "Fast-forward the clean calling worker / 快进当前工作树"),
    ):
        cmd = subcommands.add_parser(name, help=help_text)
        cmd.add_argument("repo", type=Path, help="Repository or assigned worktree")
        cmd.add_argument("session", help="Local session name, e.g. sprint1")
        cmd.add_argument("--json", action="store_true", help="JSON, or JSON Lines for watch")
        commands[name] = cmd
    commands["start"].add_argument("--agents", nargs="+", default=["codex", "claude", "antigravity"])
    commands["start"].add_argument("--base", default="HEAD")
    commands["start"].add_argument("--dir", type=Path, dest="directory", help="Empty parent outside the repository")
    commands["note"].add_argument("message", help="Single-line task note")
    commands["note"].add_argument("--files", nargs="*", default=[], help="Repository-relative files")
    commands["watch"].add_argument("--interval", type=int, default=4, help="Seconds between scans (1–3600)")
    commands["sync"].add_argument("--apply", action="store_true", help="Update the local integration branch only")
    return subcommands


def _safe(text):
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def _display(data, as_json):
    if as_json or "workers" not in data:
        print(json.dumps(data, ensure_ascii=False, indent=None if as_json else 2), flush=True)
        return
    print(f"{data['session']}  {data['integration']}  {data.get('integration_head', data['base'])[:12]}")
    if data.get("original_dirty"):
        print("Only committed files were copied. Original edits are untouched. 只使用已提交版本。")
    for agent, row in data["workers"].items():
        print(f"  {agent}  {_safe(row['path'])}")
        if "head" in row:
            print(f"    {row['head'][:12]}  ahead {row['ahead']}  behind {row['behind']}  {_safe(row['note'])}")
            for label in ("files", "dirty", "changed"):
                if row[label]:
                    print(f"    {label}  " + ", ".join(_safe(p) for p in row[label]))
    for entry in data.get("overlaps", []):
        print("  OVERLAP / 同时修改  " + _safe(entry["path"]) + "  " + ", ".join(entry["agents"]))
    print(flush=True)


def run_team(args):
    from . import team
    repo, session = args.repo, args.session
    if args.operation == "start":
        result = team.start(repo, session, agents=args.agents, base=args.base, directory=args.directory)
    elif args.operation == "note":
        result = team.note(repo, session, args.message, args.files)
    elif args.operation == "pull":
        result = team.pull(repo, session)
    elif args.operation == "sync":
        result = team.sync(repo, session, publish=args.apply)
    elif args.operation == "watch":
        if not 1 <= args.interval <= 3600:
            raise ValueError("Watch interval must be 1–3600 seconds.")
        previous = None
        try:
            while True:
                data = team.status(repo, session)
                if data != previous:
                    _display(data, args.json)
                    previous = data
                time.sleep(args.interval)
        except KeyboardInterrupt:
            return 0
    else:
        result = team.status(repo, session)
    _display(result, args.json)
    return int(result.get("status") in ("conflict", "dirty"))
