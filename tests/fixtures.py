"""Synthetic test logs.

``make_evcc_like_blf`` reproduces the published statistics of the real EVCC
sample (spec section 9.1) so the regression checks can run without the
confidential original file:

* 880 CAN frames (object type 1): CAN1 668, CAN2 212
* standard 68, extended 812, all Rx, no CAN FD
* DLC 3 x22, 4 x131, 8 x727
* first-to-last span 30.160200 s, 1 ns timestamp unit
* one extra object of type 115
* CAN1 / 0x0EA80000x carries 538 frames of ASCII text starting with
  ``[00:00:00.149]# bms :OFF_SIZE_CHABMS_ITEM[176]all[200]\\r\\n``

It is *not* the real sample; when the real file is available put it in
``tests/data/`` (see tests/test_real_sample.py).
"""

from __future__ import annotations

import datetime as dt
import random
from pathlib import Path

import can
from can.io.blf import BLFWriter

EVCC_START = dt.datetime(2026, 12, 13, 12, 3, 21, 773000)
EVCC_TEXT_HEAD = b"[00:00:00.149]# bms :OFF_SIZE_CHABMS_ITEM[176]all[200]\r\n"
EVCC_SPAN_NS = 30_160_200_000


def _epoch(d: dt.datetime) -> float:
    return d.replace(tzinfo=dt.timezone.utc).timestamp()


def _ascii_stream(n_bytes: int) -> bytes:
    out = bytearray(EVCC_TEXT_HEAD)
    i = 0
    while len(out) < n_bytes:
        i += 1
        out += f"[00:00:{i // 10:02d}.{(i % 10) * 100:03d}]# evcc state={i % 7} soc={50 + i % 40}\r\n".encode()
    return bytes(out[:n_bytes])


def write_blf(path: Path, messages: list[can.Message], start: dt.datetime | None, extra_objects=()) -> None:
    """Write messages whose timestamps are offsets (s) from ``start``.

    ``extra_objects``: iterable of (obj_type, payload, offset_s) appended in
    timestamp order, for unsupported-object tests.
    """
    w = BLFWriter(str(path))
    w.start_timestamp = 0.0
    events = [(m.timestamp, 0, m) for m in messages] + [(t, 1, (ot, pl)) for ot, pl, t in extra_objects]
    events.sort(key=lambda e: (e[0], e[1]))
    last = 0.0
    for t, kind, obj in events:
        if kind == 0:
            w.on_message_received(obj)
        else:
            w._add_object(obj[0], obj[1], t)
        last = t
    if start is not None:
        w.start_timestamp = _epoch(start)
        w.stop_timestamp = w.start_timestamp + last
    else:
        w.start_timestamp = None
        w.stop_timestamp = None
    w.stop()


def evcc_messages() -> list[can.Message]:
    groups = (
        ["A"] * 538  # CAN1 0x0EA80000x dlc8 text
        + ["B"] * 22  # CAN1 0x100 std dlc3
        + ["C"] * 46  # CAN1 0x200 std dlc4
        + ["D"] * 62  # CAN1 0x18FEF100x dlc8
        + ["E"] * 85  # CAN2 0x18F00400x dlc4
        + ["F"] * 127  # CAN2 0x0CF00300x dlc8
    )
    rnd = random.Random(20261213)
    rest = groups[3:]
    rnd.shuffle(rest)
    order = groups[:3] + rest  # first three frames are text frames, like the sample
    text = _ascii_stream(538 * 8)
    a_idx = 0
    msgs = []
    for i, g in enumerate(order):
        ns = (i * EVCC_SPAN_NS) // 879
        t = ns / 1e9
        if g == "A":
            data = text[a_idx * 8 : a_idx * 8 + 8]
            a_idx += 1
            m = can.Message(timestamp=t, arbitration_id=0x0EA80000, is_extended_id=True, data=data, channel=0)
        elif g == "B":
            m = can.Message(timestamp=t, arbitration_id=0x100, is_extended_id=False, data=bytes([i & 0xFF, 1, 2]), channel=0)
        elif g == "C":
            m = can.Message(timestamp=t, arbitration_id=0x200, is_extended_id=False, data=bytes([i & 0xFF, 0, 0xFF, 7]), channel=0)
        elif g == "D":
            m = can.Message(timestamp=t, arbitration_id=0x18FEF100, is_extended_id=True, data=bytes(range(i & 0x7, (i & 0x7) + 8)), channel=0)
        elif g == "E":
            m = can.Message(timestamp=t, arbitration_id=0x18F00400, is_extended_id=True, data=bytes([0xAA, i & 0xFF, 0x55, 0]), channel=1)
        else:
            m = can.Message(timestamp=t, arbitration_id=0x0CF00300, is_extended_id=True, data=bytes([0xFF] * 7 + [i & 0xFF]), channel=1)
        m.is_rx = True
        msgs.append(m)
    return msgs


def make_evcc_like_blf(path: Path) -> Path:
    msgs = evcc_messages()
    write_blf(path, msgs, EVCC_START, extra_objects=[(115, b"\x00" * 24, 1.5)])
    return path


def coverage_messages() -> list[can.Message]:
    """Frames the EVCC sample does not cover: FD, BRS/ESI, Tx, remote, error, 3 channels."""
    M = can.Message
    msgs = [
        M(timestamp=0.000100, arbitration_id=0x123, is_extended_id=False, data=b"\x01\x02", channel=0),
        M(timestamp=0.000200, arbitration_id=0x1ABCDEF0, is_extended_id=True, data=b"\x11" * 8, channel=1, is_rx=False),
        M(timestamp=0.001000, arbitration_id=0x7FF, is_extended_id=False, is_remote_frame=True, dlc=4, channel=0),
        M(timestamp=0.002500, arbitration_id=0x18DAF110, is_extended_id=True, is_remote_frame=True, dlc=8, channel=2),
        M(timestamp=0.003000, is_error_frame=True, arbitration_id=0, channel=0),
        M(timestamp=0.004000, arbitration_id=0x456, is_extended_id=False, is_fd=True, bitrate_switch=True,
          data=bytes(range(12)), channel=0),
        M(timestamp=0.005000, arbitration_id=0x1FFFFFFF, is_extended_id=True, is_fd=True, error_state_indicator=True,
          data=bytes(range(64)), channel=1, is_rx=False),
        M(timestamp=0.006000, arbitration_id=0x000, is_extended_id=False, data=b"", channel=2),
        M(timestamp=1.234567891, arbitration_id=0x321, is_extended_id=False, data=b"\xde\xad\xbe\xef", channel=0),
    ]
    for m in msgs:
        if m.is_fd:
            m.dlc = len(m.data)
    return msgs


def make_coverage_blf(path: Path) -> Path:
    write_blf(path, coverage_messages(), dt.datetime(2025, 1, 2, 3, 4, 5, 678000))
    return path
