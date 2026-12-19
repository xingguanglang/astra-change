"""Local, atomic UTF-8 reports and coordination records."""
import os
import tempfile


def write_output(path, extension, data):
    """Replace a report atomically. Never overwrite a linked file in place."""
    path = path.absolute()
    if path.suffix.lower() != extension:
        raise ValueError(f"输出文件必须使用 {extension} 扩展名。")
    if any(p.is_symlink() or p.is_junction() for p in (path, *path.parents)):
        raise ValueError("输出路径不能包含链接。")
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("输出文件必须是普通文件，不能包含硬链接。")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as tmp:
        tmp.write(data.encode("utf-8"))
        tmp.close()
        os.replace(tmp.name, path)
