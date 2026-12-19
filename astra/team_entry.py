"""Standalone Astra Team. Worktree commands only need Git and the Python standard library."""
import argparse
from pathlib import Path
import sys

from . import __version__
from .team_cli import configure, run_team


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(prog="astra-team", description=__doc__)
    parser.add_argument("--version", action="version", version="astra-team " + __version__)
    sub = configure(parser)
    serve = sub.add_parser("serve", help="Read-only MCP status server / 只读协作状态服务")
    serve.add_argument("repo", type=Path)
    serve.add_argument("session")
    args = parser.parse_args()
    if sys.version_info < (3, 12):
        parser.error("Python 3.12+ is required.")
    try:
        if args.operation == "serve":
            try:
                from .team_mcp import create_team_server
            except ImportError:
                parser.error('The optional server needs MCP. Run python -m pip install "mcp==1.30.0"')
            create_team_server(args.repo, args.session).run(transport="stdio")
            return 0
        return run_team(args)
    except (ValueError, OSError) as exc:
        print(f"astra-team · {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
