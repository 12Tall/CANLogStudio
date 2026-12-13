from __future__ import annotations

import csv
import datetime as dt
import threading
from pathlib import Path

import can
import pytest

from core.converter import (
    CONFLICT_OVERWRITE,
    CONFLICT_RENAME,
    CONFLICT_SKIP,
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_SKIPPED,
    STATUS_SUCCESS,
    ConvertOptions,
    collect_inputs,
    convert_file,
)
from core.message_filter import MessageFilter
from core.readers import AscLogReader, BlfLogReader, open_log
from core.writers import CSV_COLUMNS
from fixtures import (
    EVCC_START,
    coverage_messages,
    evcc_messages,
    make_coverage_blf,
    make_evcc_like_blf,
)


@pytest.fixture()
def evcc(tmp_path: Path) -> Path:
    return make_evcc_like_blf(tmp_path / "261213EVCC第一次.blf")


@pytest.fixture()
def coverage(tmp_path: Path) -> Path:
    return make_coverage_blf(tmp_path / "coverage.blf")


def read_all(path: Path) -> list[can.Message]:
    r = open_log(path)
    try:
        return list(r)
    finally:
        r.close()


def assert_same_frames(a: list[can.Message], b: list[can.Message], tol: float) -> None:
    assert len(a) == len(b)
    for i, (x, y) in enumerate(zip(a, b)):
        ctx = f"frame {i}: {x} vs {y}"
        assert x.channel == y.channel, ctx
        assert x.is_error_frame == y.is_error_frame, ctx
        assert x.is_rx == y.is_rx, ctx
        assert abs(x.timestamp - y.timestamp) <= tol, ctx
        if x.is_error_frame:
            continue
        assert x.arbitration_id == y.arbitration_id, ctx
        assert x.is_extended_id == y.is_extended_id, ctx
        assert x.is_remote_frame == y.is_remote_frame, ctx
        assert x.is_fd == y.is_fd, ctx
        assert x.dlc == y.dlc, ctx
        if x.is_fd:
            assert x.bitrate_switch == y.bitrate_switch, ctx
            assert x.error_state_indicator == y.error_state_indicator, ctx
        if not x.is_remote_frame:
            assert bytes(x.data) == bytes(y.data), ctx


# ---------------------------------------------------------------- EVCC regression (spec 9.1/9.2)
def test_blf_reader_matches_sample_statistics(evcc: Path):
    r = BlfLogReader(evcc)
    msgs = list(r)
    r.close()
    assert r.start_time == EVCC_START
    assert len(msgs) == 880
    assert sum(1 for m in msgs if m.channel == 0) == 668
    assert sum(1 for m in msgs if m.channel == 1) == 212
    assert sum(1 for m in msgs if not m.is_extended_id) == 68
    assert sum(1 for m in msgs if m.is_extended_id) == 812
    assert all(m.is_rx for m in msgs)
    assert not any(m.is_fd for m in msgs)
    dlcs = {}
    for m in msgs:
        dlcs[m.dlc] = dlcs.get(m.dlc, 0) + 1
    assert dlcs == {3: 22, 4: 131, 8: 727}
    assert abs((msgs[-1].timestamp - msgs[0].timestamp) - 30.1602) < 1e-9
    assert r.skipped_summary() == {"type 115 (EVENT_COMMENT / vendor object)": 1}


def test_blf_to_asc_regression(evcc: Path, tmp_path: Path):
    res = convert_file(evcc, ConvertOptions(output_format="asc", output_dir=tmp_path / "out"))
    assert res.status == STATUS_SUCCESS, res.error
    assert res.messages_written == 880
    out = res.outputs[0]
    assert out.name == "261213EVCC第一次.asc"
    text = out.read_text(encoding="ascii")
    lines = text.splitlines()
    assert lines[0] == "date Sun Dec 13 12:03:21.773 2026"
    assert lines[1].split() == ["base", "hex", "timestamps", "absolute"]
    assert "Begin Triggerblock Sun Dec 13 12:03:21.773 2026" in lines
    assert lines[-1] == "End TriggerBlock"
    first = next(line for line in lines if "EA80000x" in line).split()
    assert first == ["0.000000", "1", "EA80000x", "Rx", "d", "8", "5B", "30", "30", "3A", "30", "30", "3A", "30"]
    assert "\r\n" in out.read_bytes().decode("ascii")  # Windows line endings like Vector tools
    # Frame-by-frame comparison (1 us tolerance), checked with python-can's own ASC reader too.
    src = evcc_messages()
    ours = read_all(out)
    assert_same_frames(src, ours, tol=1e-6)
    pc = list(can.ASCReader(str(out), relative_timestamp=True))
    assert len(pc) == 880
    assert all(abs(a.timestamp - b.timestamp) <= 1e-6 for a, b in zip(src, pc))
    # The known limitation is reported, not hidden.
    assert res.skipped_objects and sum(res.skipped_objects.values()) == 1


def test_asc_to_blf_roundtrip_keeps_time_base(evcc: Path, tmp_path: Path):
    asc = convert_file(evcc, ConvertOptions(output_format="asc", output_dir=tmp_path / "a")).outputs[0]
    res = convert_file(asc, ConvertOptions(output_format="blf", output_dir=tmp_path / "b"))
    assert res.status == STATUS_SUCCESS, res.error
    r = BlfLogReader(res.outputs[0])
    msgs = list(r)
    r.close()
    assert r.start_time == EVCC_START
    assert_same_frames(evcc_messages(), msgs, tol=1e-6)
    # python-can reads it too
    assert len(list(can.BLFReader(str(res.outputs[0])))) == 880


def test_csv_export(evcc: Path, tmp_path: Path):
    res = convert_file(evcc, ConvertOptions(output_format="csv", output_dir=tmp_path, csv_bom=True))
    assert res.status == STATUS_SUCCESS
    raw = res.outputs[0].read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))
    assert list(rows[0].keys()) == CSV_COLUMNS
    assert len(rows) == 880
    assert rows[0]["timestamp"] == "2026-12-13 12:03:21.773000"
    assert rows[0]["arbitration_id"] == "0x0EA80000"
    assert rows[0]["channel"] == "1"
    assert rows[0]["data"] == "5B 30 30 3A 30 30 3A 30"
    assert rows[0]["direction"] == "Rx"
    assert float(rows[-1]["relative_time_s"]) == pytest.approx(30.1602, abs=1e-9)


# ---------------------------------------------------------------- coverage beyond the sample
@pytest.mark.parametrize("chain", [("asc",), ("blf",), ("asc", "blf"), ("blf", "asc")])
def test_fd_remote_error_tx_multichannel_roundtrip(coverage: Path, tmp_path: Path, chain):
    src = coverage_messages()
    cur = coverage
    for i, fmt in enumerate(chain):
        res = convert_file(cur, ConvertOptions(output_format=fmt, output_dir=tmp_path / f"s{i}"))
        assert res.status == STATUS_SUCCESS, res.error
        cur = res.outputs[0]
    assert_same_frames(src, read_all(cur), tol=1e-6)


def test_asc_fd_line_layout(coverage: Path, tmp_path: Path):
    out = convert_file(coverage, ConvertOptions(output_format="asc", output_dir=tmp_path)).outputs[0]
    lines = out.read_text().splitlines()
    fd = next(line for line in lines if "CANFD" in line and "456" in line).split()
    # time CANFD ch dir id brs esi dlc len data...
    assert fd[1:8] == ["CANFD", "1", "Rx", "456", "1", "0", "9"]
    assert fd[8] == "12"
    assert any(line.split()[1:3] == ["1", "ErrorFrame"] for line in lines)
    rem = next(line for line in lines if "7FF" in line).split()
    assert rem[2:6] == ["7FF", "Rx", "r", "4"]
    tx = next(line for line in lines if "1ABCDEF0x" in line).split()
    assert tx[1] == "2" and tx[3] == "Tx"


# ---------------------------------------------------------------- filters keep the time base
def test_filter_does_not_reset_time_base(evcc: Path, tmp_path: Path):
    flt = MessageFilter.from_text(ids="EA80000x", channels="1", time_start=10, time_end=20)
    res = convert_file(evcc, ConvertOptions(output_format="asc", output_dir=tmp_path, filter=flt))
    assert res.status == STATUS_SUCCESS
    msgs = read_all(res.outputs[0])
    expected = [
        m for m in evcc_messages()
        if m.channel == 0 and m.arbitration_id == 0x0EA80000 and 10 <= m.timestamp <= 20
    ]
    assert len(msgs) == len(expected) > 0
    assert_same_frames(expected, msgs, tol=1e-6)
    assert msgs[0].timestamp >= 10  # not shifted back to 0
    assert "ID=EA80000x" in res.filter_description


# ---------------------------------------------------------------- batch / file handling (spec 3.2, 8.5)
def test_same_name_is_auto_numbered(evcc: Path, tmp_path: Path):
    opts = ConvertOptions(output_format="asc", output_dir=tmp_path / "o")
    a = convert_file(evcc, opts).outputs[0]
    b = convert_file(evcc, opts).outputs[0]
    assert a.name == "261213EVCC第一次.asc"
    assert b.name == "261213EVCC第一次 (1).asc"


def test_skip_and_overwrite(evcc: Path, tmp_path: Path):
    out = tmp_path / "o"
    convert_file(evcc, ConvertOptions(output_format="csv", output_dir=out))
    skipped = convert_file(evcc, ConvertOptions(output_format="csv", output_dir=out, conflict=CONFLICT_SKIP))
    assert skipped.status == STATUS_SKIPPED and not skipped.outputs
    target = out / "261213EVCC第一次.csv"
    target.write_text("old")
    ow = convert_file(evcc, ConvertOptions(output_format="csv", output_dir=out, conflict=CONFLICT_OVERWRITE))
    assert ow.status == STATUS_SUCCESS and ow.outputs == [target]
    assert target.read_text(encoding="utf-8").startswith("timestamp,")


def test_never_overwrites_input(evcc: Path, tmp_path: Path):
    asc = convert_file(evcc, ConvertOptions(output_format="asc", output_dir=tmp_path / "x")).outputs[0]
    before = asc.read_bytes()
    res = convert_file(asc, ConvertOptions(output_format="asc", conflict=CONFLICT_OVERWRITE))
    assert res.status == STATUS_FAILED
    assert "相同" in res.error
    assert asc.read_bytes() == before
    renamed = convert_file(asc, ConvertOptions(output_format="asc", conflict=CONFLICT_RENAME))
    assert renamed.status == STATUS_SUCCESS and renamed.outputs[0] != asc
    assert asc.read_bytes() == before


def test_cancel_removes_partial_output(tmp_path: Path):
    from fixtures import write_blf

    big = tmp_path / "big.blf"
    msgs = [can.Message(timestamp=i * 1e-4, arbitration_id=i & 0x7FF, data=b"\x00" * 8, channel=0) for i in range(20000)]
    write_blf(big, msgs, dt.datetime(2026, 1, 1))
    ev = threading.Event()

    def progress(frac, n):
        if n >= 4000:
            ev.set()

    res = convert_file(big, ConvertOptions(output_format="asc", output_dir=tmp_path / "o"), progress=progress, cancel=ev)
    assert res.status == STATUS_CANCELLED
    assert list((tmp_path / "o").iterdir()) == []


def test_corrupt_and_unknown_files_fail_cleanly(evcc: Path, tmp_path: Path):
    bad = tmp_path / "bad.blf"
    data = evcc.read_bytes()
    bad.write_bytes(data[:200] + b"\x00garbage" * 50)
    unknown = tmp_path / "x.blk"
    unknown.write_bytes(b"\x01\x02\x03\x04" * 100)
    out = tmp_path / "o"
    results = [convert_file(p, ConvertOptions(output_format="asc", output_dir=out)) for p in (bad, unknown, evcc)]
    assert results[0].status == STATUS_FAILED
    assert results[1].status == STATUS_FAILED and "格式" in results[1].error
    assert results[2].status == STATUS_SUCCESS  # later files still convert
    assert sorted(p.name for p in out.iterdir()) == ["261213EVCC第一次.asc"]


def test_unicode_and_space_paths(evcc: Path, tmp_path: Path):
    d = tmp_path / "日本語 フォルダ" / "中文 目录"
    d.mkdir(parents=True)
    p = d / "試験 ログ.blf"
    p.write_bytes(evcc.read_bytes())
    res = convert_file(p, ConvertOptions(output_format="asc"))
    assert res.status == STATUS_SUCCESS
    assert res.outputs[0] == d / "試験 ログ.asc"


def test_collect_inputs_dedupes_and_expands_dirs(evcc: Path, tmp_path: Path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.asc").write_text("date Sun Dec 13 12:03:21.773 2026\n")
    (tmp_path / "sub" / "ignore.txt").write_text("x")
    got = collect_inputs([tmp_path, evcc, evcc])
    names = [p.name for p in got]
    assert names.count("261213EVCC第一次.blf") == 1
    assert "a.asc" in names and "ignore.txt" not in names


def test_asc_reader_header_time(tmp_path: Path):
    p = tmp_path / "h.asc"
    p.write_text(
        "date Sun Dec 13 12:03:21.773 2026\nbase hex  timestamps absolute\ninternal events logged\n"
        "Begin Triggerblock Sun Dec 13 12:03:21.773 2026\n   0.000000 Start of measurement\n"
        "   0.000300 1  EA80000x        Rx   d 8 5B 30 30 3A 30 30 3A 30\nEnd TriggerBlock\n"
    )
    r = AscLogReader(p)
    msgs = list(r)
    r.close()
    assert r.start_time == EVCC_START
    assert len(msgs) == 1 and abs(msgs[0].timestamp - 0.0003) < 1e-12
