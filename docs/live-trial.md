# Three coding clients editing Astra at the same time

[简体中文](live-trial.zh-CN.md) · [Recorded diffs and timings](live-trial.json) · [Setup guide](team.md)

We ran **Claude Code, Codex CLI and Antigravity CLI** against an isolated copy of [Astra Change v0.3.0](https://github.com/xingguanglang/astra-change/tree/46b232d8d556dcf870811f5f5b79594234112e77) on one Windows host. All nine invocations in the three measured rounds received a successful read-only MCP reply containing the three workers and their shared path, then edited `astra/team_cli.py` on disk. The three processes ran concurrently in every round. The clients worked on separate copies in linked Git worktrees, with different write times.

| Round | Time with all three processes running | Outcome |
| --- | ---: | --- |
| Separate changes in one file | 16.626 s | All changes merged. All three workers fast-forwarded. A second sync was a no-op. |
| Competing edits to line 37 | 14.809 s | Preview and apply both reported a conflict. Integration stayed at the previous commit. |
| Agreed follow-up edits | 15.417 s | Three additional commits merged and all workers converged. All original proposals were still reachable. |

## What changed

- **Claude Code** added a bilingual explanation of the difference between previewing and applying a sync. **Codex** summarized worker, pending edit and overlap counts in the human-readable view. **Antigravity** added a message when a human stops watching and kept JSON mode silent.
- In the next round, the coordinator asked Codex, Claude and Antigravity to change the same polling default from 4 seconds to 2, 5 and 10 respectively. All three changed exactly one line. Git reported a conflict while integrating the first two incompatible proposals. The overlap status listed all three editors. The reported lines 37, 39 and 41 are **marker positions in a trial merge**, not three independent source conflicts.
- The coordinator selected 3 seconds for the recovery experiment. All three clients revised their proposals. No proposal was discarded or force-pushed. The shipping default remains 4 seconds.

| Seconds from launch to first observed write | Claude Code | Codex | Antigravity |
| --- | ---: | ---: | ---: |
| Separate changes | 13.593 | 19.131 | 42.430 |
| Competing changes | 12.290 | 16.669 | 27.378 |
| Recovery | 12.839 | 17.376 | 36.734 |

The first integrated version passed all **179 tests** from the original release, plus five additional assertions covering help, text and JSON output, and interruption in both modes. The recovered version also passed the original **179 tests**. The original checkout stayed clean and at its initial commit. None of the experimental branches was pushed.

## Method and limitations

The coordinator launched three CLI processes from a barrier, provided scoped worktree paths and task notes, checked the actual Git diffs and recorded the commits. The coordinator also ran preview, apply, pull and validation. Each worker read status through a separate stdio server restricted to its own session. A local relay recorded successful `team_status` replies, including whether each contained all three worker names and the intended path. The MCP server cannot commit or modify files. Local client sessions and account data are excluded from the published evidence.

The initial pilot detected an important failure. Codex exited successfully without editing when local file access could not be approved. An incompatible pair of flags in a retry then produced an argument error. The working invocation used the CLI's workspace-write automatic review profile and supplied the public file in the prompt. We then repeated the experiment from a fresh copy, without retries. Every measured invocation was checked against its file hash, status, diff, commit and successful MCP response.

The start timestamps are sampled immediately before process creation. First writes are observed by polling the file every 150 ms. These single runs include different prompts and client settings. They cannot rank model speeds or estimate failure rates. Clients can see saved paths and notes, not unsaved text buffers. Independent clones or separate machines do not share the session.

## Reproduce

Use the [recorded input](live-trial.json) to replay the edits offline with Python 3.12 and Git. The replay does not launch AI clients or execute the recorded source.

```sh
python tools/replay_clients.py
```

For a new live run, follow the [client setup guide](team.md) on a trusted disposable clone. Use three authenticated clients and a different worktree for each. Require a successful status response, check actual edits before committing, and preview every merge. A fresh live experiment consumes client quota and may produce different edits.
