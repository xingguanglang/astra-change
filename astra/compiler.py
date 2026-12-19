"""Optional Roslyn evidence. Compile only the shipped helper, never the project."""
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


_HELPER = Path(__file__).resolve().parent / "roslyn" / "Bindings.cs"
_FRAMEWORK = ("mscorlib", "System", "System.Core", "System.Web.Extensions", "netstandard")
_REFERENCES = ("Microsoft.CodeAnalysis", "Microsoft.CodeAnalysis.CSharp",
               "System.Collections.Immutable", "System.Memory")
_RUNTIME = _REFERENCES + (
    "System.Buffers", "System.Numerics.Vectors", "System.Reflection.Metadata",
    "System.Runtime.CompilerServices.Unsafe", "System.Text.Encoding.CodePages",
    "System.Threading.Tasks.Extensions",
)


def _folder(csidl):
    # Use Windows special folders, independent of the caller's PATH, TMP and cwd.
    buf = ctypes.create_unicode_buffer(260)
    shell = ctypes.WinDLL("shell32", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    if shell.SHGetFolderPathW(None, csidl, None, 0, buf) != 0:
        raise ValueError("无法定位 Windows 系统目录。")
    return Path(buf.value)


def _trusted(path):
    if (not path.is_absolute() or not path.drive.endswith(":") or ".." in path.parts
            or any(p.is_symlink() or p.is_junction() for p in (path, *path.parents))):
        raise ValueError(f"Roslyn 需要本机可信的非链接绝对路径。{path}")
    return path


def _locate(roslyn):
    if os.name != "nt":
        raise ValueError("此功能仅支持 Windows 上的 Visual Studio 2022 Roslyn 4.14。")
    if roslyn is not None:
        candidates = [_trusted(Path(roslyn))]
    else:
        bases = (_folder(0x2A), _folder(0x26))  # Program Files (x86), Program Files
        candidates = [
            base / "Microsoft Visual Studio/2022" / edition / "MSBuild/Current/Bin/Roslyn"
            for edition in ("BuildTools", "Community", "Professional", "Enterprise")
            for base in bases
        ]
    for folder in candidates:
        if (folder / "csc.exe").is_file():
            return _trusted(folder / "csc.exe")
    raise ValueError("未找到 Visual Studio 2022 的 csc.exe。请安装 Build Tools 和 Roslyn 4.14。")


def _run(args, work, env, payload=b""):
    try:
        result = subprocess.run(args, cwd=work, env=env, input=payload, capture_output=True,
                                timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"Roslyn 超时，{Path(args[0]).name} 超过 60 秒。") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout)[:1600].decode("utf-8", "replace").strip()
        raise ValueError(f"Roslyn {Path(args[0]).name} 退出码 {result.returncode}。{detail}")
    return result.stdout


def _environment(work):
    win = _folder(0x24)
    return dict(SystemRoot=str(win), WINDIR=str(win), PATH=str(win / "System32"),
                TEMP=str(work), TMP=str(work))


def _check_version(csc, work):
    version = _run([str(csc), "-noconfig", "-version"], work, _environment(work))
    if not version.startswith(b"4.14."):
        raise ValueError("此功能需要 Roslyn 4.14。请检查 Visual Studio 2022 的版本。")


def probe():
    """Locate the supported version without compiling the helper or reading project data."""
    csc = _locate(None)
    with tempfile.TemporaryDirectory(prefix="astra-probe-", dir=_trusted(_folder(0x1C))) as d:
        _check_version(csc, Path(d))
    return csc


def _execute(csc, work, payload):
    _check_version(csc, work)
    framework = _folder(0x24) / "Microsoft.NET/Framework64/v4.0.30319"
    env = _environment(work)
    cmd = [str(csc), "-noconfig"]
    for name in _RUNTIME:
        dll = _trusted(csc.parent / f"{name}.dll")
        shutil.copyfile(dll, work / dll.name)
    # The VS toolset pins its framework assembly versions with binding redirects.
    shutil.copyfile(_trusted(csc.with_suffix(".exe.config")), work / "Bindings.exe.config")
    shutil.copyfile(_trusted(_HELPER), work / "Bindings.cs")
    refs = [framework / f"{name}.dll" for name in _FRAMEWORK]
    refs += [work / f"{name}.dll" for name in _REFERENCES]
    exe = work / "Bindings.exe"
    _run([*cmd, "-nostdlib+", "-nologo", "-utf8output", "-codepage:65001", "-target:exe",
          f"-out:{exe}", *(f"-r:{p}" for p in refs), "Bindings.cs"], work, env)
    return _run([str(exe)], work, env, payload)


def analyze(sources: dict[str, str], roslyn: Path | None = None) -> dict:
    """The optional override must be an explicitly trusted local Roslyn installation."""
    try:
        csc = _locate(roslyn)
        files = [{"path": p, "text": s} for p, s in sorted(sources.items())]
        payload = json.dumps({"files": files}, ensure_ascii=False).encode("utf-8")
        with tempfile.TemporaryDirectory(prefix="astra-roslyn-", dir=_trusted(_folder(0x1C))) as d:
            raw = _execute(csc, Path(d), payload)
    except OSError as exc:
        raise ValueError(f"无法运行 Roslyn，请检查 Windows 安装和依赖文件。{exc}") from exc
    try:
        result = json.loads(raw.decode("utf-8-sig"))
    except ValueError as exc:
        raise ValueError("Roslyn 助手未返回有效的 UTF-8 JSON。") from exc
    if not (isinstance(result, dict) and isinstance(result.get("bindings"), list)
            and isinstance(result.get("diagnostics"), list)
            and all(type(result.get(k)) is int and result[k] >= 0
                    for k in ("errors", "unbound", "external"))):
        raise ValueError("Roslyn 助手返回的分析结果格式不完整。")
    return result
