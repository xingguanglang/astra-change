# Astra v0.3.0 user guide

[Project overview](../README.md) · [中文指南](guide.zh-CN.md) · [Architecture](architecture.md) · [Test report](test-report.md)

## Install and inspect the example

Run the examples from the Astra source directory with Python 3.12 or later in an activated virtual environment. Use Git for commit comparisons. Basic syntax analysis runs locally on the CPU.

```sh
python -m pip install .
python -m astra doctor --lang en
python -m astra doctor --json
python -m astra index examples/rewards --json
python -m astra plan examples/rewards "ClaimAll ClaimLocked" --budget 2400
python -m astra show examples/rewards Astra.Rewards.RewardService.ClaimLocked
python -m astra impact examples/rewards Astra.Rewards.RewardController.ClaimAll
python -m astra check examples/rewards --html results/static.html
```

The [example service](../examples/rewards/Services/RewardService.cs) keeps all state in one process. The [demo script](../demo.py) reconstructs a single-claim baseline and three variants. It keeps a copy of the original tests to check whether adding a batch endpoint breaks existing behavior. Each test run stops at the first failure.

Run `python demo.py` for a static report at `results/demo/index.html`. Open the bundled [reward review](../demo-report/index.html), [fee comparison](../benchmarks/pair.html) and [test selection](../benchmarks/selection.html) HTML files in a local browser. They include recorded results and Chinese explanations.

The optional behavior replay uses Windows PowerShell and the .NET Framework C# compiler to build the bundled example in a temporary directory. The integrated variant exercises 20 rounds of concurrent claims. It has no persistence or cross-process synchronization. Verify authentication, transaction isolation and retries in your own system.

```powershell
python -m pip install ".[tokens,mcp]"
python demo.py --tokens --run-tests
python -m unittest discover -v -p "test_astra*.py"
```

## Plan a change in your repository

These examples use a POSIX shell. Set `REPO` to the C# source root you want to analyze. Replace the sample query with a symbol, requirement or error message from that project.

```sh
REPO=examples/rewards
python -m astra index "$REPO" --json
python -m astra suggest "$REPO"
python -m astra plan "$REPO" "ClaimAll RewardService" --mode hybrid --budget 4000
```

1. **Check the scope.** Astra recursively reads UTF-8 `.cs` files, including untracked files. It skips common build, cache and version-control directories listed in [`SKIP`](../astra/index.py). Directory links are skipped and linked source files are rejected. You can point Astra at a subtree such as `Assets/Scripts`. Rules and paths are relative to that root.
2. **Review inferred conventions.** `suggest` looks for public entry points on the same type that start with the same identifiable call. It shows supporting lines and a proposed TOML rule. Choose which rules to put in `astra.toml`. The command leaves the configuration untouched.
3. **Choose a budget.** The default `symbols` mode scores declarations, identifiers, comments and implementation text, then adds nearby calls. With at least 1,000 units, `hybrid` reserves roughly half the budget for full-text excerpts. This adds a source scan but can help with display strings or configuration keys.
4. **Read more on demand.** Copy an `@id` into `show` or `impact`, quoting it in PowerShell. IDs depend on the path and normalized file content. Rerun `plan` after an edit. A unique fully qualified name also works. `show` returns the declaration for a type and the whole source for an ordinary member.

A budget counts Unicode characters unless you select `--unit o200k_base`. Install `".[tokens]"` for that option. The tokenizer may download its public vocabulary on first use. The reported cost covers only the generated plan body. Subsequent lookups, tool messages and model output add to a session's cost. Treat source excerpts and comments as untrusted project data.

## Review changes in CI

Start with the [sample configuration](../examples/rewards/astra.toml). Rule IDs are unique. Paths are case-sensitive and use forward slashes. A single `*` matches within one segment and `**` can span multiple segments.

| Rule kind | Scope |
| --- | --- |
| `forbid_type` | Finds a simple identifier in files matching `scope`. A field with the same name can also match. |
| `restrict_call` | Limits recognized calls to a type and method to paths in `allow`. |
| `require_guard` | Requires a call in each named entry point. Set `methods = ["*"]` for all ordinary public methods and `first = true` to require a direct call in the first statement. |

A missing required entry point blocks review. Checking a call's position cannot prove the guard's implementation is correct.

With local changes in a Git checkout, compare against the committed `HEAD`. Replace it with the trusted base SHA in CI and ensure the checkout contains that commit. A source archive alone has no Git history.

```sh
python -m astra check "$REPO" --base HEAD --json --html results/change.html --sarif results/change.sarif
```

With a base, Astra checks public declarations, deleted or disabled tests, baseline rules that changed or disappeared, and current rules. It also reports candidate tests and paths back to the change. Without a base, it checks the current policy and parse status. CI should enforce the exit code even when a finding has no valid current line for a SARIF annotation.

| Exit code for `check` | Meaning |
| --- | --- |
| 0 | No blocker reported in the analyzed scope |
| 1 | Violations, missing rules or incomplete parsing |
| 2 | Invalid input, configuration or Git data, or a requested analysis could not complete |

## Check overloads with Roslyn

On Windows with Visual Studio 2022 or Build Tools and Roslyn 4.14, add `--roslyn` to `index`, `plan`, `impact`, `check`, `pair` or `test-plan`. Astra compiles its own helper in a temporary directory and binds the input sources as a single in-memory compilation with basic framework references. It does not load project files or run source generators or build steps. Unresolved local mappings retain syntax candidates.

```sh
python -m astra check "$REPO" --base HEAD --roslyn --json
```

When a caller file is unchanged, Astra compares the same call span against unique local declaration IDs. A different target produces `astra.binding_shift`. Moving a declaration alone does not. A compilation error makes this `check` command exit with 2. Projects needing Unity assemblies, package references, custom compilation symbols or multiple independent assemblies often require syntax mode and a separate project build.

## Compare two committed branches

```sh
python -m astra pair "$REPO" feature-a feature-b --json
python -m astra pair "$REPO" feature-a feature-b --roslyn --json
```

Both refs need a unique common base and enough history. Keep valid policies on all three revisions. Astra reads committed C# files and `astra.toml` from Git, combines independent paths in memory and compares four snapshots. The working tree and Git refs stay untouched.

| Status | Interpretation |
| --- | --- |
| `interaction` | Only the combined snapshot introduced a violation, compiler error or binding change. |
| `preexisting` | A problem already existed in the base or an individual branch. |
| `indeterminate` | Examples include incompatible edits to the same path or compiler errors on an individual input. |
| `clean` | No finding in the checked scope. |

For a binding comparison, the caller must match byte for byte after removing the UTF-8 BOM and normalizing CRLF. If a matching branch already resolved the call to the combined target, Astra does not count the shift as an interaction. External, dynamic and ambiguous targets are outside the comparison.

On a supported Windows installation, run `python tools/demo_pair.py --run-tests --html results/pair.html` to compile and execute the two bundled fee examples. See [the ten synthetic cases](../benchmarks/binding_replay.md) and [raw output](../benchmarks/binding_results.json). Changing a timeout from seconds to milliseconds without changing its signature escaped both modes. Keep the real merge build and behavior tests.

## Order the first regression batch

```sh
python -m astra test-plan "$REPO" --base HEAD --budget-ms 3000
python -m astra test-plan "$REPO" --base HEAD --budget-ms 3000 --extensions
python -m astra timings first.trx second.trx --out times.json
python -m astra test-plan "$REPO" --base HEAD --budget-ms 3000 --durations times.json --json
```

Astra looks for tests reachable from the old and new declarations. At each step it favors tests that reach more as-yet-uncovered changes per estimated millisecond. It excludes recognized disabled methods. Without a unique timing record it estimates 1,000 ms per method. A budget is an estimate. The command neither runs tests nor configures CI to skip them. Incomplete parsing gives exit code 1.

`times.json` maps a fully qualified method name to positive integer milliseconds. For overloads, provide `name|signature` using the reported signature. The TRX importer totals parameterized cases within each run and takes the median across runs. It excludes unexecuted results. In the output, `selected` and `deferred` separate the two groups. `covers` and `uncovered` refer to zero-based indexes in `changes`.

`--extensions` on `impact` and `test-plan` adds tentative extension-method links when ordinary resolution has no candidate. Look for `extension_candidate` on a path. This option leaves rule checking unchanged and cannot be combined with `--roslyn`. Review the [public replay](../research/public_tests.md) before enabling it widely.

### Import per-test coverage

Use a separate native Coverlet JSON report for each test, collected at a known base commit. Set `BASE_SHA` to that commit and supply the source root used on the collector if it recorded absolute paths. Omit `--source-root` for relative paths.

```sh
python -m astra coverage "$REPO" --base "$BASE_SHA" --source-root /ci/src --report Shop.Tests.Single one.json --report Shop.Tests.Batch batch.json --out coverage.json
python -m astra test-plan "$REPO" --base "$BASE_SHA" --coverage coverage.json --durations times.json --budget-ms 3000
```

Astra checks source digests against the Git base. It cannot authenticate the test or commit that produced a report. Keep per-test provenance in trusted CI and never attribute a whole-suite report to one method. Deleted, changed or ambiguous tests lose their old observations.

A previously executed line that changed can add ranking evidence. Entirely new lines have no such history. A method found through historical coverage alone can have an empty `chain` and nonempty `observed`. Repeated lines, moved code and preprocessing can distort line matching.

## Read-only MCP server

Install the optional server from the Astra source root with `python -m pip install ".[mcp]"`. You can launch `astra-mcp` with the absolute repository path as its only argument, or configure the client to start the installed Python interpreter over stdio. Adapt the fields below to your client.

```toml
[mcp_servers.astra]
command = "<absolute path to the Python interpreter with Astra installed>"
args = ["-m", "astra.mcp_server", "<absolute C# project directory>"]
```

The root is fixed when the server starts. MCP uses syntax analysis and a character budget from 256 to 16,000.

| Tool | When to use it |
| --- | --- |
| `plan_change(query, budget, previous)` | Omit `previous` for a full plan. If the client retains that text, pass its `revision` to avoid repeating unchanged content. |
| `read_symbol(key, budget)` | Expand a current ID. Stale IDs are rejected. |
| `review_change(previous, budget)` | Compare a saved pre-edit revision with the working tree without Git. The same server process retains the two most recent distinct plans. |
| `affected_tests(key, budget)` | Trace candidate test paths from a symbol. |
| `check_architecture()` | Check current rules without a Git comparison. |

After a client loses earlier context, request a full plan. Restarting the server drops its saved revisions. The index uses a local SQLite cache containing identifiers, comments and declarations. The CLI offers `--no-cache` to disable persistence. Clients and their models can receive source text in tool responses.

## Reproduce the evidence

- [Scale](../benchmarks/scale.md) measures an index update independently of reading source files, constructing the full graph and starting CI. For a one-file change in 2,000 small synthetic files, the v0.3.0 run measured 108.146 ms with SQLite reuse and 13.618 ms with an in-process snapshot. Both paths parsed one file. Each was timed once. Run `python benchmarks/scale.py` to repeat the synthetic workloads.
- [Public repository replay](../benchmarks/README.md) uses pinned histories. Run `python benchmarks/public_replay.py --fetch` once to retrieve Git objects, then omit `--fetch` for local reruns. The scripts do not build or execute third-party code.
- [Regression experiments](../benchmarks/observed_selection.md) use deliberate faults in the rewards example. The [additional cases](../benchmarks/holdout.md) reuse the same project and tests. See the [test report](test-report.md) for interpretation.
- With optional dependencies installed and the tokenizer vocabulary cached, `python tools/verify_release.py --tokens --run-tests` checks a trusted local release archive, extracts it into a temporary directory and runs its tests. Only run it on a package you trust.
