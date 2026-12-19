"""Offline replay of this checkout's trusted Astra release. Never run arbitrary ZIPs.

Use the same Python 3.12 environment as the development tests. Optional tokenizer
tests need a warm o200k_base cache. A standalone release can verify itself.
"""
import argparse
from html.parser import HTMLParser
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from zipfile import BadZipFile, ZipFile

if __package__:
    from . import package_astra as release
else:
    import package_astra as release


def _extract(archive, target, manifest):
    """Allow only regular files identical to the trusted, local build inputs."""
    release._check_path(archive)
    sources = {name: source for source, name in manifest.items()}
    with ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if len(entries) != len(sources) or set(bundle.namelist()) != set(sources):
            raise ValueError("ZIP 清单不符，存在缺失、重复或未授权条目")
        for info in entries:
            name = info.filename
            dest = target / name
            if (name != info.orig_filename or not dest.resolve().is_relative_to(target)
                    or not stat.S_ISREG(info.external_attr >> 16)
                    or info.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError(f"拒绝链接、非普通文件或越界路径 {name!r}")
            trusted = release._read(release.ROOT, sources[name])
            data = bundle.read(info) if info.file_size == len(trusted) else None
            if data != trusted:
                raise ValueError(f"ZIP 内容与本地发布源不一致，请重新打包 {name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)


class _Links(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.links = set()
        self.ids = set()
        self.feed(page.read_text(encoding="utf-8"))
        self.close()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key == "id":
                self.ids.add(value)
            if key in {"href", "src"}:
                self.links.add(value or "")


def _reports(folder):
    expected = set(release.REPORT)
    pages = {}
    for name in expected:
        path = folder / name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"报告文件缺失或为空 {name}")
        if name.endswith(".html"):
            pages[name] = _Links(path)
    for name, page in pages.items():
        for link in page.links:
            file, _, anchor = link.partition("#")
            dest = file or name
            if (not link or dest not in expected or
                    (anchor and (dest not in pages or anchor not in pages[dest].ids))):
                raise ValueError(f"{name} 的报告链接无效 {link!r}")
    if not (expected - {"index.html"}) <= pages["index.html"].links:
        raise ValueError("演示首页没有链接到全部报告、上下文和原始记录")


# Isolated mode ignores PYTHONPATH. Put only the unpacked project ahead of
# installed dependencies. Fail on an uncached tokenizer rather than downloading.
_RUN = """
import os, runpy, sys
def offline(event, args):
    if event == "socket.getaddrinfo" and args[0] not in ("localhost", "127.0.0.1", "::1"):
        raise RuntimeError("Offline verification needs locally cached dependencies")
sys.addaudithook(offline)
sys.path.insert(0, os.getcwd())
runpy.run_module(sys.argv.pop(1), run_name="__main__", alter_sys=True)
"""


def verify(options):
    manifest = release.MANIFEST
    with tempfile.TemporaryDirectory(prefix="astra-check-") as tmp:
        work = Path(tmp).resolve()
        archive = release.DEFAULT
        if not os.path.lexists(archive) and all(k == v for k, v in manifest.items()):
            # An extracted source distribution doesn't carry a ZIP of itself.
            archive = work / archive.name
            release.package(release.ROOT, archive)
        target = work / "unpacked"
        _extract(archive, target, manifest)
        _reports(target / "demo-report")
        print(f"OK  {archive.name} · {len(manifest)} 个文件，已核对内容和报告链接", flush=True)
        env = dict(os.environ, PYTHONUTF8="1", PYTHONNOUSERSITE="1")
        env.pop("PYTHONPATH", None)
        python = [sys.executable, "-I", "-B", "-X", "utf8", "-c", _RUN]
        for cmd in (["unittest", "discover", "-p", "test_astra*.py"],
                    ["demo", "--out", "replay", *options]):
            # The full Windows suite can take over five minutes on a busy host.
            limit = 900 if cmd[0] == "unittest" else 300
            subprocess.run(python + cmd, cwd=target, env=env, check=True, timeout=limit)
        _reports(target / "replay")
        print("PASS  解压目录中的 Python 测试、演示回放和报告链接验证通过")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-tests", action="store_true", help="在 Windows 编译并运行示例 C# 测试")
    parser.add_argument("--tokens", action="store_true", help="使用本地缓存的 o200k_base 词表")
    args = parser.parse_args()
    options = (["--run-tests"] if args.run_tests else []) + (["--tokens"] if args.tokens else [])
    try:
        verify(options)
    except (OSError, BadZipFile, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"FAIL  发布包复验失败 · {exc}\n")


if __name__ == "__main__":
    main()
