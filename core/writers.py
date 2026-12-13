"""Output writers: Vector ASC, Vector BLF and the tool's own CSV table.

All writers receive messages whose ``timestamp`` is the offset (seconds) from
the start of measurement, plus the measurement start as a naive datetime.
"""

from __future__ import annotations

import csv
import datetime as _dt
from typing import Optional, TextIO

import can
from can.io.blf import BLFWriter
from can.util import len2dlc

from .readers import MONTHS

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

# Precision notes surfaced to the user in the conversion log.
ASC_PRECISION_NOTE = (
    "ASC 时间戳以秒输出 6 位小数（1 μs）；源数据更高精度（如 BLF 1 ns）按四舍五入截到 μs；"
    "文件头日期只保留毫秒，且不含时区"
)
BLF_PRECISION_NOTE = (
    "BLF 报文时间以 1 ns 为单位写入；文件头起始时间（SYSTEMTIME）只保留毫秒且不含时区"
)


def vector_date(dt: Optional[_dt.datetime]) -> str:
    """Format like ``Sun Dec 13 12:03:21.773 2026`` independent of locale."""
    if dt is None:
        dt = _dt.datetime(1970, 1, 1)
    return (
        f"{WEEKDAYS[dt.weekday()]} {MONTHS[dt.month - 1]} {dt.day:02d} "
        f"{dt.hour:02d}:{dt.minute:02d}:{dt.second:02d}.{dt.microsecond // 1000:03d} {dt.year}"
    )


def _channel_number(msg: can.Message, default: int = 1) -> int:
    ch = msg.channel
    if ch is None:
        return default
    try:
        return int(ch) + 1
    except (TypeError, ValueError):
        return default


class OutputWriter:
    def write(self, msg: can.Message) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def abort(self) -> None:
        """Close without guaranteeing a valid file (used on cancel/error)."""
        try:
            self.close()
        except Exception:
            pass


class AscWriter(OutputWriter):
    """Vector-compatible ASC writer.

    * Time base: the measurement start of the source file, written to both the
      ``date`` and ``Begin Triggerblock`` lines. Message times are offsets from
      that start, so the original intervals (and the offset of the first
      message) are kept unchanged.
    * Extended IDs get the ``x`` suffix; channels are written 1-based.
    * CAN FD frames use the ``CANFD`` line with BRS/ESI, DLC code and length.
    """

    def __init__(self, fp: TextIO, start_time: Optional[_dt.datetime]) -> None:
        self.fp = fp
        date = vector_date(start_time)
        fp.write(f"date {date}\n")
        fp.write("base hex  timestamps absolute\n")
        fp.write("internal events logged\n")
        fp.write("// version 9.0.0\n")
        fp.write(f"Begin Triggerblock {date}\n")
        fp.write("   0.000000 Start of measurement\n")
        self._last = 0.0

    def _ts(self, msg: can.Message) -> str:
        t = msg.timestamp if msg.timestamp is not None else self._last
        if t < 0:
            t = 0.0
        self._last = t
        return f"{t:11.6f}"

    def write(self, msg: can.Message) -> None:
        ts = self._ts(msg)
        ch = _channel_number(msg)
        direction = "Rx" if msg.is_rx else "Tx"
        if msg.is_error_frame:
            if msg.is_fd:
                self.fp.write(f"{ts} CANFD {ch:>3} {direction:<4} ErrorFrame\n")
            else:
                self.fp.write(f"{ts} {ch}  ErrorFrame\n")
            return
        arb = f"{msg.arbitration_id:X}" + ("x" if msg.is_extended_id else "")
        data = bytes(msg.data or b"")
        if msg.is_fd:
            length = 0 if msg.is_remote_frame else len(data)
            dlc_code = len2dlc(length)
            flags = 1 << 12
            if msg.bitrate_switch:
                flags |= 1 << 13
            if msg.error_state_indicator:
                flags |= 1 << 14
            data_hex = data.hex(" ").upper() if length else ""
            fields = [
                ts,
                "CANFD",
                f"{ch:>3}",
                f"{direction:<4}",
                f"{arb:>8}",
                " " * 32,
                "1" if msg.bitrate_switch else "0",
                "1" if msg.error_state_indicator else "0",
                f"{dlc_code:x}",
                f"{length:>2}",
            ]
            if data_hex:
                fields.append(data_hex)
            # message duration, length, flags, crc, 4x bit timing (unknown -> 0)
            fields += [f"{0:>8}", f"{0:>4}", f"{flags:>8X}", f"{0:>8}"] + [f"{0:>8}"] * 4
            self.fp.write(" ".join(fields) + "\n")
            return
        if msg.is_remote_frame:
            self.fp.write(f"{ts} {ch}  {arb:<15} {direction:<4} r {msg.dlc:x}\n")
            return
        data_hex = data.hex(" ").upper()
        line = f"{ts} {ch}  {arb:<15} {direction:<4} d {msg.dlc:x}"
        if data_hex:
            line += " " + data_hex
        self.fp.write(line + "\n")

    def close(self) -> None:
        if not self.fp.closed:
            self.fp.write("End TriggerBlock\n")
            self.fp.close()

    def abort(self) -> None:
        if not self.fp.closed:
            self.fp.close()


class BlfWriter(OutputWriter):
    """Wraps python-can's BLFWriter while keeping the source time base.

    python-can would otherwise take the first message (truncated to ms) as the
    file start. We feed it offsets with ``start_timestamp = 0`` so nanosecond
    offsets are computed on small floats, then put the real measurement start
    into the file header on close.
    """

    def __init__(self, path, start_time: Optional[_dt.datetime]) -> None:
        self._w = BLFWriter(str(path))
        self._w.start_timestamp = 0.0
        self._start = start_time
        self._last = 0.0

    def write(self, msg: can.Message) -> None:
        if msg.timestamp is not None and msg.timestamp > self._last:
            self._last = msg.timestamp
        self._w.on_message_received(msg)

    def close(self) -> None:
        if self._start is not None:
            epoch = self._start.replace(tzinfo=_dt.timezone.utc).timestamp()
            self._w.start_timestamp = epoch
            self._w.stop_timestamp = epoch + self._last
        else:
            self._w.start_timestamp = None
            self._w.stop_timestamp = None
        self._w.stop()

    def abort(self) -> None:
        try:
            self._w.file.close()
        except Exception:
            pass


CSV_COLUMNS = [
    "timestamp",
    "relative_time_s",
    "channel",
    "arbitration_id",
    "is_extended_id",
    "direction",
    "dlc",
    "data_length",
    "data",
    "is_fd",
    "bitrate_switch",
    "error_state_indicator",
    "is_remote_frame",
    "is_error_frame",
]

CSV_FORMAT_NOTE = (
    "CSV: timestamp=测量起始时间+偏移（文件本地时间，无时区，μs 精度，格式 YYYY-MM-DD HH:MM:SS.ffffff）；"
    "relative_time_s=相对测量起点的秒数（9 位小数）；ID/DATA 为十六进制文本；布尔值为 0/1"
)


class CsvWriter(OutputWriter):
    def __init__(self, fp: TextIO, start_time: Optional[_dt.datetime]) -> None:
        self.fp = fp
        self._start = start_time
        self._w = csv.writer(fp, lineterminator="\r\n")
        self._w.writerow(CSV_COLUMNS)

    def write(self, msg: can.Message) -> None:
        t = msg.timestamp or 0.0
        if self._start is not None:
            absolute = (self._start + _dt.timedelta(seconds=t)).strftime("%Y-%m-%d %H:%M:%S.%f")
        else:
            absolute = ""
        data = bytes(msg.data or b"")
        if msg.is_error_frame:
            arb = ""
        elif msg.is_extended_id:
            arb = f"0x{msg.arbitration_id:08X}"
        else:
            arb = f"0x{msg.arbitration_id:03X}"
        self._w.writerow(
            [
                absolute,
                f"{t:.9f}",
                _channel_number(msg) if msg.channel is not None else "",
                arb,
                int(bool(msg.is_extended_id)),
                "Rx" if msg.is_rx else "Tx",
                msg.dlc,
                len(data),
                data.hex(" ").upper(),
                int(bool(msg.is_fd)),
                int(bool(msg.bitrate_switch)),
                int(bool(msg.error_state_indicator)),
                int(bool(msg.is_remote_frame)),
                int(bool(msg.is_error_frame)),
            ]
        )

    def close(self) -> None:
        if not self.fp.closed:
            self.fp.close()

    def abort(self) -> None:
        self.close()
