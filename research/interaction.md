# Three agents edited three files. Why did the merge fail?

[简体中文](interaction.zh-CN.md) · [Measurements](interaction.json) · [Status performance](status-measurements.json) · [Usage](../docs/team.md) · [Offline replay](replay_interaction.py)

Claude Code, Codex CLI and Antigravity CLI each edited a different file in a disconnected copy of [Astra Change v0.4.0](https://github.com/xingguanglang/astra-change/tree/0dc181e13c32e717c8af4d82db0238a259a2f91f). There were no overlapping paths. Git reported a `ready` preview. An external regression test found that a 250-character note could no longer be saved.

**This was a controlled compatibility experiment.** The coordinator supplied the assignments and repair decision, reviewed actual file changes, committed each proposal and managed preview, testing and integration. Each client read the session over read-only MCP before editing its own worktree. The three processes overlapped for 13.536 seconds. File changes were polled about every 150 milliseconds. These observations establish concurrency in one run and cannot rank model speed.

| Client | Actual change | Tested individually against integration |
| --- | --- | --- |
| Claude Code | Reduced the note limit from 1,000 characters to 256 in `astra/team.py` | Passed |
| Codex | Prefixed nonempty notes with seven characters, `[team] `, on save in `astra/team_cli.py` | Passed |
| Antigravity | Reduced the filename display cap from 200 to 160 in `astra/team_mcp.py` | Passed |

## One regression test across eight combinations

The test creates a temporary Git session, saves a note through the CLI parser and real handler, reads it back and clears it. It checks that all 250 original characters remain and allows an additional label. The test driver was kept outside the repository. Its digest was unchanged across both rounds.

| Version | Outcome |
| --- | --- |
| Previous integration | Passed |
| Individual proposals | All three passed |
| Claude + Antigravity and Codex + Antigravity | Both passed |
| Claude + Codex | Failed. 250 + 7 = 257 exceeded the limit of 256. |
| Full candidate | Failed for the same reason |

`team verify` returned `possible_interaction`. Only the Claude + Codex pair reproduced the failure. The coordinator withheld candidate `9c44ddf` and asked Codex to display the prefix without persisting it. Codex revised its worktree. The baseline, all three individual proposals and the new candidate passed. The coordinator applied the reviewed commit by its full ID and fast-forwarded all workers to `a8724cd`. Repeating the sync returned `unchanged`. The original branch remained at `0dc181e`. The repaired snapshot passed all **193 original tests on Windows with zero skips**. Experiment commits are local to the disposable repository.

This contract covers 250 characters and clearing the note. The experimental 256-character limit still rejects old notes containing 257–1,000 characters. The released product retains its original limit. A real migration would need tests for stored notes, exact boundaries and the intended compatibility range.

## What if a worker removes the test?

A separate **scripted control** combined two discounts that exceeded a shared cap. A third worker removed the test covering the cap. Three checks examined the exact same candidate.

| Method | Observation |
| --- | --- |
| Snapshot-specific test commands, exit codes only | The test count fell from five to four. The result was `passed`. |
| Compare the unittest IDs that started | The result was `suite_changed`, requiring review. |
| Run all five baseline tests from outside the project | The combined discounts breached the cap. The result was `possible_interaction`. |

Matching test names do not guarantee matching assertions. Environment differences and flaky tests can also affect results. Keep independent contract tests for critical interfaces. Verification runs on explicit request. Other Git operations can still bypass it.

## Checks on the tool itself

Research commit [282ae9a](https://github.com/xingguanglang/astra-change/actions/runs/50487863194) passed **212 tests with zero skips** on Windows with Python 3.12.4 locally. This and the 193 tests on the repaired snapshot cover different revisions and should be reported separately. A separate read-only check on the stable app confirmed that each live client returned all three random markers via MCP. The prompts omitted their values. The coordinator cleared the notes afterward.

We compared v0.4.0 with performance commit `8855317` on the same three clean worktrees. After one warmup each, 10 paired queries alternated execution order. The outputs matched for every pair. Git subprocesses fell from 25 to 12 per query. Median elapsed time fell from 1,760 ms to 945 ms. The local measurement covers only the Python `status()` call. It cannot predict end-to-end development time or model latency.

## Finding the editors in a shorter response

Three Git worktrees declared the same 30 files. Only two workers edited the last path in lexical order. The original view listed overlapping paths before individual changes. The research version brings paths with multiple editors to the front and separates actual editors from workers who only announced an edit. Clients must request a smaller `budget` to get a short response.

| Same Git status | v0.4.0 | Research version |
| --- | ---: | ---: |
| Smallest character budget showing the path | 1820 | 256 |
| Smallest budget identifying both writers at every setting through 4000 | 3658 | 256 |
| Response tokens at that budget, o200k_base | 1731 | 137 |
| Response tokens at the default 4000-character budget | 1874 | 1870 |

The old view first identified both writers at 3641 characters but some larger budgets clipped the last line. The research version also fixes a missing truncation warning when the budget fits a line exactly.

We varied the active path and editor pair in the same status to produce 30 × 3 projections with one actively shared path each. At 256 characters, 0/90 projections identified both writers directly before the change and 90/90 did afterward. No model was called. This does not measure comprehension or cover many active paths or very long names. Token counts cover response text only, excluding tool schemas, conversation history and model output.

[Budget data](context-budget.json) · [Experiment](context_budget.py). Run `python -I research/context_budget.py` with the MCP extra installed in a clone of this branch. Token counts require tiktoken and a locally cached o200k_base vocabulary. Otherwise the count fields are null.

## Did the clients identify the right editors?

A separate disposable Git session had three workers declaring 30 files. Two actually edited one shared file with a randomized name. Each client started in a fresh empty directory and was asked to use a single 256-character `team_status` response to identify the exact path and both editors. The prompt omitted the answer. Scoring required all three fields and ignored order, whitespace, backticks and commas.

| Final answer | v0.4.0 | Research build 76d33a7 |
| --- | --- | --- |
| Claude Code | Miss | Match |
| Codex CLI | Miss on repeat | Match |
| Antigravity CLI | Miss | Match |

Both rounds used the same Git state and question, with the stable build first. The initial stable Codex measurement included progress messages, so we repeated that control after the research round to score its final message separately. All seven calls matched the requested budget, response length and expected response digest. The stable payload omitted the target path. This single visibility case cannot estimate long-term accuracy or rank the models. [Sanitized observations](response-study.json)

The code revision [76d33a7](https://github.com/xingguanglang/astra-change/actions/runs/50488610144) passed 215 tests locally on Windows with zero skips.

## Run locally

Use a clone of this research branch that contains the v0.4.0 Git objects. Review the code first. Tests run with your local permissions. Temporary directories do not provide a security sandbox.

```sh
python -I -S research/replay_interaction.py
python -I -S tools/demo_team_verify.py
```

The first command reconstructs verified source files and edits. The second runs the scripted discounts example. Both work without model accounts. Build the research app with `python tools/package_team.py --out results/astra-team-research.pyz`. The stable v0.4.0 app includes coordination and previews. Verification and connection probes are additions on this branch.
