"""Regression check of a packaged binary (standalone or onefile).

    python scripts/smoke_test.py path/to/CANLogStudio[.exe] [--gui]

Creates the synthetic EVCC-like BLF, converts it with the *packaged* binary
through its headless CLI and verifies the outputs against the spec numbers.
With --gui it also starts the GUI offscreen for a couple of seconds.
"""

from __future__ import annotations

import csv
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from fixtures import EVCC_TEXT_HEAD, make_coverage_blf, make_evcc_like_blf  # noqa: E402


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    print("$", " ".join(map(str, cmd)), flush=True)
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, **kw)
    print(p.stdout[-3000:])
    if p.stderr:
        print("stderr:", p.stderr[-3000:])
    return p


def main() -> int:
    exe = Path(sys.argv[1]).resolve()
    gui = "--gui" in sys.argv
    assert exe.exists(), exe
    with tempfile.TemporaryDirectory(prefix="cls 冒烟 テスト ") as d:
        d = Path(d)
        src = make_evcc_like_blf(d / "261213EVCC第一次.blf")
        cov = make_coverage_blf(d / "coverage.blf")
        out = d / "输出"

        p = run([str(exe), "--version"])
        assert p.returncode == 0 and "CAN Log Studio" in p.stdout, "version failed"

        p = run([str(exe), "--convert", str(src), str(cov), "--to", "asc", "--out", str(out)])
        assert p.returncode == 0, "asc conversion failed"
        asc = (out / "261213EVCC第一次.asc").read_text(encoding="ascii")
        lines = asc.splitlines()
        assert lines[0] == "date Sun Dec 13 12:03:21.773 2026", lines[0]
        frames = [ln for ln in lines if ln.split()[1:2] in (["1"], ["2"]) and " d " in ln]
        assert len(frames) == 880, len(frames)
        assert frames[0].split()[:3] == ["0.000000", "1", "EA80000x"], frames[0]
        assert "CANFD" in (out / "coverage.asc").read_text(encoding="ascii")

        p = run([str(exe), "--convert", str(out / "261213EVCC第一次.asc"), "--to", "blf", "--out", str(out / "blf")])
        assert p.returncode == 0, "asc->blf failed"
        assert (out / "blf" / "261213EVCC第一次.blf").read_bytes()[:4] == b"LOGG"

        p = run([str(exe), "--convert", str(src), "--to", "csv", "--csv-bom", "--out", str(out)])
        assert p.returncode == 0
        rows = list(csv.reader((out / "261213EVCC第一次.csv").read_text(encoding="utf-8-sig").splitlines()))
        assert len(rows) == 881, len(rows)

        p = run([str(exe), "--convert", str(src), "--to", "txt", "--groups", "1:0EA80000x:Rx", "--out", str(out)])
        assert p.returncode == 0
        txt = (out / "261213EVCC第一次_CAN1_0EA80000x_Rx.txt").read_bytes()
        assert txt.startswith(EVCC_TEXT_HEAD), txt[:80]

        bad = d / "坏文件.blf"
        bad.write_bytes(b"LOGG" + b"\x00" * 10)
        p = run([str(exe), "--convert", str(bad), "--to", "asc", "--out", str(out)])
        assert p.returncode == 1 and "失败" in p.stdout, "corrupt file not reported"

        if gui:
            env = dict(os.environ, CANLOGSTUDIO_SMOKE_TEST="1")
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
            p = run([str(exe)], env=env)
            assert p.returncode == 0, f"GUI exited with {p.returncode}"
    print("SMOKE TEST PASSED", exe)
    return 0


if __name__ == "__main__":
    sys.exit(main())
