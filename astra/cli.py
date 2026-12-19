"""Command line and CI entry points. Never executes the analyzed project's code."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

from .graph import Graph, impact, lost_tests, public_losses, qualified
from . import __version__
from .storage import write_output
from .policy import check, load_policy, parse_policy


def read_policy(root):
    path = root / "astra.toml"
    if path.is_symlink() or path.is_junction():
        raise ValueError("astra.toml 必须是项目中的普通文件。")
    return load_policy(root)


def review(graph, policy, before=None, previous_policy=None, base=None):
    rules = policy.get("rules", [])
    violations = check(graph.snap.files, policy)
    delta = None
    if before is not None:
        from .conventions import infer
        delta = impact(before, graph)
        violations.extend(public_losses(before, graph))
        violations.extend(lost_tests(before, graph))
        for path in before.stats()["errors"]:
            violations.append(dict(rule="astra.base_parse_error", path=path, line=1,
                                   message="基线解析失败，无法排除已删除的公开声明。"))
        # A PR cannot make violations disappear just by editing astra.toml.
        old_rules = (previous_policy or {}).get("rules", [])
        for suggestion in infer(before):
            rule = suggestion["rule"]
            if any(r.get("kind") == "require_guard" and
                   r["type"] in (rule["type"], rule["type"].split(".")[-1]) and
                   r.get("guard") in (rule["guard"], rule["guard"].split(".")[-1]) and
                   r["methods"] == ["*"] and r.get("first") for r in rules):
                continue
            issues = check(graph.snap.files, {"rules": [rule]})
            for issue in issues:
                if issue["rule"] == rule["id"]:
                    reason = (f"旧版本中的共同调用习惯可能被打破（未采纳的建议，不阻断）。"
                              f"{issue['path']}:{issue['line']} {issue['message']}")
                    delta["reasons"].append(reason)
        if old_rules:
            new_rules = {r["id"]: r for r in rules}
            changed = [r for r in old_rules if new_rules.get(r["id"]) != r]
            if changed:
                violations.append(dict(rule="astra.policy_changed", path="astra.toml", line=1,
                                       message="基线规则被修改或移除，需独立复核。"
                                               + ", ".join(r["id"] for r in changed)))
                for issue in check(graph.snap.files, {"rules": changed}):
                    if issue not in violations:
                        violations.append(issue)
    return dict(base=base, stats=graph.stats(), rules=len(rules),
                violations=violations, impact=delta)


def display_check(result):
    rows = result["violations"]
    label = "BLOCK" if rows else "PASS"
    print(f"{label} · {result['rules']} 条规则，{len(rows)} 项阻断，仅含静态检查")
    for row in rows:
        print(f"  {row['path']}:{row['line']}  [{row['rule']}] {row['message']}")
    if (delta := result.get("impact")) is not None:
        print(f"基线 {result['base']} · {len(delta['files'])} 个改动文件，"
              f"{len(delta['changes'])} 个声明变化，{delta['affected']} 个受影响的当前符号")
        for t in delta["tests"]:
            print("  建议复测 " + " → ".join(t["chain"]))
        for reason in delta["reasons"]:
            print("  " + reason)


def json_from_file(path, label, limit):
    if path is None:
        return None
    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise ValueError(f"{label}必须是普通 JSON 文件。")

    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError(f"{label}中有重复键。")
        return obj

    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"{label}超过 {limit // 1_000_000} MB。")
    try:
        data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    except RecursionError as exc:
        raise ValueError(f"{label}嵌套过深。") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label}应为 JSON 对象。")
    return data


def durations_from_file(path):
    return json_from_file(path, "耗时数据", 2_000_000)


def coverage_from_files(repo, args):
    """The caller names every report and the baseline explicitly. Never follow paths in JSON."""
    from .index import build, git_snapshot
    from .coverlet import from_coverlet
    from .observed import import_observations
    sha, _, files = git_snapshot(repo, args.base)
    graph = Graph(build(files))
    reports, identities = {}, set()
    remaining = 128_000_000
    for name, raw in args.report:
        path = Path(raw)
        info = path.stat()
        ident = info.st_dev, info.st_ino
        if name in reports or ident in identities:
            raise ValueError("测试名称或报告文件重复，请提供独立采集的逐测试记录。")
        identities.add(ident)
        remaining -= info.st_size
        if remaining < 0:
            raise ValueError("输入报告总计超过 128 MB。")
        if args.out and args.out.resolve() == path.resolve():
            raise ValueError("输出文件不能覆盖输入报告。")
        reports[name] = json_from_file(path, "Coverlet 报告", 32_000_000)
    data = from_coverlet(graph.snap.hashes, reports, source_root=args.source_root)
    _, unmatched = import_observations(graph, graph, {"files":[]}, data, {})
    if unmatched:
        raise ValueError(f"{unmatched} 个测试无法与基线唯一匹配。请复核名称或指定重载签名。")
    output = json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n"
    if len(output.encode()) > 32_000_000:
        raise ValueError("合并后覆盖记录超过 32 MB。")
    if args.out:
        write_output(args.out, ".json", output)
    else:
        sys.stdout.write(output)
    print(f"已关联 {len(reports)} 份报告和基线 {sha}。采集来源需要由 CI 独立确认。", file=sys.stderr)


def display_queue(result):
    print(f"首批建议 {len(result['selected'])}/{result['candidates']} 个测试，"
          f"预计 {result['used_ms']}/{result['budget_ms']} ms。"
          f"静态关联 {result['covered_changes']}/{result['total_changes']} 项生产代码变更。")
    for i, item in enumerate(result["selected"], 1):
        cost = str(item["duration_ms"]) + " ms" + ("（估算）" if item["estimated"] else "")
        print(f"  {i}. {item['name']} · {cost} · {item['path']}:{item['line']}")
        if item["chain"]:
            via = "扩展方法候选 · " if item.get("extension_candidate") else ""
            print("     " + via + " → ".join(item["chain"]))
        if item["observed"]:
            examples = [f"{x['path']}:{x['line']}" for x in item["observed"][:3]]
            print(f"     历史实测命中 {len(item['observed'])} 个改动前的行，含 " + ", ".join(examples))
    for reason in result["reasons"]:
        print("  " + reason)
    print("仅建议测试顺序，未执行测试。合并前仍需全量回归。")


def arguments():
    from .team_cli import add_command
    parser = argparse.ArgumentParser(prog="astra", description="本地 C# 变更规划和规则检查")
    parser.add_argument("--version", action="version", version="astra " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)
    add_command(sub)
    doctor = sub.add_parser("doctor", help="Check the local environment / 检查本机环境")
    doctor.add_argument("--json", action="store_true", help="Print JSON")
    doctor.add_argument("--lang", choices=("en", "zh"), default="en")
    idx = sub.add_parser("index", help="建立或刷新本机语法索引")
    suggest = sub.add_parser("suggest", help="从已有入口推断供复核的规则草案")
    pack = sub.add_parser("plan", help="按任务挑选旧实现、依赖和回归测试")
    show = sub.add_parser("show", help="根据版本化标识读取一个符号")
    trace = sub.add_parser("impact", help="从一个符号反向寻找关联测试")
    gate = sub.add_parser("check", help="检查规则及可选的 Git 基线")
    pair = sub.add_parser("pair", help="在内存中检查两个已提交分支的独立文件改动")
    queue = sub.add_parser("test-plan", help="按变更关联和耗时预算建议第一批回归测试")
    timings = sub.add_parser("timings", help="从 VSTest TRX 历史记录汇总测试耗时")
    timings.add_argument("files", type=Path, nargs="+", help="一个或多个历史 .trx 结果")
    timings.add_argument("--out", type=Path, help="输出 JSON 文件，省略时写到标准输出")
    coverage = sub.add_parser("coverage", help="从按测试分别采集的 Coverlet 原生 JSON 导入旧版行号")
    coverage.add_argument("repo", type=Path)
    coverage.add_argument("--base", required=True, help="采集报告时的 Git 提交")
    coverage.add_argument("--source-root", default="", help="报告中源码绝对路径的共同项目根目录")
    coverage.add_argument("--report", nargs=2, action="append", required=True,
                          metavar=("TEST", "FILE"), help="测试方法完整名和独立 JSON 报告，可重复")
    coverage.add_argument("--out", type=Path, help="输出 JSON 文件，省略时写到标准输出")
    for cmd in (idx, suggest, pack, show, trace, gate, pair, queue):
        cmd.add_argument("repo", type=Path)
        cmd.add_argument("--no-cache", action="store_true", help="不持久化分析结果")
    pair.add_argument("left")
    pair.add_argument("right")
    for cmd in (idx, suggest, trace, gate, pair, queue):
        cmd.add_argument("--json", action="store_true", help="以 JSON 输出")
    for cmd in (idx, pack, trace, gate, pair, queue):
        group = cmd.add_mutually_exclusive_group()
        group.add_argument("--roslyn", action="store_true",
                           help="用本机 VS 2022 编译器确认调用目标，仅支持独立的 C# 源码集")
        if cmd in (trace, queue):
            group.add_argument("--extensions", action="store_true",
                               help="补充按接收者类型和参数数量推断的扩展方法候选，可能误报")
    pack.add_argument("query", help="需求、错误或符号名")
    pack.add_argument("--budget", type=int, default=4000)
    pack.add_argument("--unit", choices=("chars", "o200k_base"), default="chars")
    pack.add_argument("--mode", choices=("symbols", "hybrid"), default="symbols",
                      help="hybrid 预留一半预算给全文关键词片段")
    pack.add_argument("-k", type=int, default=5)
    for cmd in (show, trace):
        cmd.add_argument("key", help="plan 返回的 @ 标识，或唯一的完整名称")
    gate.add_argument("--base", help="比较已提交的基线与当前工作树，如 HEAD 或提交哈希")
    gate.add_argument("--html", type=Path, help="写入独立 HTML 审查报告")
    gate.add_argument("--sarif", type=Path, help="写入 SARIF 格式的检查结果")
    queue.add_argument("--base", default="HEAD", help="作为对照的 Git 提交，默认 HEAD")
    queue.add_argument("--budget-ms", type=int, required=True, help="首批测试的预计耗时上限")
    queue.add_argument("--durations", type=Path, help="耗时 JSON，测试完整名映射到正整数毫秒数")
    queue.add_argument("--coverage", type=Path, help="与旧版 C# 文件摘要匹配的逐测试行命中 JSON")
    return parser.parse_args()


def resolve(graph, key):
    if key.removeprefix("@") in graph.nodes:
        return key.removeprefix("@")
    matches = [k for k, s in graph.nodes.items() if qualified(s) == key]
    if not matches:
        raise ValueError("标识已过期或符号不存在。请重新执行 plan。")
    if len(matches) > 1:
        details = [f"@{k} {graph.nodes[k]['signature']}" for k in matches]
        raise ValueError("存在同名声明，请使用精确标识。\n" + "\n".join(details))
    return matches[0]


def dump(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def make_graph(files, cache, use_compiler, previous=None, *, extensions=False):
    from .index import build
    snapshot = build(files, cache, previous=previous)
    if not use_compiler:
        return Graph(snapshot, extensions=extensions)
    from .compiler import analyze
    graph = Graph(snapshot, binding=analyze(snapshot.sources))
    stats = graph.compiler
    print(f"Roslyn 匹配 {stats['matched']}/{stats['local']} 个本地调用，"
          f"其余保留语法候选。外部绑定 {stats['external']}。", file=sys.stderr)
    return graph


def run(args):
    if args.command == "team":
        from .team_cli import run_team
        return run_team(args)
    if args.command == "doctor":
        from .doctor import collect, render, success
        data = collect()
        if args.json:
            dump(data)
        else:
            print(render(data, args.lang))
        return 0 if success(data) else 1
    if args.command == "timings":
        from .timings import from_trx
        data = from_trx(args.files)
        if args.out:
            raw = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
            if len(raw.encode()) > 2_000_000:
                raise ValueError("耗时数据超过 2 MB。请缩小记录范围。")
            write_output(args.out, ".json", raw)
            print(f"已记录 {len(data)} 个测试方法的历史耗时。", file=sys.stderr)
        else:
            dump(data)
        return 0
    from .index import cache_path, checked_root, git_snapshot, working_sources
    root = checked_root(args.repo)
    if args.command == "coverage":
        coverage_from_files(root, args)
        return 0
    cache = None if args.no_cache else cache_path(root)
    if args.command == "pair":
        from .pair import audit
        result = audit(root, args.left, args.right, cache, use_compiler=args.roslyn)
        status = result["status"]
        if args.json:
            dump(result)
        else:
            print(f"共同基线 {result['base']}。仅检查 C# 和 astra.toml，未运行测试。")
            print({"clean": "检查范围内未发现静态违规。",
                   "interaction": "两个分支各自通过，组合后出现需要复核的变化。",
                   "preexisting": "基线或单个分支已有问题，不能归因为组合冲突。",
                   "indeterminate": "无法完成组合检查，需取得真实合并版本后复核。"}[status])
            for path in result["overlaps"]:
                print(f"双方修改 {path}")
            if args.roslyn:
                print(f"Roslyn 完成 {result['compiler']['compared_sites']} 处本地调用对照，"
                      "外部、未绑定及无法唯一标识的调用不在对照范围。")
            for version, issues in result["findings"].items():
                for issue in issues:
                    print(f"  {version} · {issue['path']}:{issue['line']} "
                          f"[{issue['rule']}] {issue['message']}")
        return 0 if status == "clean" else (2 if status == "indeterminate" else 1)
    extensions = getattr(args, "extensions", False)
    graph = make_graph(working_sources(root), cache, getattr(args, "roslyn", False),
                       extensions=extensions)
    if extensions:
        print(f"当前版本额外推断 {len(graph.extension_edges)} 条扩展调用关系。"
              "未验证命名空间可见性、继承和重载决议。", file=sys.stderr)
    if args.command == "suggest":
        from .conventions import infer, render_toml
        if graph.stats()["errors"]:
            raise ValueError("无法完整解析仓库。请先通过 index 检查失败的文件。")
        suggestions = infer(graph)
        if args.json:
            dump(suggestions)
        else:
            print(render_toml(suggestions))
        return 0
    if args.command == "index":
        stats = graph.stats()
        if args.json:
            dump(stats)
        else:
            print(f"{stats['files']} 份 C#，重新解析 {stats['parsed']}，复用 {stats['cached']}。"
                  f"{stats['symbols']} 个声明，{stats['edges']} 条候选调用，"
                  f"{stats['test_methods']} 个测试。")
            print(f"未绑定调用 {stats['unbound_calls']}，多解 {stats['ambiguous_calls']}。")
            for path in stats["errors"]:
                print(f"解析失败 {path}")
        return int(bool(stats["errors"]))
    if args.command in ("show", "impact"):
        key = resolve(graph, args.key)
        if args.command == "show":
            print(graph.body(key))
            return 0
        tests, affected = graph.tests([key])
        if args.json:
            dump(dict(affected=affected, tests=tests, compiler=graph.compiler,
                      extension_edges=len(graph.extension_edges)))
        else:
            print(f"包含起点的 {affected} 个候选符号，建议优先复测 {len(tests)} 项。")
            for test in tests:
                via = "扩展方法候选 · " if test.get("extension_candidate") else ""
                print(f"{test['path']}:{test['line']}  " + via + " → ".join(test["chain"]))
            print("基于静态候选调用，未执行测试。不要跳过完整回归。")
        return 0
    if args.command == "test-plan":
        from .prioritize import prioritize
        durations = durations_from_file(args.durations)
        coverage = json_from_file(args.coverage, "覆盖记录", 32_000_000)
        sha, _, files = git_snapshot(root, args.base)
        before = make_graph(files, cache, args.roslyn, graph.snap, extensions=extensions)
        result = prioritize(before, graph, budget_ms=args.budget_ms, durations=durations,
                            coverage=coverage)
        if extensions:
            result["extension_edges"] = dict(before=len(before.extension_edges),
                                             after=len(graph.extension_edges))
            result["reasons"].append("已扩展候选图。含扩展调用的路径可能有误，仍需核实目标。")
        result.update(base=sha, parse_errors=dict(before=before.stats()["errors"],
                                                  after=graph.stats()["errors"]))
        if args.json:
            dump(result)
        else:
            display_queue(result)
        return int(any(result["parse_errors"].values()))
    policy = read_policy(root)
    if args.command == "plan":
        from .planner import plan
        result = plan(graph, policy, args.query, args.budget, args.unit, args.k, args.mode)
        sys.stdout.write(result["text"])
        print(f"输出 {result['cost']}/{result['budget']} {result['unit']} · "
              f"{len(result['evidence'])} 个声明 · 未展示规则 {result['omitted_rules']}", file=sys.stderr)
        return 0
    before = old_policy = sha = None
    if args.base:
        sha, raw_policy, files = git_snapshot(root, args.base)
        old_policy = parse_policy((raw_policy or b"").decode("utf-8-sig"))
        before = make_graph(files, cache, args.roslyn, graph.snap)
    result = review(graph, policy, before, old_policy, sha)
    if args.roslyn and before is not None:
        from .graph import binding_shifts
        shifts, compared = binding_shifts(
            dict(base=before.snap.hashes, workspace=graph.snap.hashes),
            dict(base=before.sites, workspace=graph.sites), ("base",), "workspace")
        result["violations"].extend(shifts)
        result["compared_sites"] = compared
    if args.html:
        from .report import render
        write_output(args.html, ".html", render(result))
    if args.sarif:
        from .sarif import export
        write_output(args.sarif, ".sarif", json.dumps(export(result), ensure_ascii=False, indent=2) + "\n")
    if args.json:
        dump(result)
    else:
        display_check(result)
    return int(bool(result["violations"]))


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")
    args = arguments()
    try:
        return run(args)
    except ModuleNotFoundError as exc:
        print(f"Missing dependency {exc.name}. Run astra doctor / 请运行 astra doctor --lang zh", file=sys.stderr)
        return 2
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"astra 错误 · {exc}", file=sys.stderr)
        return 2
