# Astra Change v0.4.0 test report

[简体中文](test-report.zh-CN.md) · [Test counts by module](verification.json) · [CI runs](https://github.com/xingguanglang/astra-change/actions/workflows/astra.yml)

## Release checks

**193 of 193 tests passed** on Windows with Python 3.12.4 in 392.429 seconds. There were no failures, errors or skips. The suite also runs the standalone team archive with site packages disabled and connects to a status-only MCP server over stdio.

The Windows release run covers the CLI, a live MCP stdio connection, Git operations in disposable repositories, the bundled Roslyn helper, evidence import and report generation. [The machine record](verification.json) gives the UTC start time, Python version, elapsed time, source fingerprint and exact pass counts. CI creates a fresh record per operating system. Optional compiler tests can be skipped when the toolchain is absent.

## Live client trial on v0.3.0

[Three concurrent CLI clients](live-trial.md) edited this project in three rounds. All nine measured calls read the session via MCP and changed the target file. The clean merge and the recovered version each passed the 179 tests present in that revision. The version 0.4 suite can replay these diffs offline. Offline replays do not invoke the model clients.

## Can three clients edit one file?

The [concurrency replay](team-demo.json) uses three scripted worker threads and actual Git worktrees. A barrier makes all three workers read the same original file before any writes. They commit only after all have written their changes. No paid model calls were made and the replay did not execute C#.

| Scenario | Observed result |
| --- | --- |
| Each worker edits a different method in `DeliveryFees.cs` | All three appear in the overlap warning. The preview leaves the integration ref untouched. The merge preserves the three values 120, 300 and 25. |
| Each worker proposes a different value on the same line | Git reports a conflict. The last good integration ref and all three proposals remain available. |
| Workers update after a clean merge | All three worktrees fast-forward. The original worktree and its HEAD remain unchanged. |

Additional tests cover a worker ref moving during publication, a checked-out integration branch, binary and delete conflicts, a detached worker, and uncommitted edits. The read-only MCP test compares repository files before and after a status request. Integrating text does not certify behavior. Build and test the combined revision before advancing your main branch.

## Can a clean merge change behavior?

In the [fee example](../benchmarks/pair.json), all four snapshots compile. One branch adds `Fee(int)` and the other adds a preview that uses an integer argument. Together they change the target from `Fee(long)` to `Fee(int)` at `Checkout.cs` line 10. Running the bundled program confirms that preview fees change from 10 to 25 cents while settlement stays at 10.

The [10 scripted branch pairs](../benchmarks/binding_results.json) met their predefined expectations. Compared with ordinary rules, Roslyn identified three additional changed targets and one merge-only compiler error. **Both modes missed a units change** where the signature was stable. The ten expectations include negative controls and known limitations, so this is not a ten-out-of-ten bug detection rate.

The [rewards example](../demo-report/evidence.json) also shows why both checks matter. The two frozen baseline tests missed an authentication bypass in the new endpoint. Three static rules and a new test caught it. Conversely, leaving out the claimed marker passed static checks and failed the original test. The corrected version passed all six current tests and both frozen tests. The concurrency case runs 20 rounds in one process.

## Which tests should run first?

Each test method has identical assumed cost. The score counts variants for which the selected methods include at least one failing test. Lists were frozen before executing the variants.

| Variants | First tests | Static | Static plus previously visited lines | All six |
| --- | ---: | ---: | ---: | ---: |
| [Nine original edits](../benchmarks/observed_selection.json) | 1 | 1/9 | 6/9 | 8/9 |
| Same edits | 2 | 4/9 | 6/9 | 8/9 |
| Same edits | 3 | 6/9 | 7/9 | 8/9 |
| [Eight previously unused comparisons](../benchmarks/holdout.json) | 1 | 6/8 | 8/8 | 8/8 |

The first study reused examples that motivated the ranking change. The eight additional edits are from the same fixture. Six fail every test, so a uniformly random first method would detect 7.67 of eight on average. The full suite still misses the zero-ID mutation in the original group. These runs do not measure CI time saved.

## Historical replay and scale

- [Retrieval](../benchmarks/summary.json) used 36 commit titles across GuardClauses, Humanizer and FluentValidation. Top-five files contained a changed file in 24 cases versus 23 for keyword retrieval. Under 4,000 characters, the displayed original lines intersected an edited line in 14 cases versus 12. There were 24 incompletely parsed file versions out of 11,951, all from two repeatedly encountered Humanizer files. No third-party code was executed.
- [Default test graph](../research/public_tests.json) and [extension candidates](../research/extension_tests.json) used the parent tests. For the 22 commits that modified existing tests, the top three recommended methods matched an edited test file in 5 and 10 cases respectively. The candidate total grew from 120 to 1,415 across 36 commits. Extra matches all came from GuardClauses. File overlap is a proxy, not a failure label.
- [Index benchmark](../benchmarks/scale.json) used 2,000 synthetic files and 17,200 lines. One edit reparsed one file and reused 1,999. That index update took 108.146 ms via SQLite and 13.618 ms with the previous in-memory snapshot. Each edit was timed once. Reading files, rebuilding the graph, CI startup and model calls are outside those two timings.
- [Context size](../demo-report/evidence.json) was 1,062 o200k_base tokens versus 1,686 for all source in the baseline rewards example. Follow-up reads, message framing, model output and retries are excluded.

## Reproduce

Use Python 3.12 and Git. The full semantic and behavior runs below use Windows with the .NET Framework compiler and Visual Studio 2022 Roslyn 4.14. Installing dependencies, the first tokenizer call and fetching pinned history can require network access.

```sh
python -m pip install ".[tokens,mcp]"
python tools/run_checks.py
python tools/demo_team.py
python tools/demo_pair.py --run-tests
python demo.py --tokens --run-tests
python benchmarks/binding_replay.py
python benchmarks/observed_selection.py
python benchmarks/holdout.py
python benchmarks/scale.py
python benchmarks/public_replay.py --fetch
python research/public_tests.py
python research/public_tests.py --extensions
```

[Project overview](../README.md) · [Parallel workflow](team.md)
