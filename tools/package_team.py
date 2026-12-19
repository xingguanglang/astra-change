"""Build the standalone Astra Team zipapp with Python 3.12+ and no third-party packages."""
import argparse
from io import BytesIO
import os
from pathlib import Path
import stat
import sys
from tempfile import NamedTemporaryFile
from zipfile import ZIP_STORED, ZipFile, ZipInfo

if __package__:
    from .package_astra import _check_path, _read
else:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).absolute().parent))
    from package_astra import _check_path, _read


ROOT = Path(__file__).absolute().parents[1]
DEFAULT = ROOT / "dist" / "astra-team.pyz"
FILES = (
    "LICENSE",
    "astra/__init__.py",
    "astra/storage.py",
    "astra/team.py",
    "astra/team_cli.py",
    "astra/team_connect.py",
    "astra/team_entry.py",
    "astra/team_mcp.py",
    "astra/team_merge.py",
    "astra/team_verify.py",
    "astra/team_unittest.py",
)
ENTRY = b"from astra.team_entry import main\n\nraise SystemExit(main())\n"


def build(out: Path) -> None:
    """Validate the complete allowlist before replacing an existing artifact."""
    out = out.absolute()
    if out.suffix.lower() != ".pyz":
        raise ValueError("The Astra Team output must have a .pyz extension.")
    _check_path(out)
    contents = BytesIO()
    with ZipFile(contents, "w") as archive:
        for name in sorted((*FILES, "__main__.py")):
            data = ENTRY if name == "__main__.py" else _read(ROOT, name)
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            # Avoid depending on the host zlib build for either bytes or imports.
            archive.writestr(info, data, ZIP_STORED)
    out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=out.parent, delete_on_close=False) as tmp:
        tmp.write(contents.getbuffer())
        tmp.close()
        os.replace(tmp.name, out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT, help="Destination .pyz file")
    args = parser.parse_args()
    try:
        build(args.out)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{args.out} ({len(FILES) + 1} files)")


if __name__ == "__main__":
    main()
