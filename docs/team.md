# Three clients editing one file

[Three-client live trial](live-trial.md) · [Project overview](../README.md) · [中文指南](team.zh-CN.md) · [Scripted demo](team-demo.json)

Codex, Claude Code and Antigravity can each edit `DeliveryFees.cs` at the same time. **Open a different Git worktree in each client.** Each editor saves its own copy of the file. The three branches share one local Git repository. Astra reports overlapping paths, previews the committed edits and updates a local integration branch only when requested.

Use a trusted repository on one machine. Separate clones, including clones on another machine, do not share worktrees, refs or notes. Astra does not start these clients, call their models, coordinate live text buffers or push to a remote. The team commands operate on Git files in any language. Astra's code analysis targets C#.

## Standalone plugin

[Download astra-team.pyz](https://github.com/xingguanglang/astra-change/releases/download/v0.4.0/astra-team.pyz) beside your project directory. With Python 3.12+ and Git 2.38+ on PATH, replace `my-project` with an existing repository that has at least one commit.

```sh
python -I -S astra-team.pyz start my-project shipping
python -I -S astra-team.pyz watch my-project shipping
```

Open each printed worktree in its client. Stop watching with Ctrl+C. Once everyone commits, preview with `python -I -S astra-team.pyz sync my-project shipping --json`. Review the result before applying it as shown in step 4.

The examples below use `python -m astra team`, which requires Astra installed in that Python environment. With the standalone download, replace that prefix with `python -I -S "<absolute-path-to-astra-team.pyz>"`. Only the optional MCP server needs extra Python packages.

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

### Optional read-only MCP connection

Run `connect` in the **assigned worktree**. The original checkout is rejected. Choose the matching client below and substitute the absolute archive path. Use a Python environment with `python -m pip install "mcp==1.30.0"` if you want the client to run the server.

```sh
python -I -S "<absolute-path-to-astra-team.pyz>" connect . shipping codex
python -I -S "<absolute-path-to-astra-team.pyz>" connect . shipping claude
python -I -S "<absolute-path-to-astra-team.pyz>" connect . shipping antigravity
```

`connect` prints settings without writing files or starting clients. It sends raw TOML or JSON to stdout and instructions to stderr. With `--json`, stdout is an envelope containing `worker`, `cwd`, `session`, `client`, `server`, `location`, `instructions` and `config`. Use only `config` for the client. It is a TOML string for Codex and a JSON object for the others.

The generated command runs the **same Python interpreter** with `-I` and the archive, omitting `-S` so MCP can load. Keep that archive in place. The installed alternative, `python -m astra team connect . shipping codex`, generates `-I -m astra.team_entry`. Install Astra and MCP in that environment before using it.

| Client | How to load the `astra_live` server |
| --- | --- |
| [Codex](https://developers.openai.com/codex/mcp/) | Merge the generated table into the trusted worker's `.codex/config.toml`. For a [single CLI run](https://developers.openai.com/codex/cli/reference/), pass each generated value with a separate `-c mcp_servers.astra_live.<key>=<TOML-value>` argument. Preserve the TOML quoting. |
| [Claude Code](https://code.claude.com/docs/en/cli-reference) | Save the JSON in a new private file outside the repository. Launch `claude --mcp-config "<path-to-file>"` in the worker. The project file is `.mcp.json`. |
| [Antigravity](https://antigravity.google/docs/mcp/) | Merge the `astra_live` entry under `mcpServers` in the trusted worker's `.agents/mcp_config.json`. Use `/mcp` to check the connection. |

**Keep absolute paths private and out of commits.** Prefer temporary settings. For a local workspace file, first run `git ls-files -- <path>`. If tracked, leave it unchanged and use a temporary option or the CLI status command. Otherwise, check `git check-ignore -v -- <path>`. If needed, append just the exact root-relative pattern, such as `/.agents/mcp_config.json`, to the local exclude file located by `git rev-parse --git-path info/exclude`. This file is shared across worktrees. Preserve existing settings, stop on a duplicate server name and never redirect output over an existing file. Verify `git status --short --untracked-files=all` is clean. At the end, undo only your local additions.

Ask the client to call `team_status` and inspect the tool result. This server exposes only that read-only tool. It distinguishes workers with committed or pending edits from workers who only named the file in a note. A worker with both kinds of edits counts once per path. Call again for fresh status. Review filenames and shared notes before sharing them with a hosted model.

In the research version, try `team_status` with `{"budget":256}` for an initial check. Paths with multiple editors come first, followed by paths with one editor and then plans. The result lists actual editors separately from workers who only announced an edit. Long paths preserve both ends. A clipped result can still omit details, especially with many active files or long worker names. Increase the character budget up to 16000 or review the full local CLI output before integrating. The default remains 4000 characters.

### Check the read-only service locally

In the assigned worktree, run the command for your client. Replace `codex` with `claude` or `antigravity` as needed. The probe needs the MCP dependency, so omit `-S`. For the installed package use `python -I -m astra.team_entry` instead of the archive.

```sh
python -I "<absolute-path-to-astra-team.pyz>" probe . shipping codex --json
python -I "<absolute-path-to-astra-team.pyz>" probe . shipping codex --saved --json
```

The first form starts only the bundled local status service and checks a real stdio request. The second also requires the project's saved `astra_live` entry to match the generated one exactly. Extra settings on that server count as a difference. The probe never launches a command read from a configuration file. It does not read global settings, contact a model or check client trust. If your client loads an external config, use the first form. Confirm the actual client can call `team_status` separately.

Exit 0 means `ready`. Exit 1 describes a local check failure. For `missing_config`, `invalid_config` or `different_config`, compare the local entry against `connect` before making changes. For `mcp_missing`, check the Python environment. For `timeout`, `server_failed`, `unexpected_tools` or `status_failed`, check the installation, the assigned worktree and session. Invalid arguments and worktree errors exit 2.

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

For tasks where **every named worker must contribute**, add `--require-changes codex claude antigravity` to both preview and apply. A successful client exit, a note or an empty commit cannot satisfy this check. Each named worker must have a file difference committed since its merge base with integration. Omit workers assigned only to review. After a successful sync, use the ordinary status command for confirmation because the contributions have already been integrated.

A preview can create unreferenced Git objects. It leaves branches and files in place. When the result is `ready`, replace both occurrences of `<commit>` below with the **full** preview `commit` ID. Inspect the diff before running the second command.

```sh
git diff astra/shipping/integration <commit>
python -m astra team sync . shipping --apply --expect <commit>
git diff HEAD..astra/shipping/integration -- DeliveryFees.cs
```

`--apply` recomputes the merge. With `--expect`, only the reviewed result can advance the local `astra/shipping/integration` branch. Git also verifies the worker and integration tips in one transaction. Omitting `--expect` permits an updated merge. Your original branch and files stay in place.

| Status | Next action |
| --- | --- |
| `ready` | Review the preview and decide whether to apply it. |
| `merged` | Inspect the local integration version and fast-forward each worker. |
| `unchanged` | The integration branch already includes every worker tip. |
| `dirty` | Review and commit intended edits in the listed workers, then retry. |
| `incomplete` | Check the workers listed in `missing`. The requested file changes have not been committed. No integration update occurred. |
| `conflict` | Resolve competing edits before applying again. The integration ref has not advanced. |
| `stale` | The recomputed commit differs from `expected`. No update was applied. Preview and review again before using a new ID. |

On Windows, Astra reads the effective `core.autocrlf` and `core.eol` settings for checkout, status and fast-forward operations. Repository overrides take precedence over user defaults. If a worker still appears dirty after a commit, inspect `git status --short` and `git ls-files --eol` inside that worktree. Check the project's `.gitattributes` before changing any settings. Astra does not rewrite your Git configuration.

In **each clean worker**, run the following command before the next round. This is a local fast-forward. It does not fetch from a remote.

```sh
python -m astra team pull . shipping
```

If integration advances during `pull`, the worker may already have fast-forwarded to `target` while `integration_head` is newer. A `behind` status and **exit code 1** tell automation to stop. Review the new commits, confirm a clean worktree and pull again. A diverged worker needs a fresh integration review. For `sync`, `dirty`, `conflict` and `stale` also exit 1. Invalid arguments and operational errors exit 2.

After a fast-forward, run the project's normal build and tests in a worker. A clean Git merge can still introduce a behavior change. Bringing the result into your original branch remains a separate review decision.

## Recover from a same-line conflict

To reproduce round 2, start after all three workers have pulled round 1. Give each client a different value for the same `Standard()` return line, such as 130, 140 and 150. Commit each proposal. Run the preview again.

1. Stop editing and read `conflicts`. Any `conflict_markers` line numbers describe a hypothetical merge. The workers still hold their own versions.
2. Compare each proposal with the last successful integration. For example, run `git diff astra/shipping/integration...astra/shipping/codex -- DeliveryFees.cs` from the original checkout. Repeat for `claude` and `antigravity`.
3. Agree on the correct value. For this example, edit the disputed line to the agreed value in each worker that differs. Review and commit the correction on its existing branch. Preserve unrelated edits. For a complex conflict, stop and reconcile the competing changes with a maintainer.
4. Preview again. Apply only a reviewed `ready` result, then pull in each worker. An overlap can persist while a note still names the file. Replace stale notes with `python -m astra team note . shipping "Done"` in the corresponding worker.

## End a session safely

Stop watchers and clients. Inspect `git worktree list` in the original checkout and `git status --short --ignored` in every worker. Keep anything uncommitted, untracked or ignored that you need. Confirm each worker's commits reached integration using `git branch --merged astra/shipping/integration`.

Leaving the worktrees in place is safe. If you retire them later, first back up local-only files, verify the exact paths and use Git's normal worktree management for clean directories. Retain the original branch, worker branches and integration branch. A session requires all its registered worktrees. Removing one ends that workflow and does not free the session name. Choose a new name and fresh directory for the next session.

## Test the preview before applying it

**Tests run with your local permissions, without a sandbox.** Review the command, code and tests in every branch and intermediate combination first. They can read environment variables, access the network and modify files outside the temporary directory.

Replace `<full-preview-commit>` with the full ID from the reviewed preview. Put all verification options before `--run`. Everything after it is the trusted foreground command, invoked directly without a shell.

```sh
python -m astra team verify . shipping --expect <full-preview-commit> --pairs-on-failure --timeout 120 --json --run python -m unittest -q
```

Tests start only for a matching `ready` preview. Use `--require-changes` to require committed file changes from named workers. Astra runs the same command sequentially on fresh snapshots of the current integration, each worker with new commits merged separately into that integration, then the full candidate. Snapshots contain tracked regular files without `.git`. Symlinks and submodules are rejected.

Optional `--pairs-on-failure` tests pairs only when 3–6 workers participate and only the full candidate fails. Each invocation succeeds only on exit code 0. Test discovery can differ across snapshots. Check which tests ran before interpreting a failure. Pair results cannot establish causation or coverage.

Test output stays hidden unless `--show-output` sends it to stderr. Only `status=passed` gives `verify` exit code 0. Other outcomes return 1 or 2. Integration stays in place. After review, apply separately with `python -m astra team sync . shipping --apply --expect <full-preview-commit>`.

### Check that the original tests actually ran

The research branch adds `verify` and `probe` after v0.4.0. Run from this source tree or build a separate app with `python tools/package_team.py --out results/astra-team-research.pyz`.

```sh
python -m astra team verify . shipping --expect <full-preview-commit> --pairs-on-failure --json --unittest-pattern "test_*.py"
```

Strict mode uses the current interpreter to discover Python tests. It compares the IDs of unittest cases that actually started in each snapshot. It counts duplicates, ignores order and records only counts and a digest. Removing, renaming or adding cases triggers `suite_changed` for review. Zero tests, skips, expected failures, unexpected successes, errors and missing evidence also prevent a pass. The same test ID may hide changed assertions. For critical contracts, keep a separate trusted test driver outside the project.

| Result | Interpretation |
| --- | --- |
| `possible_interaction` | Baseline and individual changes passed, candidate failed. Review the test and environment. |
| `baseline_failed` or `worker_failed` | Check the baseline or the individual change against the current integration first. |
| `suite_changed` or `inconclusive` | Test discovery or execution evidence needs review. |
| `stale` | Refresh and verify again after branch or worktree changes. |

`--run` provides `exit_code_only` evidence. Exit 1 counts as a failure. Other nonzero statuses or a timeout need review. Use an executable on PATH or an absolute interpreter path and a snapshot-relative script. Snapshots use raw Git bytes, capped at 64 MiB per file, without export or line-ending conversions. Timeouts control the foreground process only. Pair checks support up to six contributors. Even if all pairs pass, the full candidate must still pass.

Run `python -I -S tools/demo_team_verify.py` from a trusted source tree to exercise two discounts that exceed a shared cap when combined, followed by the repair and application. This scripted example uses a disposable repository and makes no model calls.
