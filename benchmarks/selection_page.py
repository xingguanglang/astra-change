"""Render the offline C# selection experiment from the adjacent frozen results."""
from base64 import b64encode
from hashlib import sha256
from html import escape
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
TITLES = {
    "guest": "放宽访客校验", "duplicate": "领取后删除记录",
    "ownership": "越权时返回错误状态", "batch_owner": "批量领取未核对归属",
    "exact_fit": "容量刚好却拒收", "overflow": "容量检查忽略已用空间",
    "missing": "奖励缺失时返回无权限", "quantity": "发放数量固定为一",
    "zero_id": "放行编号为零的奖励",
}
TESTS = {
    "BothEndpointsRequireAuthentication": "鉴权",
    "ClaimAllIsIdempotentAfterSingleClaim": "幂等",
    "ClaimAllOnlyReturnsOwnedRewards": "归属",
    "ClaimAllSkipsOversizedRewardWithoutConsumingIt": "容量",
    "ConcurrentClaimAndClaimAllGrantExactlyOnce": "并发",
    "SingleClaimKeepsExistingBehavior": "单领兼容",
}


def _num(value):
    return f"{value:g}"


def _chart(row, total, full, count):
    series = [
        ("observed", "静态＋旧行实测", row["observed_hits"]),
        ("static", "纯静态", row["static_hits"]),
        ("alpha", "字母序", row["alphabetical_hits"]),
        ("random", "随机期望", row["random_expected_hits"]),
        ("full", f"全量 {count} 项", full),
    ]
    bars = []
    for tone, name, n in series:
        if type(n) not in (int, float) or not 0 <= n <= total:
            raise ValueError("发现数量超出实验范围。")
        bars.append(f"""<div class="bar {tone}"><span>{name}</span>
          <meter min="0" max="{total}" value="{_num(n)}" aria-label="{name}发现数量"></meter>
          <strong>{_num(n)} <small>/ {total}</small></strong></div>""")
    return f'<article class="plot"><h2>发现的缺陷数</h2>{"".join(bars)}</article>'


def _comparison(row, cases):
    net = row["observed_hits"] - row["static_hits"]
    missed = [case for case, batch in cases if not batch["observed_hit"]]
    groups = []
    for found, title in ((True, "首批漏检，全量发现"), (False, "全量也漏检")):
        tags = "".join(f'<code>{escape(c["name"])}</code>' for c in missed
                       if ("FAIL" in c["outcomes"].values()) == found)
        groups.append(f'<div class="miss"><span>{title}</span><div>{tags or "无"}</div></div>')
    comparison = ("多发现" if net > 0 else "少发现" if net < 0 else "发现数量相同")
    value = f'<b>{abs(net)}</b> 个' if net else ""
    return f"""<article class="insight"><h2>首批 {row['k']} 项 · 加入旧行记录</h2>
      <p>与纯静态相比，{comparison} {value}</p>{"".join(groups)}</article>"""


def _record(case, batch):
    def rank(test, key):
        selected = batch[key]
        return str(selected.index(test) + 1) if test in selected else "—"

    entries = []
    for test, status in case["outcomes"].items():
        lines = sorted({item["line"] for item in batch["old_lines"].get(test, [])})
        line_text = "、".join(escape(str(n)) for n in lines) or "—"
        result = '<b>失败</b>' if status == "FAIL" else "通过"
        entries.append(f"""<tr><th scope="row">{escape(TESTS.get(test, test))}
          <code>{escape(test)}</code></th><td>{line_text}</td><td>{rank(test, "observed")}</td>
          <td>{rank(test, "selected")}</td><td>{result}</td></tr>""")
    return f"""<div class="record">
      <div class="source"><code>{escape(case['path'])}</code><code>− {escape(case['old'])}</code>
      <code>＋ {escape(case['new'])}</code></div>
      <table aria-label="逐项测试结果"><thead><tr><th scope="col">测试名称</th>
      <th scope="col">曾到过的改动行</th><th scope="col">加旧行顺位</th>
      <th scope="col">纯静态顺位</th><th scope="col">变异后</th></tr></thead>
      <tbody>{"".join(entries)}</tbody></table>
      <p>顺位为首批入选顺序，横线表示未入选或没有旧行记录。变异后的失败表示测试发现了缺陷。</p>
      </div>"""


def _case(index, case, batch):
    name = case["name"]
    def badge(hit):
        return '<span class="yes">发现</span>' if hit else '<span class="no">漏检</span>'

    selected = " → ".join(escape(TESTS.get(t, t)) for t in batch["observed"])
    return f"""<details><summary class="grid">
      <span class="case"><small>{index:02}</small><strong>{escape(TITLES.get(name, name))}</strong>
        <code>{escape(name)}</code></span>
      {badge(batch["observed_hit"])}{badge(batch["hit"])}{badge("FAIL" in case["outcomes"].values())}
      <span class="chosen">{selected}</span></summary>{_record(case, batch)}</details>"""


def _view(index, row, data):
    k, count, total = row["k"], len(data["baseline"]), len(data["cases"])
    pairs = [(c, next(b for b in c["batches"] if b["k"] == k)) for c in data["cases"]]
    for selection, field, metric in (("observed", "observed_hit", "observed_hits"),
                                     ("selected", "hit", "static_hits"),
                                     ("alphabetical", "alphabetical_hit", "alphabetical_hits")):
        hits = 0
        for case, batch in pairs:
            names = batch[selection]
            if len(names) != k or len(set(names)) != k:
                raise ValueError("首批名单长度或唯一性不符。")
            hit = any(case["outcomes"][name] == "FAIL" for name in names)
            if hit is not batch[field]:
                raise ValueError("逐项结果与首批发现记录不符。")
            hits += hit
        if hits != row[metric]:
            raise ValueError("首批结果与汇总不符。")
    records = "".join(_case(n, c, b) for n, (c, b) in enumerate(pairs, 1))
    return f"""<section class="view v{index}" aria-label="首批 {k} 项">
      <div class="duo">{_chart(row, total, data["full_hits"], count)}{_comparison(row, pairs)}</div>
      <div class="line heading"><h2>逐个看 {total} 种缺陷</h2>
      <span>展开任意一行，查看代码改动与测试顺序</span></div>
      <div class="panel"><div class="grid labels"><span>单点变异</span><span>加旧行</span>
      <span>纯静态</span><span>全量</span><span>加入旧行记录后的首批顺序</span></div>
      {records}</div></section>"""


def render(data):
    cases = data["cases"]
    total, count = len(cases), len(data["baseline"])
    if (not total or not count or total != data["mutants"]
            or any(s != "PASS" for s in data["baseline"].values())
            or any(c["outcomes"].keys() != data["baseline"].keys()
                   or not set(c["outcomes"].values()) <= {"FAIL", "PASS"} for c in cases)
            or data["full_hits"] != sum("FAIL" in c["outcomes"].values() for c in cases)):
        raise ValueError("基线或变异结果不完整。")
    controls, views, css = [], [], [_STYLE]
    for i, row in enumerate(data["summary"]):
        k = row["k"]
        if type(k) is not int or not 1 <= k <= count:
            raise ValueError("首批数量无效。")
        checked = " checked" if i == 0 else ""
        controls.append(f'<input type="radio" name="batch" id="k{i}"{checked}>'
                        f'<label for="k{i}">{k} 项</label>')
        css.append(f'#k{i}:checked ~ .v{i} {{ display:block }}')
        views.append(_view(i, row, data))
    style = "\n".join(css)
    digest = b64encode(sha256(style.encode()).digest()).decode("ascii")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Astra · 首批回归测试实验</title><style>{style}</style></head>
<body><header><div class="line"><div class="brand">
<svg width="26" height="26" viewBox="0 0 28 28" aria-hidden="true">
<path fill="#137c78" d="M1 25 14 2l4 7-9 16Z"/><path fill="#4167bd" d="m13 25 7-12 7 12Z"/></svg>
ASTRA <span>C# · 回归测试排序</span></div><span>奖励示例 · 本地实验</span></div></header>
<main><h1>先跑哪些测试，能发现更多缺陷？</h1>
<p class="intro">对 {total} 个单点变异，分别从 {count} 项测试中选出首批名单。只要入选测试中有一项失败，就算发现该缺陷。</p>
<div class="study"><span class="notice">同组数据二次探索 · 未经独立验证</span>
<div class="spacer"></div><strong>首批测试</strong>{"".join(controls)}{"".join(views)}</div>
<footer><h2>如何读这组结果</h2>
<p>先记录每项测试在旧版执行过的行，再冻结各策略的首批名单。随后对每个变异运行全部测试，核对首批能否发现缺陷。
纯静态按调用关系排序。加入旧行记录后，曾执行过改动行的测试还能获得额外分数。随机列为不放回抽样的理论期望。</p>
<p>经过某行不代表验证了所有边界条件。容量检查要触发空间不足，编号检查要传入零。
本轮沿用已看过结果的变异，每项测试成本设为相同，未测量实际耗时。结果只适用于此示例，仍需全量回归。</p></footer>
</main></body></html>"""


def main():
    data = json.loads((HERE / "observed_selection.json").read_text(encoding="utf-8-sig"))
    (HERE / "selection.html").write_text(render(data), encoding="utf-8", newline="\n")


_STYLE = """
:root {
  --ink:#152943; --muted:#52647b; --line:#dce4ed;
  font:15px/1.6 "Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  background:#f4f7fa; color:var(--ink); color-scheme:light
}
* { box-sizing:border-box; min-width:0 }
body,h1,h2,p { margin:0; overflow-wrap:anywhere }
body { font-variant-numeric:tabular-nums }
code { font:13px/1.55 Consolas,"SFMono-Regular",monospace; overflow-wrap:anywhere }
header { background:white; border-bottom:1px solid var(--line) }
header>div,main { width:min(1120px,93%); margin:auto }
.line,.brand,.study,.case,.miss,.miss div { display:flex; align-items:center; flex-wrap:wrap; gap:9px }
.line { justify-content:space-between; font-size:13px; color:var(--muted) }
header>div { padding:13px 0 }
.brand { color:var(--ink); font-size:17px; font-weight:750; letter-spacing:.14em }
.brand span { font-size:13px; color:var(--muted); letter-spacing:0; border-left:1px solid var(--line); padding-left:14px }
main { padding:24px 0 40px }
h1 { font-size:clamp(25px,3vw,34px); line-height:1.35 }
h2 { font-size:17px; color:var(--ink) }
.intro { margin:7px 0 13px; color:#40546c }
.study { gap:6px; font-size:14px }
.notice { color:#80500b; background:#fff2d9; border-radius:6px; padding:4px 10px; font-size:13px }
.spacer { flex:1 }
.study>strong { margin-right:6px }
input { position:absolute; width:1px; height:1px; clip-path:inset(50%) }
label { padding:6px 18px; background:white; border:1px solid #cdd8e6; font-weight:600;
  border-radius:8px; cursor:pointer; color:#485e78 }
label:hover { border-color:#305ad2 }
input:checked+label { color:white; background:#2f59bd; border-color:#2f59bd }
input:focus-visible+label,summary:focus-visible { outline:2px solid #305ad2; outline-offset:2px }
.view { flex-basis:100%; display:none }
.duo { display:grid; grid-template-columns:1.32fr 1fr; gap:15px; margin-top:7px }
article,.panel { background:white; border:1px solid var(--line); border-radius:14px; overflow:hidden;
  box-shadow:0 3px 8px #122a4510 }
article { padding:17px 22px }
.bar { display:grid; grid-template-columns:116px 1fr 66px; align-items:center; gap:12px;
  margin-top:8px; --bar:#92a6be }
.bar strong { text-align:right; font-size:15px; line-height:1.4 }
.bar small { font-weight:400; color:var(--muted); font-size:13px }
.observed { --bar:#0a8a78; font-weight:700; color:#066c5b }
.static { --bar:#426bc8 }
.full { --bar:#3e506a; border-top:1px solid var(--line); padding-top:9px }
meter { width:100%; height:11px; appearance:none; border:none; background:#edf1f7; border-radius:5px }
meter::-webkit-meter-bar { background:#edf1f7; border:none }
meter::-webkit-meter-optimum-value { background:var(--bar); border-radius:5px }
meter::-moz-meter-bar { background:var(--bar); border-radius:5px }
.insight { background:#182940; color:white; border-color:#182940; display:flex; flex-direction:column }
.insight h2 { color:#c0d4ee; font-size:14px; font-weight:500 }
.insight p { font-size:20px; font-weight:650; flex:1; margin:10px 0 }
.insight b { color:#80ebcf; font:700 40px/1.2 "Segoe UI",sans-serif; vertical-align:-3px }
.miss { gap:6px; font-size:13px; border-top:1px solid #384c64; padding-top:9px; margin-top:9px }
.miss span { color:#cfdbeb; width:134px }
.miss div { gap:5px }
.miss code { color:#fff; background:#324760; padding:2px 7px; border-radius:5px }
.miss:last-child code { background:#503649; color:#ffd3d7 }
.heading { margin:21px 0 10px }
.grid { display:grid; grid-template-columns:minmax(295px,1.35fr) repeat(3,minmax(70px,.42fr)) minmax(185px,1fr);
  align-items:center; padding:8px 17px; gap:8px }
.grid>span:not(:first-child,:last-child) { justify-self:center }
.labels { color:#40546c; background:#eaf0f6; font-size:13px; font-weight:600 }
details+details { border-top:1px solid var(--line) }
summary { cursor:pointer; list-style:none }
summary::-webkit-details-marker { display:none }
summary:hover,details[open] summary { background:#f0f6ff }
summary:focus-visible { outline-offset:-3px }
.case::before { content:"›"; color:#3867ad; font:700 20px/1 sans-serif; width:10px }
details[open] .case::before { transform:rotate(90deg) }
.case small,.case code { color:#5d708a; font-size:12px }
.yes,.no { display:inline-block; padding:1px 10px; border-radius:5px; font-size:13px; font-weight:600 }
.yes { background:#ddf6ee; color:#096151 }
.no { background:#fff0eb; color:#a43d21 }
.chosen { font-size:13px; color:#354c6d }
.record { padding:14px 18px; background:#f7faff; font-size:13px }
.source { background:#1c2e47; color:#c4d5ed; padding:12px 15px; border-radius:8px;
  display:flex; flex-wrap:wrap; gap:5px 22px }
.source code:nth-child(2) { color:#ffd2cc }
.source code:last-child { color:#89efd0 }
table { width:100%; border-collapse:collapse; table-layout:fixed; margin:10px 0 }
th,td { padding:7px; border-bottom:1px solid var(--line); text-align:center }
th:first-child { text-align:left; width:48% }
th code { color:var(--muted); margin-left:7px; font-size:12px }
td b { color:#ab273e }
.record p,footer { color:var(--muted) }
footer { font-size:14px; margin-top:22px }
footer p { margin-top:7px }
@media(max-width:900px) {
  .duo { grid-template-columns:1fr }
  .grid { grid-template-columns:minmax(200px,1fr) 76px 76px 76px minmax(135px,.75fr) }
}
@media(max-width:720px) {
  .notice { margin-right:auto }
  .spacer { flex-basis:100%; height:2px }
  .study>strong { margin-right:auto }
  label { padding:6px 13px }
  article { padding:15px }
  .bar { grid-template-columns:103px 1fr 56px; gap:7px }
  .insight p { font-size:17px }
  .grid { grid-template-columns:repeat(3,1fr); gap:9px; padding:13px 12px }
  .labels { display:none }
  .case,.chosen { grid-column:1/-1 }
  .chosen::before { content:"加旧行首批 · "; color:var(--muted) }
  .yes,.no { font-size:12px; padding:2px 4px }
  .grid>span:nth-child(2)::before { content:"加旧行 " }
  .grid>span:nth-child(3)::before { content:"纯静态 " }
  .grid>span:nth-child(4)::before { content:"全量 " }
  .record { padding:10px }
  .source { flex-direction:column }
  th,td { padding:6px 1px; font-size:12px }
  th:first-child { width:24% }
  th code { display:none }
  header>.line>span { display:none }
}
@media print { header { display:none } article,details { break-inside:avoid } }
"""


if __name__ == "__main__":
    main()
