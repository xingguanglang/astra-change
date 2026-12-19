"""Render the bundled reward experiment. Only the four local variants are linked."""
from base64 import b64encode
from hashlib import sha256
from html import escape


_VERSIONS = (
    ("baseline", "单领基线", "保留原有 Claim 接口，尚未加入批量领取。"),
    ("bypass", "绕过鉴权", "新入口跳过登录检查，直接操作背包。"),
    ("duplicate", "遗漏领取记录", "发奖后没有写入已领取标记，重试可再次入包。"),
    ("integrated", "复用单领逻辑", "两个入口先鉴权，再共用锁内的发奖逻辑。"),
)


def _checks(findings):
    if not findings:
        return '<span class="badge neutral">未触发规则</span>'
    rules = ''.join(f'<code>{escape(rule)}</code>' for rule in findings)
    return f'<span class="badge fail">拦截 · {len(findings)} 条规则</span><div class="ids">{rules}</div>'


def _behavior(tests):
    if tests is None:
        return '<span class="badge neutral">未执行</span>'
    if not tests:
        return '<span class="badge neutral">无测试记录</span>'
    passed = sum(entry.startswith("PASS ") for entry in tests)
    failed = sum(entry.startswith("FAIL ") for entry in tests)
    counts = [(passed, "通过"), (failed, "失败"), (len(tests) - passed - failed, "未知")]
    summary = ' · '.join(f"{n} 项{label}" for n, label in counts if n)
    tone = "fail" if failed else "ok" if passed == len(tests) else "neutral"
    rows = []
    for entry in tests:
        kind = "bad" if entry.startswith("FAIL ") else ""
        rows.append(f'<li class="{kind}"><code>{escape(entry)}</code></li>')
    return (f'<details class="cases"><summary><span class="badge {tone}">{summary}</span></summary>'
            f'<ul>{"".join(rows)}</ul></details>')


def _rows(runs):
    for i, (key, name, description) in enumerate(_VERSIONS, 1):
        row = runs[key]
        frozen = ""
        if row.get("frozen") and key != "baseline":
            results = row["frozen"]
            status = ("发现回归" if any(r.startswith("FAIL ") for r in results)
                      else f"{len(results)} 项通过")
            frozen = f'<div class="ids">冻结旧测试 · {status}</div>'
        yield f"""
<tr>
  <th scope="row"><div class="case"><span class="index">0{i}</span>
    <div><strong>{name}</strong><p>{description}</p></div></div></th>
  <td data-label="静态规则">{_checks(row["findings"])}</td>
  <td data-label="行为测试">{_behavior(row["tests"])}{frozen}</td>
  <td><a href="{key}.html" aria-label="{name}的静态报告">查看报告 <span aria-hidden="true">→</span></a></td>
</tr>"""


def _insight(runs):
    """Explain the planted fault without treating unexecuted tests as observations."""
    row = runs["duplicate"]
    found = "FAIL SingleClaimKeepsExistingBehavior" in (row["tests"] or [])
    if found and not row["findings"]:
        title = "规则没报警，旧单领测试却失败了"
        detail = ("第 03 版仍通过服务层发奖，但遗漏了领取记录。"
                  "旧测试连续领取同一份奖励，第二次本应返回 AlreadyClaimed。")
    else:
        title = "为什么要再测一次单领？"
        detail = ("第 03 版删掉了记录领取状态的代码。仅检查调用位置和鉴权入口，无法确认重复请求是否再次发奖。"
                  "应连续领取同一份奖励，核对第二次响应和背包数量。")
    return (
        f'<aside><div><h3>{title}</h3><p>{detail}</p></div>'
        '<div class="snippet"><span>03 &nbsp; RewardService.ClaimLocked</span>'
        '<code>− claimed.Add(reward.Id);</code></div></aside>'
    )


def _comparison(evidence):
    size, raw = int(evidence["context"]), int(evidence["raw"])
    unit = evidence["unit"]
    if unit not in ("chars", "o200k_base") or min(size, raw) < 0:
        raise ValueError("上下文计量单位或计数无效")
    label = "字符" if unit == "chars" else "Token"
    maximum = max(1, raw, size)
    bars = []
    for title, count in (("全部基线源码", raw), ("首次任务上下文", size)):
        bars.append(
            f'<div class="measure"><div>{title}<b>{count:,} {label}</b></div>'
            f'<meter min="0" max="{maximum}" value="{count}" aria-label="{title}">{count}</meter></div>'
        )
    ratio = f'首包长度为基线的 {size / raw:.1%}。' if raw else ''
    method = "按 Unicode 字符计数，未测量 Token。" if unit == "chars" else "按 o200k_base 分词。"
    return (
        f'<div class="bars">{"".join(bars)}</div><div class="limits"><h3>计量范围</h3>'
        f'<p>{ratio}{method}仅比较同一基线的两段文本。会话累计 Token 还需逐轮统计后续源码展开、'
        '工具返回及模型输入输出。本次未测量完整会话的节省量。</p></div>'
    )


_STYLE = """
:root {
  --ink:#152943; --muted:#52647b; --edge:#dce4ed; --link:#2455b3;
  font:15px/1.65 "Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  color:var(--ink); background:#f4f7fa; color-scheme:light;
}
* { box-sizing:border-box; min-width:0 }
body,h1,h2,h3,p,ul,pre { margin:0; padding:0 }
body { overflow-wrap:anywhere }
code,pre,.index { font: .87rem/1.6 Consolas,"SFMono-Regular",monospace }
a { color:var(--link); font-weight:600; text-underline-offset:.22em; text-decoration:none }
summary { cursor:pointer; color:var(--link) }
a:hover,summary:hover { text-decoration:underline }
:focus-visible { outline:2px solid var(--link); outline-offset:4px }
header { background:white; border-bottom:1px solid var(--edge) }
header>div,main { width:min(1120px,93%); margin:auto }
header>div,nav,.brand,.heading,.measure>div,footer { display:flex; align-items:center; flex-wrap:wrap; gap:12px }
header>div,.heading,.measure>div,footer { justify-content:space-between }
header>div { padding:14px 0 }
.brand { font-weight:750; font-size:17px; letter-spacing:.14em; gap:9px }
.brand span { font:bold 13px "Segoe UI",sans-serif; color:var(--muted); letter-spacing:0;
  padding-left:14px; border-left:1px solid var(--edge); margin-left:5px }
nav,footer { font-size:14px; gap:22px }
main { padding:28px 0 44px }
h1 { font-size:clamp(24px,3.4vw,34px); letter-spacing:.015em; line-height:1.35 }
.task { color:#394d65; font-size:16px; margin-top:8px }
p,footer { color:var(--muted) }
h2 { font-size:18px; line-height:1.35 }
h3 { font-size:16px; margin-bottom:4px }
.heading { margin:26px 0 12px; gap:7px; font-size:13px }
.panel { background:white; border:1px solid var(--edge); border-radius:14px;
  box-shadow:0 3px 8px #122a4510; overflow:hidden }
table { width:100%; border-collapse:collapse; table-layout:fixed }
th,td { padding:15px 19px; text-align:left; vertical-align:top; border-bottom:1px solid var(--edge) }
thead th { padding:11px 19px; background:#eaf0f6; color:#40546c; font-size:13px }
thead th:first-child { width:36% }
thead th:nth-child(2) { width:23% }
thead th:nth-child(3) { width:27% }
td:last-child,thead th:last-child { text-align:right }
td:last-child { font-size:14px; padding-top:17px }
tbody tr:hover { background:#f9fbff }
.case { display:flex; align-items:baseline; gap:14px; font-weight:400 }
.index { color:#647895; font-weight:bold }
.case p { font-size:13px; margin-top:3px }
.badge { display:inline-flex; align-items:center; gap:7px; padding:3px 10px; font-weight:600;
  border-radius:6px; font-size:13px; font-variant-numeric:tabular-nums }
.badge::before { content:""; flex:none; width:6px; height:6px; border-radius:50%; background:currentColor }
.neutral { color:#485d75; background:#edf2f7 }
.ok { color:#096151; background:#daf5eb }
.fail { color:#a92040; background:#ffedf0 }
.ids { display:flex; flex-wrap:wrap; gap:0 11px; color:#83253f; margin-top:7px }
.ids code { font-size:12px }
.cases summary { list-style-position:outside; margin-left:16px }
.cases summary::marker { color:#72849c; font-size:12px }
.cases ul { list-style:none; margin-top:9px; font-size:13px }
.cases li+li { margin-top:5px }
.cases code { font-size:12px }
.bad { color:#a92040; font-weight:bold }
.footnote { padding:12px 19px; font-size:13px }
aside,.comparison { display:grid; grid-template-columns:minmax(0,1.35fr) minmax(0,1fr);
  align-items:center; gap:26px; padding:20px 22px }
aside { margin-top:14px; background:#e8eefc; border-radius:12px }
aside p,.limits p { font-size:14px; color:#3d536d }
.snippet { background:#182940; border-radius:9px; color:#c6d6f1; font-size:12px; overflow:hidden }
.snippet span,.snippet code { display:block; padding:8px 14px }
.snippet code { color:#ffc8ce; background:#3a2e42; border-left:3px solid #ff9fae }
.limits { border-left:1px solid var(--edge); padding-left:24px }
.measure>div { color:var(--muted); font-size:14px; margin-bottom:6px }
.measure b { color:var(--ink); font-variant-numeric:tabular-nums }
.measure+.measure { margin-top:13px; --bar:#375fd2 }
meter { width:100%; display:block; height:9px; border:none; background:#edf1f7;
  appearance:none; border-radius:6px; overflow:hidden }
meter::-webkit-meter-bar { background:#edf1f7; border:none; height:9px }
meter::-webkit-meter-optimum-value { background:var(--bar,#98a9c1); border-radius:6px }
meter::-moz-meter-bar { background:var(--bar,#98a9c1); border-radius:6px }
.packet { border-top:1px solid var(--edge); font-size:14px }
.packet summary { padding:12px 22px; font-weight:600 }
pre { background:#f8fafc; padding:20px; white-space:pre-wrap; tab-size:4 }
footer { margin-top:24px; font-size:13px }
@media(max-width:860px) {
  aside,.comparison { grid-template-columns:1fr; gap:14px; padding:17px }
  .limits { padding:13px 0 0; border-left:0; border-top:1px solid var(--edge) }
  table,tbody,th,td { display:block }
  thead { position:absolute; width:1px; height:1px; overflow:hidden; clip-path:inset(50%) }
  tbody tr { display:grid; grid-template-columns:1fr 1fr; padding:16px; gap:12px; border-bottom:1px solid var(--edge) }
  th,td,td:last-child { border:0; padding:0 }
  tbody th,td:last-child { grid-column:1/-1 }
  td[data-label]::before { content:attr(data-label); display:block; color:var(--muted); font-size:12px; margin-bottom:5px }
  nav,footer { gap:12px }
}
@media(max-width:460px) {
  tbody tr { grid-template-columns:1fr }
  td:last-child { text-align:left }
  .brand span { display:none }
}
@media print {
  header,nav,footer a,.heading a,td:last-child,thead th:last-child { display:none }
  .panel { box-shadow:none }
  tr,aside,.comparison { break-inside:avoid }
}
"""


def render(evidence: dict, packet: str) -> str:
    """Display evidence recorded by demo.py without executing or interpreting the packet."""
    runs = evidence["runs"]
    executed = any(runs[key]["tests"] for key, _, _ in _VERSIONS)
    hint = ("展开测试结果可查看用例名。遇到首个失败即停止，计数只包含已执行的用例。"
            if executed else "没有行为测试记录。静态规则无法验证重复领取等运行时行为。")
    if runs["integrated"].get("frozen"):
        hint += " 另用原封不动的基线测试重新编译各版本，单独列出结果。"
    digest = b64encode(sha256(_STYLE.encode()).digest()).decode("ascii")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Astra · 一键领取变更回放</title>
<style>{_STYLE}</style>
</head>
<body>
<header><div>
  <div class="brand"><svg width="26" height="26" viewBox="0 0 28 28" aria-hidden="true">
  <path fill="#137c78" d="M1 25 14 2l4 7-9 16Z"/><path fill="#4167bd" d="m13 25 7-12 7 12Z"/></svg>
  ASTRA <span>C# · 本地演示</span></div>
  <nav aria-label="演示导航"><a href="#context">任务上下文</a><a href="evidence.json">原始记录 ↗</a></nav>
</div></header>
<main>
  <h1>一键领取变更回放</h1>
  <p class="task">{escape(evidence["query"])}</p>
  <section aria-labelledby="comparison">
    <div class="heading"><h2 id="comparison">四个代码版本</h2>
      <p>静态规则检查调用约束，C# 测试验证具体行为。</p></div>
    <div class="panel">
      <table aria-labelledby="comparison">
        <thead><tr><th scope="col">版本与改动</th><th scope="col">静态规则</th>
          <th scope="col">行为测试</th><th scope="col">静态报告</th></tr></thead>
        <tbody>{''.join(_rows(runs))}</tbody>
      </table>
      <p class="footnote">{hint}</p>
    </div>
    {_insight(runs)}
  </section>
  <section aria-labelledby="context">
    <div class="heading"><h2 id="context">改动前的任务上下文</h2><a href="before.md">查看原文 ↗</a></div>
    <div class="panel">
      <div class="comparison">{_comparison(evidence)}</div>
      <details class="packet"><summary>展开当时提供的规则、候选符号与代码</summary>
        <pre><code>{escape(packet)}</code></pre></details>
    </div>
  </section>
  <footer><span>固定的单机内存示例，含两个刻意引入的缺陷。结果仅适用于这些版本与用例。</span>
    <a href="#comparison">返回版本对照 ↑</a></footer>
</main>
</body>
</html>
"""
