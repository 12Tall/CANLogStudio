# Third-party notices

CAN Log Studio bundles the following components in its packaged binaries.
Full license texts are shipped in the `LICENSES/` folder next to the program
(collected at build time by `scripts/collect_licenses.py`).

| Component | Version | License | Source |
|---|---|---|---|
| Qt for Python (PySide6-Essentials, shiboken6) | 6.12.1 | LGPL-3.0-only (or GPL-2.0/3.0) | https://code.qt.io/cgit/pyside/pyside-setup.git/ |
| Qt 6 libraries (bundled by PySide6) | 6.12.x | LGPL-3.0-only (or GPL) | https://code.qt.io/ |
| python-can | 4.6.1 | LGPL-3.0-only | https://github.com/hardbyte/python-can |
| wrapt | 1.17.3 | BSD-2-Clause | https://github.com/GrahamDumpleton/wrapt |
| packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | https://github.com/pypa/packaging |
| typing_extensions | 4.16.0 | PSF-2.0 | https://github.com/python/typing_extensions |
| CPython runtime | 3.12 | PSF-2.0 | https://www.python.org/ |
| Nuitka runtime (compiler output) | 4.4.3 | Apache-2.0 | https://github.com/Nuitka/Nuitka |

## LGPL compliance notes (please review before distribution)

* Qt/PySide6 and python-can are used unmodified. Their source code is available at the URLs above.
* The **standalone** (folder) build keeps the Qt and PySide6 shared libraries as separate files, so
  users can replace them with compatible versions. This is the recommended form for LGPL
  distribution.
* The **onefile** build packs everything into one executable that unpacks itself at start-up.
  python-can is compiled into the program by Nuitka in both builds. Whether this satisfies the
  LGPL relinking requirement for your distribution model should be confirmed by your legal team;
  if needed, the build can be changed to ship python-can as plain `.py` files.
* Offer the corresponding source of this program's build scripts (this repository) or a written
  offer together with binaries, as required by LGPL-3.0 section 4.
