"""Serialize an Astra check review without reading files or contacting a CI service."""
from urllib.parse import quote

from . import __version__


_SCHEMA = "https://docs.oasis-open.org/sarif/sarif/v2.1.0/os/schemas/sarif-schema-2.1.0.json"
_BASE = {"astra.public_api", "astra.missing_test", "astra.base_parse_error"}
_POLICY = {"astra.no_rules", "astra.policy_changed"}
_TITLES = {
    "astra.no_rules": "未配置检查规则",
    "astra.policy_changed": "基线规则被修改或移除",
    "astra.parse_error": "当前文件解析不完整",
    "astra.base_parse_error": "基线文件解析不完整",
    "astra.public_api": "公开声明消失或变化",
    "astra.missing_test": "基线测试消失或被禁用",
    "astra.binding_shift": "相同调用绑定到不同声明",
}


def _uri(path):
    """Only accept project-relative segments. Never resolve against the host cwd."""
    if not isinstance(path, str):
        return None
    path = path.replace("\\", "/")
    if (":" in path or any(ord(c) < 32 or ord(c) == 127 for c in path)
            or any(part in {"", ".", ".."} for part in path.split("/"))):
        return None
    try:
        return quote(path, safe="/")
    except UnicodeEncodeError:
        return None


def _result(issue, index):
    rule = issue["rule"]
    row = dict(ruleId=rule, ruleIndex=index, level="error",
               message={"text": issue["message"] or rule})
    uri = _uri(issue.get("path"))
    line = issue.get("line")
    valid_line = type(line) is int and 1 <= line < 2**63
    props = {}
    if issue.get("from_base") or rule in _BASE:
        # Even if the path survived, the baseline line may now refer to other code.
        props.update(from_base=True, locationStatus="baseline")
        if uri:
            props["path"] = issue["path"]
            if valid_line and rule != "astra.base_parse_error":
                props["line"] = line
    elif not uri:
        props["locationStatus"] = "invalid_path"
    elif rule in _POLICY:
        # astra.toml may not exist. Its first line is a placeholder in check.
        props.update(locationStatus="policy", path=issue["path"])
    elif not valid_line:
        props.update(locationStatus="invalid_line", path=issue["path"])
    else:
        physical = {"artifactLocation": {"uri": uri}}
        if rule == "astra.parse_error":
            props["locationStatus"] = "file"
        else:
            physical["region"] = {"startLine": line}
        row["locations"] = [{"physicalLocation": physical}]
    if rule == "astra.binding_shift":
        for key in ("previous", "target"):
            if key in issue:
                props[key] = issue[key]
    if props:
        row["properties"] = props
    return row


def export(review: dict) -> dict:
    """Emit one SARIF 2.1.0 run. Every violation remains an error, even without a location."""
    issues = review["violations"]
    ids = sorted({issue["rule"] for issue in issues})
    indexes = {name: i for i, name in enumerate(ids)}
    rules = [
        dict(id=name, shortDescription={"text": _TITLES.get(name, f"Astra 项目规则 {name}")},
             defaultConfiguration={"level": "error"}, properties={"problem.severity": "error"})
        for name in ids
    ]
    results = [_result(issue, indexes[issue["rule"]]) for issue in issues]
    props = {
        "configuredRules": review["rules"],
        "roslyn": review["stats"].get("compiler") is not None,
        "unlocated": sum("locations" not in result for result in results),
    }
    if review.get("base"):
        props["base"] = review["base"]
    if "compared_sites" in review:
        props["comparedSites"] = review["compared_sites"]
    driver = dict(name="Astra", semanticVersion=__version__, rules=rules)
    run = dict(tool={"driver": driver}, results=results, properties=props)
    return {"$schema": _SCHEMA, "version": "2.1.0", "runs": [run]}
