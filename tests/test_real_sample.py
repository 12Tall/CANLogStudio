"""Regression against the real EVCC sample (spec section 9).

The original file is not committed. Put it at
``tests/data/261213EVCC第一次.blf`` (or set CANLOGSTUDIO_SAMPLE) to run.
"""

import os
from pathlib import Path

import can
import pytest

from core import ascii_extract as ax
from core.converter import AsciiOptions, ConvertOptions, convert_file
from core.readers import BlfLogReader

SAMPLE = Path(os.environ.get("CANLOGSTUDIO_SAMPLE", Path(__file__).parent / "data" / "261213EVCC第一次.blf"))
pytestmark = pytest.mark.skipif(not SAMPLE.exists(), reason="real EVCC sample not available")


def test_sample_statistics():
    r = BlfLogReader(SAMPLE)
    msgs = list(r)
    r.close()
    assert SAMPLE.stat().st_size == 6460
    assert r.start_time.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] == "2026-12-13 12:03:21.773"
    assert len(msgs) == 880
    assert sum(m.channel == 0 for m in msgs) == 668
    assert sum(m.channel == 1 for m in msgs) == 212
    assert sum(not m.is_extended_id for m in msgs) == 68
    assert all(m.is_rx for m in msgs) and not any(m.is_fd for m in msgs)
    assert abs(msgs[-1].timestamp - msgs[0].timestamp - 30.1602) < 1e-6
    assert sum(r.skipped_summary().values()) == 1  # the type-115 object


def test_sample_to_asc(tmp_path):
    res = convert_file(SAMPLE, ConvertOptions(output_format="asc", output_dir=tmp_path))
    assert res.status == "success" and res.messages_written == 880
    text = res.outputs[0].read_text(encoding="ascii")
    assert text.splitlines()[0] == "date Sun Dec 13 12:03:21.773 2026"
    assert "0.000000 1  EA80000x        Rx   d 8 5B 30 30 3A 30 30 3A 30" in text
    src = list(can.BLFReader(str(SAMPLE)))
    out = list(can.ASCReader(str(res.outputs[0]), relative_timestamp=True))
    assert len(out) == 880
    t0 = src[0].timestamp - out[0].timestamp
    assert max(abs((a.timestamp - t0) - b.timestamp) for a, b in zip(src, out)) <= 1e-6


def test_sample_ascii_extract(tmp_path):
    key = ax.GroupKey(1, 0x0EA80000, True, True)
    res = convert_file(SAMPLE, ConvertOptions(output_format="txt", output_dir=tmp_path, ascii=AsciiOptions(groups=[key])))
    assert res.messages_written == 538
    assert res.outputs[0].read_bytes().startswith(b"[00:00:00.149]# bms :OFF_SIZE_CHABMS_ITEM[176]all[200]\r\n")
