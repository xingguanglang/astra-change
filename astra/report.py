"""Offline HTML view of a static review. Repository data is text, never markup."""
from base64 import b64encode
from hashlib import sha256
from html import escape


def _text(value):
    return escape(str(value))


def _location(item):
    return f'<code class="loc">{_text(item["path"])}:{_text(item["line"])}</code>'


def _panel(anchor, title, body, count=None):
    badge = '' if count is None else f'<span class="count">{_text(count)}</span>'
    return (f'<section id="{anchor}"><h2>{title}{badge}</h2>{body}</section>')


def _list(items):
    return '<ul class="notes">' + ''.join(f'<li>{_text(x)}</li>' for x in items) + '</ul>'


def _rules(result):
    rows = []
    for issue in result["violations"]:
        base = issue.get("from_base") or issue["rule"] in {"astra.public_api", "astra.base_parse_error"}
        origin = '<span class="tag gray">基线位置</span>' if base else ''
        rows.append(
            f'<li><div class="line"><code class="tag red">{_text(issue["rule"])}</code>'
            f'{origin}{_location(issue)}</div><p>{_text(issue["message"])}</p></li>'
        )
    if rows:
        body = '<ul class="rows">' + ''.join(rows) + '</ul>'
    elif not result["rules"]:
        body = '<p class="empty">未配置规则，无法判断是否符合约束。</p>'
    elif result["stats"]["errors"]:
        body = '<p class="empty">解析不完整，请先复核受影响的文件。</p>'
    else:
        body = '<p class="empty">已检查的范围内未发现违反已配置规则的代码。</p>'
    return _panel("rules", "规则问题", body, len(rows))


def _changes(impact):
    states = {"added": ("green", "新增"), "modified": ("blue", "修改"), "removed": ("red", "移除 · 基线")}
    rows = []
    for change in impact["changes"]:
        color, label = states.get(change["state"], ("gray", "变更"))
        rows.append(
            f'<li><div class="line"><span class="tag {color}">{label}</span>'
            f'<code class="name">{_text(change["name"])}</code></div>'
            f'<code class="signature">{_text(change["signature"])}</code>'
            f'{_location(change)}</li>'
        )
    files = impact["files"]
    body = (f'<details><summary>变更文件 · {len(files)}</summary>{_list(files)}</details>'
            if files else '<p class="empty">未检测到文件变更。</p>')
    if rows:
        body += '<ul class="rows">' + ''.join(rows) + '</ul>'
    elif files:
        body += '<p class="empty">没有可列出的符号变更，请复核文件差异。</p>'
    return _panel("changes", "变更符号", body, len(rows))


def _tests(impact):
    rows = []
    for test in impact["tests"]:
        origin = '<span class="tag gray">基线调用路径</span>' if test.get("from_base") else ''
        nodes = ''.join(f'<li><code>{_text(node)}</code></li>' for node in test["chain"])
        chain = (f'<ol class="trace" aria-label="从变更到测试的影响路径">{nodes}</ol>'
                 if nodes else '<p class="empty">无可展示的调用路径。</p>')
        rows.append(
            f'<li><div class="line"><code class="name">{_text(test["name"])}</code>{origin}</div>'
            f'{_location(test)}{chain}</li>'
        )
    if not rows:
        body = '<p class="empty">没有定位到关联测试，仍需人工确认回归范围。</p>'
    else:
        body = (
            '<p class="hint">按变更到测试的方向展示静态推断路径。仍需运行测试验证行为。</p>'
            '<div class="filter" hidden><input type="search" id="query" '
            'aria-label="筛选建议测试与调用路径" placeholder="筛选测试、文件或调用路径" '
            'autocomplete="off" spellcheck="false"><output for="query" aria-live="polite"></output></div>'
            '<ul class="rows" id="cases">' + ''.join(rows) + '</ul>'
            '<p class="empty" id="no-match" hidden>没有匹配项，请调整筛选条件。</p>'
        )
    return _panel("tests", "建议优先执行的测试", body, len(rows))


_SCRIPT = """
const filter = document.querySelector('.filter');
if (filter) {
  const query = document.getElementById('query');
  const rows = Array.from(document.querySelectorAll('#cases > li'));
  const texts = rows.map(row => row.textContent.toLowerCase());
  function update() {
    const term = query.value.trim().toLowerCase();
    let matches = 0;
    rows.forEach((row, i) => {
      row.hidden = !texts[i].includes(term);
      if (!row.hidden) matches++;
    });
    filter.querySelector('output').textContent = matches + ' / ' + rows.length;
    document.getElementById('no-match').hidden = matches !== 0;
  }
  query.addEventListener('input', update);
  update();
  filter.hidden = false;
}
"""

_CSS = """
:root {
  --page:#f3f6f9; --sheet:#fff; --ink:#19273e; --muted:#53647a; --line:#dce3ed;
  --blue:#284dac; --tint:#eef2fc; --bad:#a62540; --badbg:#fff0f1;
  --good:#006958; --goodbg:#e0f7ef; --warn:#884400; --warnbg:#fff5de;
  font:15px/1.6 "Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  color:var(--ink); background:var(--page); color-scheme:light dark;
}
@media(prefers-color-scheme:dark) {
  :root {
    --page:#101621; --sheet:#182231; --ink:#edf2fb; --muted:#abbad0; --line:#334157;
    --blue:#b7caff; --tint:#243457; --bad:#ffabb6; --badbg:#442531;
    --good:#8ce6d4; --goodbg:#133933; --warn:#ffcd85; --warnbg:#422f15;
  }
}
* { box-sizing:border-box; min-width:0 }
[hidden] { display:none!important }
body,h1,h2,p,ul,ol { margin:0; padding:0 }
body { overflow-wrap:anywhere }
code,output { font: .89rem/1.55 Consolas,"SFMono-Regular",monospace }
header { background:#13233a; color:#fff }
header div,main { width:min(1140px,94%); margin:auto }
header div,.line,.filter,h2,nav,.trace { display:flex; align-items:center; flex-wrap:wrap; gap:8px }
header div { padding:14px 0; font-size:13px; color:#cad7eb }
header strong { letter-spacing:.14em; color:white; font-size:16px; margin-right:auto }
header svg { width:25px; height:25px }
main { padding:26px 0 42px }
h1 { font-size:clamp(22px,3vw,29px); letter-spacing:.02em; margin-right:6px }
h2 { font-size:16px; padding:16px 19px; border-bottom:1px solid var(--line) }
.line { justify-content:flex-start }
.tag,.count { font-size:13px; border-radius:5px; padding:2px 8px; font-weight:600 }
.count,.gray { color:var(--muted); background:var(--page) }
.blue { color:var(--blue); background:var(--tint) }
.red { color:var(--bad); background:var(--badbg) }
.green { color:var(--good); background:var(--goodbg) }
.amber,aside { color:var(--warn); background:var(--warnbg) }
.sub,.hint,.loc,.empty,footer,output { color:var(--muted) }
.sub,.hint,.empty,footer { font-size:14px }
.sub { margin-top:5px }
.stats,section,aside { background-color:var(--sheet); border:1px solid var(--line); border-radius:12px }
.stats { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(136px,100%),1fr)); padding:9px; margin:19px 0 0 }
.stats div { padding:9px 15px; color:var(--muted); font-size:13px }
.stats b { color:var(--ink); display:block; font-size:25px; font-variant-numeric:tabular-nums }
aside { background-color:var(--warnbg); margin-top:16px; padding:14px 19px; border-color:currentColor }
aside .notes { margin-top:5px }
nav { gap:18px; margin-top:18px; font-size:14px }
a { color:var(--blue); text-underline-offset:4px }
.columns { display:grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap:16px }
section { scroll-margin:12px; margin-top:16px }
.notes { padding-left:1.3em; font-size:14px }
.rows { list-style:none }
.rows>li,.empty { padding:16px 19px }
.rows>li+li { border-top:1px solid var(--line) }
.rows p { margin-top:7px }
.loc { display:block; margin-top:4px; font-size:13px }
.line .loc { margin-top:0 }
.signature { display:block; color:var(--blue); margin:6px 0; white-space:pre-wrap }
.name { font-weight:600; font-size:14px }
details { border-top:none; border-bottom:1px solid var(--line); padding:12px 19px }
summary { font-size:14px; color:var(--blue); cursor:pointer }
details .notes { font-family:Consolas,monospace; margin-top:10px }
.hint { padding:14px 19px 0 }
.filter { padding:12px 19px 16px; border-bottom:1px solid var(--line) }
input { font:inherit; font-size:14px; flex:1 1 145px; padding:8px 11px; border-radius:7px;
        border:1px solid var(--line); color:var(--ink); background:var(--page) }
input::placeholder { color:var(--muted) }
:focus-visible { outline:2px solid var(--blue); outline-offset:3px }
.trace { margin-top:12px; list-style:none; gap:5px }
.trace li { display:flex; align-items:center; gap:5px }
.trace li+li::before { content:"→"; color:var(--muted) }
.trace code { padding:4px 8px; color:var(--muted); background:var(--page); border-radius:5px }
.trace li:first-child code { background:var(--tint); color:var(--blue) }
footer { margin-top:20px; border-top:1px solid var(--line); padding-top:12px }
@media(max-width:850px) {
  .columns { display:block }
  .stats { grid-template-columns:1fr 1fr }
}
@media(max-width:510px) {
  main { padding-top:16px }
  .trace { align-items:flex-start; flex-direction:column }
  .trace li { max-width:100% }
  .trace li+li::before { content:"↳" }
  .stats div { padding:7px }
}
@media print {
  :root { --page:white; --sheet:white; --ink:black; --muted:#333; color-scheme:light }
  nav,.filter { display:none }
  .columns { display:block }
  .rows>li { break-inside:avoid }
}
"""


def _hash(source):
    return b64encode(sha256(source.encode("utf-8")).digest()).decode("ascii")


def render(result: dict) -> str:
    """Render a self-contained UTF-8 document. Filtering never requires a server."""
    stats, impact = result["stats"], result["impact"]
    reasons = impact["reasons"] if impact is not None else []
    if result["violations"]:
        color, status = "red", "存在规则问题"
    elif stats["errors"] or not result["rules"]:
        color, status = "amber", "检查不完整"
    elif reasons:
        color, status = "amber", "需补充验证"
    else:
        color, status = "blue", "未发现规则问题"

    counts = [("C# 文件", stats["files"]), ("索引符号", stats["symbols"])]
    review = _rules(result)
    if impact is not None:
        title = "变更审查"
        scope = f'基线 <code>{_text(result["base"])}</code> → 当前工作区'
        counts += [("变更文件", len(impact["files"])), ("影响符号", impact["affected"]),
                   ("建议测试", len(impact["tests"]))]
        review += ('<nav aria-label="报告导航"><a href="#rules">规则问题</a>'
                   '<a href="#changes">变更符号</a><a href="#tests">测试与调用路径</a></nav>'
                   f'<div class="columns">{_changes(impact)}{_tests(impact)}</div>')
    else:
        title = "代码审查"
        scope = '当前工作区 · 未对比基线，未计算变更影响或推荐测试。'
    counts.append(("配置规则", result["rules"]))
    metrics = ''.join(f'<div>{key}<b>{_text(value)}</b></div>' for key, value in counts)

    notice = ''
    if stats["errors"]:
        notice += '<aside><strong>以下文件解析不完整</strong>' + _list(stats["errors"]) + '</aside>'
    if reasons:
        notice += '<aside><strong>合并前需复核</strong>' + _list(reasons) + '</aside>'
    details = [("本次解析", "parsed"), ("复用缓存", "cached"), ("调用边", "edges"),
               ("歧义调用", "ambiguous_calls"), ("未绑定调用", "unbound_calls")]
    index = ' · '.join(f'{label} {_text(stats[k])}' for label, k in details if k in stats)
    if stats.get("compiler"):
        index += f' · Roslyn 确认的调用边 {_text(stats["compiler_edges"])}'
    policy = (f"default-src 'none'; style-src 'sha256-{_hash(_CSS)}'; "
              f"script-src 'sha256-{_hash(_SCRIPT)}'; base-uri 'none'; form-action 'none'")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Astra</title>
<style>{_CSS}</style>
</head>
<body>
<header><div>
<svg viewBox="0 0 28 28" aria-hidden="true"><path fill="#6ee5c0" d="M1 25 14 2l4 7-9 16Z"/>
<path fill="#97b8ff" d="m13 25 7-12 7 12Z"/></svg>
<strong>ASTRA</strong><span>C# 静态分析</span></div></header>
<main>
<div class="line"><h1>{title}</h1><span class="tag {color}">{status}</span></div>
<p class="sub">{scope}</p>
<p class="sub">仅做静态检查，未执行编译或测试。调用路径无法证明运行时行为。</p>
<div class="stats">{metrics}</div>
{notice}{review}
<footer>索引明细 · {index}</footer>
</main>
<script>{_SCRIPT}</script>
</body>
</html>
"""
