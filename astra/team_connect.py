"""Generate local client settings for a worker-bound, read-only team_status server."""
import json
import os
from pathlib import Path
import stat
import sys
import tomllib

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


def _server_entry(client, config):
    if client == "codex":
        return tomllib.loads(config)["mcp_servers"][SERVER]
    return config["mcpServers"][SERVER]


def _no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate key")
        result[key] = value
    return result


def _saved_status(info, expected):
    """Compare only the named server in the fixed local file. Never run saved settings."""
    root = Path(info["cwd"])
    path = root / info["location"]
    try:
        if any(p.is_symlink() or p.is_junction() for p in (path.parent, path)):
            return "invalid_config"
        if not stat.S_ISREG(path.lstat().st_mode) or not path.resolve(strict=True).is_relative_to(root):
            return "invalid_config"
        with path.open("rb") as f:
            raw = f.read(1_048_577)
        if len(raw) > 1_048_576:
            return "invalid_config"
        text = raw.decode("utf-8-sig")
        config = text if info["client"] == "codex" else json.loads(
            text, object_pairs_hook=_no_duplicate_keys)
        saved = _server_entry(info["client"], config)
        return "matched" if saved == expected else "different_config"
    except (FileNotFoundError, KeyError):
        return "missing_config"
    except (OSError, ValueError, TypeError, RecursionError, RuntimeError):
        return "invalid_config"


async def _roundtrip(entry, cwd, session):
    """Use a freshly generated command only. Never return status text or server logs."""
    import asyncio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=entry["args"], cwd=Path(cwd))
    async with asyncio.timeout(60):
        with open(os.devnull, "w", encoding="utf-8") as sink:
            async with stdio_client(params, errlog=sink) as streams, ClientSession(*streams) as client:
                await client.initialize()
                listing = await client.list_tools()
                if len(listing.tools) != 1 or listing.nextCursor:
                    return "unexpected_tools"
                tool = listing.tools[0]
                if (tool.name != "team_status" or tool.annotations is None
                        or tool.annotations.readOnlyHint is not True
                        or tool.annotations.destructiveHint is not False):
                    return "unexpected_tools"
                result = await client.call_tool("team_status", {"budget": 512})
                prefix = f"会话 {session} · 集成 "
                if (result.isError or not result.content
                        or not getattr(result.content[0], "text", "").startswith(prefix)):
                    return "status_failed"
    return "ready"


def probe(repo: Path, session: str, client: str, *, saved=False):
    """Test the current installation or running zipapp. Never invoke a vendor CLI."""
    import asyncio
    archive = getattr(globals().get("__loader__"), "archive", None)
    info = connect(repo, session, client, archive=archive)
    entry = _server_entry(client, info["config"])
    result = dict(ok=False, client=client, worker=info["worker"], session=session,
                  server=SERVER, checked_saved=bool(saved), vendor_started=False)
    if saved:
        state = _saved_status(info, entry)
        if state != "matched":
            return dict(result, status=state)
    try:
        state = asyncio.run(_roundtrip(entry, info["cwd"], session))
    except ImportError:
        state = "mcp_missing"
    except TimeoutError:
        state = "timeout"
    except Exception:
        state = "server_failed"
    return dict(result, ok=state == "ready", status=state)
