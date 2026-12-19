"""Standalone replay of the two-branch checkout fixture."""
from base64 import b64encode
from hashlib import sha256
from html import escape
import json


_VIEWS = (
    ("base", "共同基线", "结算使用 Fee(long)"),
    ("left", "分支 A", "Ledger.cs 新增 Fee(int) 重载"),
    ("right", "分支 B", "Checkout.cs 新增 Preview(int)"),
    ("combined", "合并视图", "同时纳入重载与预览入口"),
)
_LONG = "M:Ledger.Fee(System.Int64)~System.Int64"
_INT = "M:Ledger.Fee(System.Int32)~System.Int64"


def _text(value):
    return escape(str(value))


def _badge(tone, label):
    return f'<span class="badge {tone}">{label}</span>'


def _check(report, key):
    rows = report.get("findings", {}).get(key)
    if rows is None:
        return _badge("quiet", "未记录")
    if rows:
        return _badge("fail", f"{len(rows)} 项发现")
    if key == "combined" and (report.get("status") == "indeterminate" or report.get("overlaps")):
        return _badge("quiet", "无法判定")
    return _badge("ok", "通过")


def _row(key, name, note, syntax, roslyn):
    sha = roslyn.get(key, "")
    label = _text(str(sha)[:8]) if key != "combined" else "A + B"
    return f"""<tr><th scope="row">{name} <code>{label}</code></th>
      <td class="note">{note}</td><td>{_check(syntax, key)}</td><td>{_check(roslyn, key)}</td></tr>"""


def _fees(fees):
    heading = '<h2>手续费实测</h2>'
    if not fees:
        return f"""<div class="line">{heading}{_badge("quiet", "未执行")}</div>
        <p class="empty">本次未运行费用样例。静态分析能定位调用目标的变化，无法确认具体收费金额。</p>
        <code>python tools/demo_pair.py --run-tests</code>"""
    old, new = fees["right"], fees["combined"]
    if any(type(side[k]) is not int for side in (old, new) for k in ("settled", "preview")):
        raise ValueError("手续费必须以整数分记录。")
    entries = []
    for key, name in (("settled", "结算"), ("preview", "预览")):
        tone = "changed" if new[key] != old[key] else ""
        entries.append(f'<tr><th scope="row">{name}</th><td>{old[key]} 分</td>'
                       f'<td class="{tone}">{new[key]} 分</td></tr>')
    delta = new["preview"] - new["settled"]
    verdict = (f'合并后，预览比结算{"多" if delta > 0 else "少"} {abs(delta)} 分。'
               if delta else "合并后，预览与结算一致。")
    return f"""<div class="line">{heading}<span>样例输入 1,000 分</span></div>
      <table aria-label="手续费实测"><thead><tr><th scope="col">入口</th>
      <th scope="col">分支 B</th><th scope="col">合并后</th></tr></thead>
      <tbody>{''.join(entries)}</tbody></table><p class="verdict">{verdict}</p>"""


def _binding(shift):
    if not shift:
        return """<h2>调用目标对照</h2><p>本次没有可展示的调用改绑记录。
        请查看下方各视图的检查结果。</p>"""
    old = shift.get("previous", {})
    new = shift.get("target", "")
    labels = {"left": "分支 A", "right": "分支 B"}
    names = {_LONG: "Ledger.Fee(long)", _INT: "Ledger.Fee(int)"}
    prior = "".join(f'<div><span>{_text(labels.get(k, k))}</span>'
                    f'<code>{_text(names.get(v, v))}</code></div>' for k, v in old.items())
    note = "同一处调用的源码未改，编译器选择的声明发生了变化。"
    if old.get("right") == _LONG and new == _INT:
        note = ("预览的调用代码没变。分支 B 把 int 参数转换为 long，合并后直接匹配新增的 int 重载。"
                "结算仍传入 long，继续调用原方法。")
    return f"""<div class="line"><h2>调用目标改变</h2>
      <code>{_text(shift['path'])}:{_text(shift['line'])}</code></div>
      <div class="targets">{prior}<b aria-hidden="true">→</b>
      <div><span>合并后</span><code>{_text(names.get(new, new))}</code></div></div>
      <p>{note}</p>"""


def render(result: dict) -> str:
    """Display recorded evidence only. No source access, execution or external assets."""
    syntax, roslyn = result["syntax"], result["roslyn"]
    findings = roslyn["findings"]
    shift = next((r for r in findings.get("combined", []) if r.get("rule") == "astra.binding_shift"), None)
    isolated = (roslyn.get("status") == "interaction" and not roslyn.get("overlaps")
                and all(report["findings"].get(k) == [] for report in (syntax, roslyn)
                        for k in ("base", "left", "right")))
    title = "两个分支各自通过，合并后却调用了另一个重载" if isolated and shift else "结算预览的双分支检查"
    compared = roslyn.get("compiler", {}).get("compared_sites")
    hint = f"Roslyn 比对了 {compared} 处调用" if type(compared) is int else ""
    rows = "".join(_row(*view, syntax, roslyn) for view in _VIEWS)
    digest = b64encode(sha256(_STYLE.encode()).digest()).decode("ascii")
    raw = escape(json.dumps(result, indent=2, ensure_ascii=False))
    return f"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Astra · 结算预览的双分支检查</title><style>{_STYLE}</style></head>
<body><header><div class="line"><div class="brand">
<svg width="26" height="26" viewBox="0 0 28 28" aria-hidden="true">
<path fill="#137c78" d="M1 25 14 2l4 7-9 16Z"/><path fill="#4167bd" d="m13 25 7-12 7 12Z"/></svg>
ASTRA <span>C# · 本地演示</span></div><span>双分支检查</span></div></header>
<main><h1>{title}</h1>
<p class="lead">这是一个专门构造的结算案例。分支 A 新增收费重载，分支 B 新增费用预览。
两个分支的改动仅在内存中组合。</p>
<section class="duo" aria-label="检查与实测"><article class="dark">{_binding(shift)}</article>
<article class="fees">{_fees(result.get('fees_in_cents'))}</article></section>
<div class="line heading"><h2>四个视图的检查结果</h2><span>{hint}</span></div>
<section class="panel" aria-label="检查结果">
<table class="matrix"><thead><tr><th scope="col">版本</th><th scope="col">改动</th>
<th scope="col">语法规则</th><th scope="col">加入 Roslyn</th></tr></thead><tbody>{rows}</tbody></table>
<p class="why">规则只限制哪些文件能调用 Ledger.Fee。Roslyn 还会检查同一处调用最终指向哪个方法。</p>
<details><summary>查看提交、调用位置和完整检查记录</summary><pre><code>{raw}</code></pre></details>
</section><footer>固定的本地 Git 示例，仅展示这组代码的检查记录。费用实测仅使用演示内置的 C# 样例。</footer>
</main></body></html>"""


_STYLE = """
:root {
  --ink:#152943; --muted:#52647b; --edge:#dce4ed; color-scheme:light;
  background:#f4f7fa; color:var(--ink);
  font:15px/1.65 "Segoe UI","PingFang SC","Microsoft YaHei",sans-serif
}
* { box-sizing:border-box; min-width:0 }
body,h1,h2,p,pre { margin:0; overflow-wrap:anywhere }
code { font: .88rem/1.6 Consolas,"SFMono-Regular",monospace }
header { background:#fff; border-bottom:1px solid var(--edge) }
header>div,main { width:min(1120px,93%); margin:auto }
.line,.brand { display:flex; gap:10px; align-items:center; flex-wrap:wrap }
.line { justify-content:space-between }
.line span,footer { color:var(--muted); font-size:13px }
header>div { padding:14px 0 }
.brand { font-size:17px; font-weight:750; letter-spacing:.14em }
.brand span { padding-left:15px; border-left:1px solid var(--edge); letter-spacing:0 }
main { padding:30px 0 40px }
h1 { font-size:clamp(24px,3vw,34px); line-height:1.35; letter-spacing:.01em }
h2 { font-size:18px }
.lead { margin:8px 0 22px; color:#394d65; font-size:16px }
.duo { display:grid; grid-template-columns:1.34fr 1fr; gap:16px }
article,.panel { background:white; border:1px solid var(--edge); border-radius:14px;
  overflow:hidden; box-shadow:0 3px 8px #122a4510 }
article { padding:21px 24px; display:flex; flex-direction:column; justify-content:space-between }
.dark { background:#182940; color:white; border-color:#182940 }
.dark .line code { color:#cbd9f2; background:#273e5c; padding:3px 10px; border-radius:5px }
.dark p { color:#c7d7ec; font-size:14px }
.targets { display:grid; grid-template-columns:1fr auto 1fr; align-items:center;
  gap:12px; margin:20px 0 }
.targets span,.targets code { display:block }
.targets span { font-size:13px; color:#b5c7e1 }
.targets code { font-size:clamp(15px,1.6vw,20px); font-weight:bold; margin-top:6px }
.targets div:last-child code { color:#ffc0ca }
.targets b { color:#8dacce; font-size:24px }
table { width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums }
th,td { padding:14px 20px; text-align:left; border-bottom:1px solid var(--edge) }
thead th { background:#eaf0f6; padding-block:10px; font-size:13px; color:#40546c }
.fees table { margin:10px 0 }
.fees th,.fees td { padding:4px 0; background:none; border:0; text-align:right }
.fees th:first-child { text-align:left }
.fees td { font-weight:700; font-size:19px }
.changed { color:#a92040 }
.verdict { border-top:1px solid var(--edge); padding-top:10px; color:#394d65; font-size:14px }
.empty { margin:16px 0; color:var(--muted) }
.heading { margin:24px 0 10px }
.matrix code,.note,.why { color:var(--muted) }
.matrix code { margin-left:8px; font-size:12px }
.matrix tbody tr:last-child { background:#f7faff }
.badge { display:inline-block; font-size:13px; border-radius:6px; padding:2px 10px; font-weight:600 }
.quiet { background:#edf2f7; color:#485d75 }
.ok { background:#daf5eb; color:#096151 }
.fail { background:#ffedf0; color:#a92040 }
.why,summary { padding:12px 20px; font-size:14px }
details { border-top:1px solid var(--edge) }
summary { cursor:pointer; color:#2455b3; font-weight:600 }
summary:hover { text-decoration:underline }
summary:focus-visible { outline:2px solid #2455b3; outline-offset:-3px }
pre { white-space:pre-wrap; background:#f7faff; padding:18px }
footer { margin-top:18px }
@media(max-width:880px) {
  .duo { grid-template-columns:1fr }
  .matrix th,.matrix td { padding:10px }
  .targets code { font-size:18px }
}
@media(max-width:670px) {
  article { padding:17px }
  .matrix,.matrix tbody { display:block }
  .matrix thead { position:absolute; width:1px; height:1px; clip-path:inset(50%); overflow:hidden }
  .matrix tr { display:grid; grid-template-columns:1fr 1fr; padding:14px; gap:8px; border-bottom:1px solid var(--edge) }
  .matrix th,.matrix td { padding:0; border:0 }
  .matrix th,.note { grid-column:1/-1 }
  .matrix td:not(.note)::before { display:block; color:var(--muted); font-size:12px; margin-bottom:4px }
  .matrix td:nth-child(3)::before { content:"语法规则" }
  .matrix td:last-child::before { content:"加入 Roslyn" }
  .note { font-size:14px }
  .targets { grid-template-columns:1fr; gap:0; margin:12px 0 }
  .targets b { transform:rotate(90deg); width:24px; line-height:1.2 }
  .targets code { margin-top:0 }
  .why,summary { padding:12px 14px }
}
@media print {
  article,.panel { box-shadow:none; break-inside:avoid }
  .dark,.dark .line code,.dark p,.targets span,.targets div:last-child code { background:white; color:var(--ink) }
}
"""
