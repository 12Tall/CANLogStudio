"""Copy license files of the bundled third-party packages into LICENSES/.

Run before packaging so the distributed binaries carry the license texts of
exactly the versions that were bundled.
"""

from __future__ import annotations

import shutil
import sys
from importlib import metadata
from pathlib import Path

PACKAGES = [
    "PySide6-Essentials",
    "shiboken6",
    "python-can",
    "packaging",
    "typing_extensions",
    "wrapt",
    "Nuitka",
]
PREFIXES = ("license", "licence", "copying", "notice")
STATIC = Path(__file__).resolve().parent.parent / "third_party_licenses"

out = Path(__file__).resolve().parent.parent / "LICENSES"
shutil.rmtree(out, ignore_errors=True)
out.mkdir()
missing = []
for pkg in PACKAGES:
    try:
        dist = metadata.distribution(pkg)
    except metadata.PackageNotFoundError:
        missing.append(pkg)
        continue
    target = out / f"{dist.metadata['Name']}-{dist.version}"
    found = 0
    for f in dist.files or []:
        low = f.name.lower()
        if low.startswith(PREFIXES) and not low.endswith((".py", ".pyc", ".pyi", ".so", ".dll", ".pyd")):
            src = Path(f.locate())
            if src.is_file() and src.stat().st_size < 2_000_000:
                target.mkdir(exist_ok=True)
                shutil.copy2(src, target / f"{f.parent.name}_{f.name}.txt".replace("/", "_"))
                found += 1
    lic = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
    target.mkdir(exist_ok=True)
    (target / "METADATA_LICENSE.txt").write_text(
        f"{dist.metadata['Name']} {dist.version}\nLicense: {lic[:500]}\nHome: {dist.metadata.get('Home-page') or ''}\n",
        encoding="utf-8",
    )
    print(f"{pkg} {dist.version}: {found} license file(s)")
# Full texts of LGPL-3.0 / GPL-3.0 (Qt, PySide6, python-can) and Apache-2.0 (Nuitka runtime)
for f in STATIC.glob("*.txt"):
    shutil.copy2(f, out / f.name)
shutil.copy2(out.parent / "THIRD_PARTY_NOTICES.md", out / "THIRD_PARTY_NOTICES.md")
if missing:
    print("not installed (skipped):", ", ".join(missing))
sys.exit(0)
