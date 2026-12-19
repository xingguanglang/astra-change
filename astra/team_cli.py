"""Explicit local coordination commands. No background daemon or repository publishing."""
import argparse
import json
from pathlib import Path
import sys
import time


def add_command(sub):
    team = sub.add_parser("team", help="Coordinate concurrent editors / 多助手同时开发")
    return configure(team)


def configure(team):
    team.epilog = (
        "sync previews committed changes. --apply updates only the local integration branch. "
        "sync 预览已提交的改动。--apply 只更新本地集成分支。"
    )
    subcommands = team.add_subparsers(dest="operation", required=True)
    commands = {}
    for name, help_text in (
        ("start", "Create an isolated worktree for each agent / 创建独立工作树"),
        ("note", "Share intent and relative paths / 声明任务和预计修改的路径"),
        ("status", "List changes and overlapping work / 查看改动及重叠"),
        ("connect", "Print worker-specific MCP settings / 生成当前工作树的只读 MCP 配置"),
        ("probe", "Test the local read-only MCP connection / 自检本地只读 MCP 连接"),
        ("watch", "Watch for changes until interrupted / 持续查看重叠改动"),
        ("sync", "Preview committed changes, optionally update the local integration branch / 预览或应用"),
        ("verify", "Test a reviewed preview in temporary directories / 分别测试单方改动及合并候选"),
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
    for operation in ("connect", "probe"):
        commands[operation].add_argument("client", choices=("codex", "claude", "antigravity"))
    commands["probe"].add_argument("--saved", action="store_true",
                                   help="Also compare the project's local server entry without executing it")
    commands["watch"].add_argument("--interval", type=int, default=4, help="Seconds between scans (1–3600)")
    commands["sync"].add_argument("--apply", action="store_true", help="Update the local integration branch only")
    commands["sync"].add_argument("--expect", metavar="COMMIT",
                                  help="With --apply, require the full commit ID of the reviewed preview")
    commands["sync"].add_argument("--require-changes", nargs="+", metavar="WORKER", default=(),
                                  help="Require a committed file change from each named worker")
    check = commands["verify"]
    check.add_argument("--expect", required=True, metavar="COMMIT", help="Full ID of the reviewed ready preview")
    check.add_argument("--require-changes", nargs="+", metavar="WORKER", default=())
    check.add_argument("--timeout", type=int, default=120, help="Seconds per foreground test command (1–3600)")
    check.add_argument("--show-output", action="store_true", help="Forward trusted test output to stderr")
    check.add_argument("--pairs-on-failure", action="store_true", help="Also check pairs for 3–6 contributors")
    runner = check.add_mutually_exclusive_group(required=True)
    runner.add_argument("--run", nargs=argparse.REMAINDER,
                        help="Last option. Trusted foreground test command, exit codes only. No sandbox.")
    runner.add_argument("--unittest-pattern", metavar="PATTERN",
                        help="Discover trusted Python tests and compare executed test IDs. No sandbox.")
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
                if row.get(label):
                    print(f"    {label}  " + ", ".join(_safe(p) for p in row[label]))
    for entry in data.get("overlaps", []):
        print("  OVERLAP / 同时修改  " + _safe(entry["path"]) + "  " + ", ".join(entry["agents"]))
    dirty_workers = sum(bool(row.get("dirty")) for row in data["workers"].values())
    print(f"Workers: {len(data['workers'])} | With uncommitted files: {dirty_workers} | "
          f"Overlapping paths: {len(data.get('overlaps', []))}")
    print(flush=True)


def run_team(args):
    from . import team
    repo, session = args.repo, args.session
    if args.operation == "start":
        result = team.start(repo, session, agents=args.agents, base=args.base, directory=args.directory)
    elif args.operation == "note":
        result = team.note(repo, session, args.message, args.files)
    elif args.operation in ("connect", "probe"):
        from .team_connect import connect, probe
        archive = getattr(globals().get("__loader__"), "archive", None)
        if args.operation == "probe":
            result = probe(repo, session, args.client, saved=args.saved)
            _display(result, args.json)
            return int(not result["ok"])
        result = connect(repo, session, args.client, archive=archive)
        if not args.json:
            print(_safe(result["instructions"]), file=sys.stderr)
            config = result["config"]
            print(config.rstrip() if isinstance(config, str) else json.dumps(config, ensure_ascii=False, indent=2))
            return 0
    elif args.operation == "pull":
        result = team.pull(repo, session)
    elif args.operation == "verify":
        from .team_verify import verify
        result = verify(repo, session, args.expect, args.run, timeout=args.timeout,
                        require_changes=args.require_changes, pairs=args.pairs_on_failure,
                        show_output=args.show_output, unittest_pattern=args.unittest_pattern)
        _display(result, args.json)
        return int(result["status"] != "passed")
    elif args.operation == "sync":
        result = team.sync(repo, session, publish=args.apply, expect=getattr(args, "expect", None),
                           require_changes=getattr(args, "require_changes", ()))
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
            if not args.json:
                print("Stopped watching / 已停止监看", file=sys.stderr, flush=True)
            return 0
    else:
        result = team.status(repo, session)
    _display(result, args.json)
    return int(result.get("status") in ("conflict", "dirty", "stale", "behind", "incomplete"))
