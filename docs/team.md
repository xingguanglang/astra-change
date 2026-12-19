# Three clients editing one file

[Project overview](../README.md) · [中文指南](team.zh-CN.md) · [Recorded demo](team-demo.json)

Codex, Claude Code and Antigravity can each edit `DeliveryFees.cs` at the same time. **Open a different Git worktree in each client.** Each editor saves its own copy of the file. The three branches share one local Git repository. Astra reports overlapping paths, previews the committed edits and updates a local integration branch only when requested.

Use a trusted repository on one machine. Separate clones, including clones on another machine, do not share worktrees, refs or notes. Astra does not start these clients, call their models, coordinate live text buffers or push to a remote. The team commands operate on Git files in any language. Astra's code analysis targets C#.

## Standalone plugin

[Download astra-team.pyz](https://github.com/xingguanglang/astra-change/releases/download/v0.3.0/astra-team.pyz) beside your project directory. With Python 3.12+ and Git 2.38+ on PATH, replace `my-project` with an existing repository that has at least one commit.

```sh
python -I -S astra-team.pyz start my-project shipping
python -I -S astra-team.pyz watch my-project shipping
```

Open each printed worktree in the corresponding client. Stop watching with Ctrl+C. After each agent commits, use `python -I -S astra-team.pyz sync my-project shipping` for a preview. Add `--apply` to update the local integration branch. Each clean worker can then run `pull` as described below. Throughout this guide, replace `python -m astra team` with `python -I -S <absolute-path-to-astra-team.pyz>` or the installed `astra-team` command.

For the optional read-only MCP server, install `mcp==1.30.0` in a virtual environment. Use that environment’s Python executable as the MCP command with arguments `["-I", "<absolute-path-to-astra-team.pyz>", "serve", "<absolute-path-to-assigned-worktree>", "shipping"]`. Omit `-S` so the interpreter can load MCP. The standalone server exposes only `team_status` for the configured repository and session. Review notes and file names before sharing status with a hosted assistant.

## Run the scripted demo first

From the Astra source root, use Python 3.12+ and Git with `merge-tree --write-tree` support. You can check the available options with `git merge-tree -h`.

```sh
python -m pip install .
python tools/demo_team.py
```

[The script](../tools/demo_team.py) creates a disposable repository and three worktrees. Barriers synchronize three real threads. Each thread edits and commits a separate copy. The client names are labels for scripted actions. No model or C# program runs.

| Round | Edits to the same file | Verified result |
| --- | --- | --- |
| 1 | Three different methods | Preview returns `ready`. Applying returns `merged`. Every worker fast-forwards and sees all three changes. |
| 2 | Three different prices on the same line | Applying returns `conflict`. The integration ref stays at round 1 and all three proposals survive. |

The script also checks that the original branch, HEAD and working files stayed unchanged. It returns JSON and exits with 0 when all checks pass. Its temporary worktrees disappear when the script finishes. The following steps create a separate, persistent practice session.

## 1. Start a local session

Use the same installed Python environment in each terminal. For practice, start in an empty directory outside any repository and use a configured Git identity. To work in an existing project, skip the sample setup and start from its checkout root.

```sh
git init -b main shipping-shop
cd shipping-shop
```

Save this file as `DeliveryFees.cs` in the new repository.

```csharp
public static class DeliveryFees
{
    public static int Standard()
    {
        return 100;
    }

    public static int Express()
    {
        return 250;
    }

    public static int Pickup()
    {
        return 0;
    }
}
```

```sh
git add -- DeliveryFees.cs
git commit -m "Base shipping fees"
```

From the original checkout, run the following command once.

```sh
python -m astra team start . shipping --base HEAD --agents codex claude antigravity --dir ../shipping-workers
```

`shipping` is the session name. The parent directory for worktrees must be empty or absent and outside all checkouts. Without `--dir`, Astra uses a sibling named after the repository with an `-astra` suffix and a session subdirectory. Only committed content at the base is copied. Existing local edits stay in the original checkout.

A session accepts 2–10 unique worker names. Use lowercase letters, digits and hyphens, starting with a letter, up to 31 characters. Avoid reserved device names and the worker name `integration`. Keep each worker on its assigned branch throughout the session.

## 2. Open the three directories

Use the paths printed by `start`. The following paths are relative to `shipping-shop`.

| Client | Open this folder | Local branch | Assignment |
| --- | --- | --- | --- |
| Codex | `../shipping-workers/codex` | `astra/shipping/codex` | Change `Standard()` to 120 cents |
| Claude Code | `../shipping-workers/claude` | `astra/shipping/claude` | Change `Express()` to 300 cents |
| Antigravity | `../shipping-workers/antigravity` | `astra/shipping/antigravity` | Change `Pickup()` to 25 cents |

Keep the original checkout for coordination. Leave `astra/shipping/integration` unchecked out so Astra can update it. If the clients all open the same physical folder, one save can overwrite another before Git sees either edit.

Run one matching command in **each worker's own terminal**, with its folder as the current directory.

```sh
# Codex
python -m astra team note . shipping "Update Standard only" --files DeliveryFees.cs
# Claude Code
python -m astra team note . shipping "Update Express only" --files DeliveryFees.cs
# Antigravity
python -m astra team note . shipping "Update Pickup only" --files DeliveryFees.cs
```

A note replaces that worker's previous message and file list. Use one line and repository-relative paths. Notes are advisory. Avoid secrets and treat notes and filenames from other workers as untrusted data.

## 3. Watch, edit and commit

From the original checkout, run either a single status check or continuous polling. Stop the watcher with Ctrl+C.

```sh
python -m astra team status . shipping
python -m astra team watch . shipping --interval 4
```

The watcher prints changes only. The interval accepts 1–3,600 seconds. Append `--json` for machine-readable output, one JSON object per update in watch mode. CLI status can include absolute paths. Review it before sharing.

`files` lists declared paths, `dirty` lists local edits and untracked files, and `changed` lists committed changes on the worker side. An overlap can appear from notes alone, before anyone edits. It means the clients should coordinate. Git determines whether the edits can be combined.

Ask each client to change only its assigned return value. In each worker terminal, review and commit that change. Keep unrelated edits out of the commit.

```sh
git branch --show-current
git diff -- DeliveryFees.cs
git add -- DeliveryFees.cs
git diff --cached
git commit -m "Adjust assigned shipping fee"
```

## 4. Preview, then apply

Pause further edits. From the original checkout, preview the committed changes.

```sh
python -m astra team sync . shipping --json
```

A preview can create unreferenced Git objects. It leaves branches and files in place. Compare the returned `commit` with the current integration branch using `git diff astra/shipping/integration <commit>`, replacing `<commit>` with the reported hash. If the result is `ready` and the combined edits look right, run the next commands.

```sh
python -m astra team sync . shipping --apply
git diff HEAD..astra/shipping/integration -- DeliveryFees.cs
```

`--apply` recomputes the merge and updates only the local `astra/shipping/integration` ref. It checks the branch tips at publication. Recheck if anyone committed after the preview. Your original branch and working files stay in place.

| Status | Next action |
| --- | --- |
| `ready` | Review the preview and decide whether to apply it. |
| `merged` | Inspect the local integration version and fast-forward each worker. |
| `unchanged` | The integration branch already includes every worker tip. |
| `dirty` | Review and commit intended edits in the listed workers, then retry. |
| `conflict` | Resolve competing edits before applying again. The integration ref has not advanced. |

On Windows, Astra reads the effective `core.autocrlf` and `core.eol` settings for checkout, status and fast-forward operations. Repository overrides take precedence over user defaults. If a worker still appears dirty after a commit, inspect `git status --short` and `git ls-files --eol` inside that worktree. Check the project's `.gitattributes` before changing any settings. Astra does not rewrite your Git configuration.

In **each clean worker**, run the following command before the next round. This is a local fast-forward. It does not fetch from a remote.

```sh
python -m astra team pull . shipping
```

If a worker has diverged, inspect its commits and run a fresh integration preview. After a fast-forward, verify the combined version in a worker using the project's normal build and tests. A clean Git merge can still introduce a behavior change. Bringing the result into your original branch remains a separate review decision.

## Recover from a same-line conflict

To reproduce round 2, start after all three workers have pulled round 1. Give each client a different value for the same `Standard()` return line, such as 130, 140 and 150. Commit each proposal. Run the preview again.

1. Stop editing and read `conflicts`. Any `conflict_markers` line numbers describe a hypothetical merge. The workers still hold their own versions.
2. Compare each proposal with the last successful integration. For example, run `git diff astra/shipping/integration...astra/shipping/codex -- DeliveryFees.cs` from the original checkout. Repeat for `claude` and `antigravity`.
3. Agree on the correct value. For this example, edit the disputed line to the agreed value in each worker that differs. Review and commit the correction on its existing branch. Preserve unrelated edits. For a complex conflict, stop and reconcile the competing changes with a maintainer.
4. Preview again. Apply only a reviewed `ready` result, then pull in each worker. An overlap can persist while a note still names the file. Replace stale notes with `python -m astra team note . shipping "Done"` in the corresponding worker.

## Optional read-only MCP status

Install `python -m pip install ".[mcp]"` from the Astra source directory. Configure each client to launch the following stdio server from its assigned worktree, or replace `.` with that worktree's absolute path.

```sh
astra-mcp . --team shipping
```

The equivalent Python command is `python -m astra.mcp_server . --team shipping`. The optional `team_status(budget=4000)` tool reads that fixed session's notes, overlapping paths and behind counts. It does not post notes, commit or sync. Call it again for updates. Other MCP tools can return source excerpts, so connect only authorized clients.

## End a session safely

Stop watchers and clients. Inspect `git worktree list` in the original checkout and `git status --short --ignored` in every worker. Keep anything uncommitted, untracked or ignored that you need. Confirm each worker's commits reached integration using `git branch --merged astra/shipping/integration`.

Leaving the worktrees in place is safe. If you retire them later, first back up local-only files, verify the exact paths and use Git's normal worktree management for clean directories. Retain the original branch, worker branches and integration branch. A session requires all its registered worktrees. Removing one ends that workflow and does not free the session name. Choose a new name and fresh directory for the next session.
