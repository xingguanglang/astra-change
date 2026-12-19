# Astra Change

[![Astra verification](https://github.com/xingguanglang/astra-change/actions/workflows/astra.yml/badge.svg)](https://github.com/xingguanglang/astra-change/actions/workflows/astra.yml)
**v0.4.0** · Python 3.12+ · [MIT](LICENSE) · [简体中文](README.zh-CN.md)

> **Research branch** · [Three clients, three files, a clean Git merge and a broken contract](https://github.com/xingguanglang/astra-change/blob/research/verify-preview/research/interaction.md). Run `python -I -S tools/demo_team_verify.py` from this checkout. The new `team verify` and `team probe` commands are not included in the v0.4.0 downloads.

Astra is a local CLI and read-only MCP server for reviewing C# changes. Give it a task and a character budget to find relevant methods, callers, project rules and tests. After editing, compare the working tree with a Git commit to see which contracts changed and which tests to run first.

[User guide](docs/guide.md) · [Architecture](docs/architecture.md) · [Test report](docs/test-report.md) · [Contributing](CONTRIBUTING.md)

**Running multiple coding agents?** [Download Astra Team](https://github.com/xingguanglang/astra-change/releases/download/v0.4.0/astra-team.pyz) for any Git repository or use the built-in `astra team` command. [Start three worktrees, preview a merge and connect a read-only MCP client](docs/team.md).

### Live trial with three clients

Claude Code, Codex and Antigravity edited this project in parallel on Windows. Three changes to different functions landed together. Three different values for the same line stopped integration. After the clients agreed on a value, all three worktrees caught up without losing the original proposals. [Read the measurements and limits](docs/live-trial.md) or run `python tools/replay_clients.py` to replay the recorded diffs offline.

Version 0.4 adds `team connect` to print a worktree-specific MCP configuration. Use `team sync --apply --expect` with the full preview commit to refuse a different result if a teammate commits while you review.

## Try the rewards example

Suppose a service already lets a player claim one reward. You want to add `ClaimAll`. Where does the service prevent duplicate grants, and which tests depend on that code?

Run these commands in a Python 3.12+ virtual environment. Once installed, the basic example runs locally without a .NET SDK, model key or external service.

```sh
git clone https://github.com/xingguanglang/astra-change.git
cd astra-change
python -m pip install .
python -m astra plan examples/rewards "ClaimAll ClaimLocked" --budget 2400
python -m astra impact examples/rewards Astra.Rewards.RewardService.ClaimLocked
python -m astra check examples/rewards --json
```

The plan points to [`ClaimLocked`](examples/rewards/Services/RewardService.cs), the helper shared by both entry points. `impact` traces paths to **six candidate test methods**. The check reads [three rules](examples/rewards/astra.toml) and returns `"violations": []`. These commands analyze source without running the tests.

Use `python -m astra doctor --lang en` to inspect the environment. Some CLI messages, source comments and bundled reports are in Chinese.

## What a review can catch

The [bundled demo](demo.py) replays two deliberately broken changes to a small, in-memory C# service. The [recorded results](demo-report/evidence.json) show why the checks complement each other.

| Change | Static review | Behavior tests |
| --- | --- | --- |
| A batch endpoint bypasses authentication and writes directly to inventory | Three rule violations | Both original tests pass. A new authorization test fails. |
| The service grants a reward without recording the claim | No rule violation | An original single-claim test fails. |
| Both endpoints authenticate and share the same locked grant operation | No rule violation | All six tests pass, including concurrent claims. |

For a different failure mode, [the two-branch example](tools/demo_pair.py) adds a fee overload on one branch and a preview on the other. Both compile. Together they change a preview from 10 to 25 cents while settlement stays at 10. `pair --roslyn` identifies the changed call target. [View the evidence](benchmarks/pair.json).

## Three clients, one file

Run `python tools/demo_team.py` to replay two rounds of parallel edits with three scripted clients and real Git worktrees. Edits to separate methods merge. Competing edits to one line leave the local integration branch at its last successful commit. The script makes no model calls.

To try it yourself, run `python -m astra team start . shipping` in a trusted Git checkout. Open the three printed directories separately in Codex, Claude Code and Antigravity. Commit in each worktree, then preview with `python -m astra team sync . shipping`. [Follow the local collaboration guide](docs/team.md) · [View the recorded result](docs/team-demo.json)

## Use Astra in a C# repository

- **Explore code.** `plan` returns a bounded context with file paths and line numbers. Pass an `@id` to `show` for the source or to `impact` for callers and tests.
- **Check a change.** `suggest` proposes rules for human review. `check --base` checks the working tree against a commit and flags changes to public declarations, missing or disabled tests, and weakened rules.
- **Order regression tests.** `test-plan` ranks candidate methods within a time budget. Import VSTest TRX timings and per-test Coverlet JSON when available. Keep the full regression run before merging.

### CI

Install Astra in your CI environment, add an `astra.toml` at the analysis root, and fetch a trusted base commit. Run from that root with `BASE_SHA` set in the shell.

```sh
python -m astra check . --base "$BASE_SHA" --html results/review.html --sarif results/review.sarif
```

Gate on the exit code. `0` means no blockers were reported, `1` means a finding, missing rules or incomplete parsing, and `2` means the check could not complete. Findings without a reliable current line stay in the SARIF data. The [repository workflow](.github/workflows/astra.yml) verifies Astra and its examples.

### MCP

In the Astra source directory, run `python -m pip install ".[mcp]"`. Configure your client to launch `astra-mcp` over stdio with the absolute C# project directory as its argument. The server exposes planning, source lookup, test impact and review tools. Clients receive source excerpts. Connect only clients authorized to read the project. [Configuration and revision handling](docs/guide.md#read-only-mcp-server).

## Limits

Tree-sitter can miss or overestimate calls involving extensions, virtual dispatch, generated code or reflection. In a [36-commit replay](research/public_tests.md), 22 commits modified existing test files. The first three recommendations matched at least one such file on **5 of 22** commits by default and **10 of 22** with `--extensions`. That option also expanded the candidate pool from 120 to 1,415 across all 36 commits. A file match says nothing about whether the test would fail.

Optional Roslyn analysis requires Windows and Visual Studio 2022 or Build Tools with Roslyn 4.14. It analyzes a self-contained set of source files with basic framework references. Build and test the real solution in its own environment.

The local SQLite cache contains source-derived data. Use `--no-cache` on analysis commands to avoid persisting an index. The plan budget covers the returned text only.
