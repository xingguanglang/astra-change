# How Astra reviews a change

[Overview](../README.md) · [User guide](guide.md) · [Test report](test-report.md) · [简体中文](architecture.zh-CN.md)

Astra builds one graph per source snapshot. The planner uses it to find relevant code. Review compares snapshots for blocking findings. Test planning uses the same difference to propose an execution order. These outputs answer different questions. A path to a test says nothing about which assertions will fail.

```mermaid
flowchart TD
    W["Working tree or Git objects"] --> S["C# snapshot"]
    W --> P["astra.toml"]
    S --> G["Declaration and call graph"]
    S --> R["Optional Roslyn bindings"]
    R --> G
    G --> M["MCP plan and revision"]
    P --> M
    G --> C["Review findings"]
    P --> C
    M --> C
    G --> Q["Test queue"]
    H["Old line hits and timings"] --> Q
```

## Shared representation

[index.py](../astra/index.py) reads supported `.cs` files, removes a UTF-8 BOM and normalizes CRLF to LF. It hashes the normalized text of every file. [csharp.py](../astra/csharp.py) extracts declarations, attributes, references and calls with Tree-sitter. [graph.py](../astra/graph.py) builds forward and reverse edges. A symbol key depends on the relative path, file digest and declaration index. An unrelated edit in the same file can invalidate the key.

The default graph matches receiver hints, names and argument counts. Overloads may produce multiple edges. Reflection and runtime dispatch may hide edges. Roslyn can refine uniquely matched sites on a private copy of the syntax data. Unresolved calls can still have syntax candidates.

## 1. Plan and review over MCP

[mcp_server.py](../astra/mcp_server.py) fixes the root at launch. Every snapshot request reloads the policy and rehashes source bytes. [planner.py](../astra/planner.py) ranks query matches, then fits declarations, neighboring calls, rules and tests into a character budget. A short plan can omit rules. [cli.review](../astra/cli.py) evaluates the parsed policy independently of that budget.

`plan_change` binds its `revision` to source hashes, parsed rules, query, budget and rendered evidence. The server retains the two most recent distinct plans' graphs and policies in memory. `review_change` reads a fresh snapshot, compares it with the retained pair and can reuse the same baseline repeatedly. After eviction or restart, plan again. A new plan captures the workspace as it exists then. It cannot recover earlier edits.

Review flags missing rules, parse failures, lost public declarations and removed or disabled tests. Editing or dropping an existing rule triggers review under the old rule too. Inferred [conventions](../astra/conventions.py) are advisory until adopted.

## 2. Compare two branches

[pair.py](../astra/pair.py) requires a unique merge base and rejects shallow history. It reads three committed trees and combines tracked C# and root policy changes in memory. Identical edits agree. Different edits to the same path, including deletion versus modification, prevent a combined review. No merge commit or checkout is created.

With `--roslyn`, [compiler.py](../astra/compiler.py) compiles the bundled [helper](../astra/roslyn/Bindings.cs) using Windows Roslyn 4.14. The helper reads source text over stdin using a limited framework reference set. It never loads the target project or runs its code. A binding shift requires an unchanged caller file, an identical UTF-8 span and a unique target identity in every comparable view. The combined target must differ from all matching branches.

| Pair result | Interpretation |
| --- | --- |
| `indeterminate` | Conflicting paths or compiler errors in the base or either branch prevent attribution. |
| `preexisting` | The base or an individual branch already has a blocking finding. |
| `interaction` | Only the combined view has findings, possibly a compilation error or changed binding. |
| `clean` | The enabled checks found no issue in the supported inputs. |

## 3. Rank tests with historical evidence

`impact` walks both graphs so that a deleted edge can still lead to a surviving test. [observed.py](../astra/observed.py) requires the complete baseline hash map and valid line numbers. It skips ambiguous or changed tests. A deleted or replaced line seen in a previous run can add a candidate with an empty call chain. Insertions have no old line. CI must associate each [Coverlet report](../astra/coverlet.py) with one isolated test and the correct baseline.

[prioritize.py](../astra/prioritize.py) filters disabled methods, then repeatedly selects by newly reached declarations plus newly observed old lines per estimated millisecond. [TRX timings](../astra/timings.py) use median per-run method totals. Missing or ambiguous costs default to 1,000 ms. Deferred tests and static gaps remain visible. The queue does not execute tests. Keep full regression in CI.

## Retention and trust

The local SQLite cache persists compressed syntax data, including identifiers and documentation, after the server exits. Treat it as source-derived data. Supported CLI commands accept `--no-cache` for an in-memory index. This leaves existing cache files intact. MCP clients may retain replies containing source excerpts. Treat repository text as untrusted input.

## Add a rule

To keep a domain layer independent of the API, try this rule in a copy of the [rewards policy](../examples/rewards/astra.toml).

```toml
[[rules]]
id = "domain-boundary"
kind = "forbid_type"
scope = "Domain/**"
type = "RewardController"
```

Add a matching reference under `Domain/` and an allowed one outside it in [policy tests](../test_astra_policy.py). Run `python -m unittest -v test_astra_policy`. For a new rule kind, update `_REQUIRED`, `parse_policy` and `_violations` in [policy.py](../astra/policy.py), plus `_rule_text` in the planner. Check that malformed configuration fails and the finding points to the expected source line.
