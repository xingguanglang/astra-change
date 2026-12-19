"""Generate local client settings for a worker-bound, read-only team_status server."""
import json
from pathlib import Path
import stat
import sys

from . import team


SERVER = "astra_live"
CLIENTS = {
    "codex": (".codex/config.toml",
              "Merge this TOML table into the trusted worker project's local Codex config."),
    "claude": (".mcp.json",
               "Save the JSON outside the worktree and pass it to claude --mcp-config, "
               "or merge the server into the local project config."),
    "antigravity": (".agents/mcp_config.json",
                    "Merge this server into the trusted worker's local MCP config and check /mcp."),
}


def _entry(archive):
    if archive is None:
        return ["-I", "-m", "astra.team_entry"]
    try:
        path = Path(archive)
        if path.suffix.lower() == ".pyz" and stat.S_ISREG(path.lstat().st_mode):
            return ["-I", str(path.resolve(strict=True))]
    except (TypeError, OSError, RuntimeError):
        pass
    raise ValueError("Expected an existing regular .pyz file, not a link.")


def _toml(value):
    # JSON escapes work in TOML basic strings. Preserve non-BMP characters
    # literally rather than emitting disallowed UTF-16 surrogate escapes.
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def connect(repo: Path, session: str, client: str, *, archive=None) -> dict:
    """Return a config snippet only. Never write it or launch a client."""
    if not isinstance(client, str) or client not in CLIENTS:
        raise ValueError("Choose codex, claude or antigravity.")
    root, _, state = team._load(repo, session)
    worker = team._caller(root, state)
    args = [*_entry(archive), "serve", str(root), session]
    if client == "codex":
        config = (f"[mcp_servers.{SERVER}]\n"
                  f"command = {_toml(sys.executable)}\n"
                  f"args = {_toml(args)}\n"
                  'enabled_tools = ["team_status"]\n')
    else:
        entry = dict(command=sys.executable, args=args)
        if client == "antigravity":
            entry["enabledTools"] = ["team_status"]
        else:
            entry["type"] = "stdio"
        config = {"mcpServers": {SERVER: entry}}
    location, instructions = CLIENTS[client]
    return dict(client=client, worker=worker, cwd=str(root), session=session, server=SERVER,
                config=config, location=location,
                instructions=instructions + " This config contains absolute paths. "
                "Keep it local and untracked. Do not commit it.")
