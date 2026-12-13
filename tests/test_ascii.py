from pathlib import Path

import can
import pytest

from core import ascii_extract as ax
from core.converter import AsciiOptions, ConvertOptions, convert_file
from fixtures import EVCC_TEXT_HEAD, make_evcc_like_blf, write_blf

KEY = ax.GroupKey(channel=1, arbitration_id=0x0EA80000, is_extended=True, is_rx=True)


@pytest.fixture()
def evcc(tmp_path: Path) -> Path:
    return make_evcc_like_blf(tmp_path / "261213EVCC第一次.blf")


def test_spec_9_3_first_seven_frames(evcc: Path, tmp_path: Path):
    """CAN1 / 0x0EA80000x: 538 frames; first 7 give the reference line + CRLF."""
    res = convert_file(
        evcc,
        ConvertOptions(output_format="txt", output_dir=tmp_path / "o", ascii=AsciiOptions(groups=[KEY])),
    )
    assert res.status == "success", res.error
    assert len(res.outputs) == 1
    raw = res.outputs[0].read_bytes()
    assert raw.startswith(EVCC_TEXT_HEAD)
    assert res.messages_written == 538


def test_groups_are_not_mixed(evcc: Path, tmp_path: Path):
    from core.readers import open_log

    r = open_log(evcc)
    groups = ax.scan_groups(r)
    r.close()
    assert groups[KEY] == 538
    assert len(groups) == 6
    res = convert_file(evcc, ConvertOptions(output_format="txt", output_dir=tmp_path / "all"))
    assert len(res.outputs) == 6
    assert sum(1 for o in res.outputs if "0EA80000x" in o.name) == 1


def test_escape_roundtrip():
    data = bytes(range(256)) + b"\r\n\\x41"
    text = ax.escape_bytes(data)
    assert "\\xFF" in text and "\\x00" in text
    assert ax.unescape_text(text) == data


def test_padding_rules():
    assert ax.strip_padding(b"ab\x00\x00", ax.PAD_00) == b"ab"
    assert ax.strip_padding(b"ab\xff\x00", ax.PAD_00) == b"ab\xff"
    assert ax.strip_padding(b"ab\xff\x00\xff", ax.PAD_BOTH) == b"ab"
    assert ax.strip_padding(b"ab\xff\x00", ax.PAD_NONE) == b"ab\xff\x00"


def test_crlf_split_across_frames_and_timestamps():
    sink = ax.TextSink(timestamps=True)
    out = sink.feed(b"one\r", 1.0) + sink.feed(b"\ntwo\nthr", 2.0) + sink.feed(b"ee\xff", 3.0)
    assert out == "[1.000000] one\r\n[2.000000] two\n[2.000000] three\\xFF"


def test_default_keeps_ff_and_00(tmp_path: Path):
    p = tmp_path / "pad.blf"
    msgs = [
        can.Message(timestamp=0.1, arbitration_id=0x7E8, is_extended_id=False, data=b"AB\x00\xff", channel=0),
        can.Message(timestamp=0.2, arbitration_id=0x7E8, is_extended_id=False, data=b"C\n\xff\xff", channel=0),
        can.Message(timestamp=0.3, arbitration_id=0x7E8, is_extended_id=False, data=b"ZZ", channel=0, is_rx=False),
    ]
    write_blf(p, msgs, None)
    res = convert_file(p, ConvertOptions(output_format="txt", output_dir=tmp_path / "a"))
    names = sorted(o.name for o in res.outputs)
    assert names == ["pad_CAN1_7E8_Rx.txt", "pad_CAN1_7E8_Tx.txt"]  # directions not mixed
    rx = (tmp_path / "a" / "pad_CAN1_7E8_Rx.txt").read_text(encoding="utf-8")
    assert rx == "AB\\x00\\xFFC\n\\xFF\\xFF"
    res = convert_file(
        p,
        ConvertOptions(output_format="txt", output_dir=tmp_path / "b",
                       ascii=AsciiOptions(pad_rule=ax.PAD_BOTH, raw_binary=True)),
    )
    assert (tmp_path / "b" / "pad_CAN1_7E8_Rx.bin").read_bytes() == b"ABC\n"


def test_hex_preview():
    s = ax.hex_preview(b"Hello\x00", 16)
    assert s.startswith("00000000  48 65 6C 6C 6F 00") and s.endswith("Hello.")
