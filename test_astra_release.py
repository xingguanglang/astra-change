"""Release boundaries and clean-environment contracts."""
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest
from zipfile import ZipFile

from astra import __version__
from tools import package_astra as release
from tools.verify_release import _extract


class ReleaseContract(unittest.TestCase):
    def test_installed_metadata_and_version_agree(self):
        config = tomllib.loads((release.ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(config["project"]["version"], __version__)
        self.assertEqual(release.DEFAULT.name, f"astra-{__version__}.zip")
        self.assertEqual(config["project"]["license"], "MIT")
        text = subprocess.check_output([sys.executable, "-S", "-m", "astra", "--version"])
        self.assertEqual(text.decode().strip(), "astra " + __version__)

    def test_doctor_without_site_packages(self):
        proc = subprocess.run([sys.executable, "-S", "-m", "astra", "doctor", "--json"],
                              capture_output=True)
        self.assertEqual(proc.returncode, 1, proc.stderr.decode())
        self.assertEqual(json.loads(proc.stdout)["checks"]["tree-sitter"]["status"], "missing")

    def test_entrypoints_and_links_ship_together(self):
        entries = set(release.MANIFEST)
        self.assertIn("LICENSE", entries)
        self.assertTrue(all(str(p.relative_to(release.ROOT).as_posix()) in entries
                            for p in (release.ROOT / "astra").glob("*.py")))
        self.assertTrue(all(p.name in entries for p in release.ROOT.glob("test_astra*.py")))
        self.assertFalse(any(p.startswith(("results/", ".git/", "dist/", ".venv/")) for p in entries))
        for name in sorted(entries):
            if not name.endswith(".md"):
                continue
            source = release.ROOT / name
            content = source.read_text(encoding="utf-8")
            for url in re.findall(r"\]\(([^)\s]+)\)", content):
                path = url.split("#", 1)[0]
                if not path or "://" in path or path.startswith("mailto:"):
                    continue
                target = (source.parent / path).resolve().relative_to(release.ROOT.resolve())
                self.assertIn(target.as_posix(), entries, (name, url))
                self.assertTrue((release.ROOT / target).is_file(), (name, url))

    def test_unexpected_archive_entry_is_rejected_before_extract(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            original = root / "source.zip"
            with ZipFile(original, "w") as archive:
                archive.writestr("../outside", "unexpected")
            with self.assertRaises(ValueError):
                _extract(original, root / "unpacked", {"README.md": "README.md"})
            self.assertFalse((root / "outside").exists())
