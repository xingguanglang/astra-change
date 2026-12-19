"""Build the Astra source release from its development checkout using Python 3.12."""

import argparse
import io
import os
from pathlib import Path
import re
import stat
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).absolute().parents[1]
DEFAULT = ROOT / "dist" / "astra-0.4.0.zip"

# Deliberately enumerate each member. No glob or Git tracking rule can include
# a new private experiment, cache file or unrelated report in the release.
MODULES = (
    "__init__", "__main__", "cli", "compiler", "conventions", "csharp", "demo_page",
    "graph", "index", "mcp_server", "pair", "pair_page", "planner", "policy",
    "prioritize", "report", "timings", "observed", "sarif", "coverlet", "doctor",
    "team", "team_merge", "team_cli", "team_connect", "team_entry", "team_mcp", "team_verify", "team_unittest", "storage",
)
TESTS = (
    "test_astra", "test_astra_compiler", "test_astra_conventions", "test_astra_csharp", "test_astra_demo_page",
    "test_astra_disabled", "test_astra_mcp", "test_astra_pair", "test_astra_pair_page",
    "test_astra_policy", "test_astra_prioritize", "test_astra_queue_cli",
    "test_astra_report", "test_astra_timings",
    "test_astra_observed", "test_astra_pipeline", "test_astra_sarif", "test_astra_coverlet",
    "test_astra_memory", "test_astra_extensions", "test_astra_doctor", "test_astra_release",
    "test_astra_team", "test_astra_team_merge", "test_astra_team_mcp", "test_astra_team_demo",
    "test_astra_team_plugin", "test_astra_team_zip", "test_astra_team_connect", "test_astra_status_perf",
    "test_astra_team_verify",
)
EXAMPLE = (
    "astra.toml", "run-tests.ps1", "Api/RewardController.cs",
    "Domain/Inventory.cs", "Domain/Reward.cs", "Services/RewardService.cs",
    "Tests/RewardTests.cs",
)
REPORT = (
    "index.html", "before.md", "baseline.html", "bypass.html",
    "duplicate.html", "integrated.html", "evidence.json",
)
FILES = (
    ".gitattributes", "LICENSE", "README.md", "README.zh-CN.md", "CONTRIBUTING.md",
    "docs/guide.md", "docs/guide.zh-CN.md", "docs/architecture.md", "docs/architecture.zh-CN.md",
    "docs/test-report.md", "docs/test-report.zh-CN.md", "docs/verification.json",
    "tools/run_checks.py", "tools/package_team.py",
    "tools/fixtures/team_semantic/fixture.py", "tools/demo_team_verify.py",
    "docs/team.md", "docs/team.zh-CN.md", "docs/team-demo.json", "tools/demo_team.py",
    "docs/live-trial.md", "docs/live-trial.zh-CN.md", "docs/live-trial.json",
    "tools/replay_clients.py", "test_astra_live_replay.py", "docs/fixtures/team_cli_v030.txt",
    ".github/workflows/astra.yml", ".gitignore", "demo.py", "pyproject.toml",
    "retrieval.py", "skeleton.py", "tools/package_astra.py", "tools/verify_release.py",
    "benchmarks/public_replay.py", "benchmarks/README.md", "benchmarks/summary.json",
    "benchmarks/binding_replay.py", "benchmarks/binding_replay.md", "benchmarks/binding_results.json",
    "benchmarks/pair.html", "benchmarks/pair.json",
    "benchmarks/test_selection.py", "benchmarks/test_selection.md", "benchmarks/test_selection.json",
    "benchmarks/observed_selection.py", "benchmarks/observed_selection.md",
    "benchmarks/observed.json", "benchmarks/observed_selection.json",
    "benchmarks/holdout.py", "benchmarks/holdout.md", "benchmarks/holdout.json",
    "benchmarks/scale.py", "benchmarks/scale.md", "benchmarks/scale.json",
    "benchmarks/selection_page.py", "benchmarks/selection.html",
    "research/public_tests.py", "research/public_tests.md", "research/humanizer-diagnostics.md",
    "research/public_tests.json", "research/extension_tests.json",
    "astra/roslyn/Bindings.cs", "test_astra_binding.py", "tools/demo_pair.py",
    *(f"astra/{name}.py" for name in MODULES),
    *(f"{name}.py" for name in TESTS),
    *(f"examples/rewards/{name}" for name in EXAMPLE),
)
MANIFEST = {name: name for name in (*FILES, *(f"demo-report/{name}" for name in REPORT))}

# Extra checks for accidental local information. Do not print the matched value.
LOCAL = re.compile(
    r"(?i)(?<![\w?])(?:[a-z]:[\\/]|file:/{3}|\\\\[\w.-]+\\[\w.-]|"
    r"/(?:home|users|root|tmp|private|mnt|var|opt|etc|usr|volumes)/)"
)
SECRET_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"\b(?:sk-[\w-]{20,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|AKIA[A-Z0-9]{16})|"
    r"""(?i:\b(?:api[_-]?key|password|access[_-]?token|secret)\s*[:=]\s*["']?[^\s"'\x24{}]{8,})"""
)


def _check_path(path):
    for part in (*reversed(path.parents), path):
        if part.is_symlink() or part.is_junction():
            raise ValueError(f"拒绝链接路径 {part}")
    if path.exists():
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"仅允许单一链接的普通文件 {path}")


def _read(root, name):
    path = root / name
    _check_path(path)
    if not path.exists():
        raise ValueError(f"缺少发布所需文件 {name}")
    data = path.read_bytes()
    text = data.decode("utf-8-sig")
    if name == "test_astra_policy.py":
        # This negative test intentionally contains a dummy drive pattern.
        text = text.replace('"C:' + '/UI"', '""')
    if LOCAL.search(text) or SECRET_RE.search(text) or "\x00" in text:
        raise ValueError(f"{name} 可能包含本地路径、凭据或二进制内容，停止打包")
    return data


def package(root, out):
    """Finish all checks before creating output. Replace a prior archive atomically."""
    root = root.absolute()
    out = out.absolute()
    if out.suffix.lower() != ".zip":
        raise ValueError("输出路径必须以 .zip 结尾")
    _check_path(out)
    contents = io.BytesIO()
    with ZipFile(contents, "w") as archive:
        for source, target in sorted(MANIFEST.items(), key=lambda item: item[1]):
            info = ZipInfo(target, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(info, _read(root, source), ZIP_DEFLATED, compresslevel=9)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=out.parent, delete_on_close=False) as tmp:
        tmp.write(contents.getbuffer())
        tmp.close()
        os.replace(tmp.name, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT, help="输出 ZIP 文件路径")
    args = parser.parse_args()
    try:
        package(ROOT, args.out)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{args.out} · {len(MANIFEST)} files")


if __name__ == "__main__":
    main()
