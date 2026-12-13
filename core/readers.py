"""Streaming readers for Vector BLF and ASC logs.

Both readers wrap python-can and yield :class:`can.Message` objects whose
``timestamp`` is the *offset in seconds from the start of measurement* of the
source file (not an absolute Unix time). Keeping offsets small preserves the
full precision of the source (BLF stores 1 ns or 10 us ticks), which would be
lost if an epoch of ~1.8e9 s were added to a float.

The wall-clock start of the measurement is kept separately as a naive
``datetime`` in :attr:`LogReader.start_time`. BLF stores it as a Windows
SYSTEMTIME without a time zone, and ASC headers carry no time zone either, so
the value is treated as "file local time" and never converted.
"""

from __future__ import annotations

import datetime as _dt
import io
import re
import struct
import zlib
from collections import Counter
from pathlib import Path
from typing import BinaryIO, Iterator, Optional

import can
from can.io.blf import BLFReader

# BLF object types that python-can's BLFReader converts into can.Message.
BLF_SUPPORTED_OBJECT_TYPES = {
    1: "CAN_MESSAGE",
    86: "CAN_MESSAGE2",
    73: "CAN_ERROR_EXT",
    100: "CAN_FD_MESSAGE",
    101: "CAN_FD_MESSAGE_64",
}
BLF_LOG_CONTAINER = 10

# A few well-known names, only used to make warnings readable.
BLF_OBJECT_NAMES = {
    **BLF_SUPPORTED_OBJECT_TYPES,
    2: "CAN_ERROR",
    3: "CAN_OVERLOAD",
    4: "CAN_STATISTIC",
    5: "APP_TRIGGER",
    6: "ENV_INTEGER",
    10: "LOG_CONTAINER",
    31: "CAN_DRIVER_ERROR",
    65: "APP_TEXT",
    74: "CAN_DRIVER_ERROR_EXT",
    96: "GLOBAL_MARKER",
    115: "EVENT_COMMENT / vendor object",
}

_LOBJ = b"LOBJ"
_OBJ_BASE = struct.Struct("<4sHHLL")  # signature, header size, version, size, type
_FILE_HEADER_MIN = 72  # bytes of the LOGG header struct that python-can parses

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTH_ALIASES = {m: i + 1 for i, m in enumerate(MONTHS)}
_MONTH_ALIASES.update({"Mär": 3, "Mai": 5, "Okt": 10, "Dez": 12})


class UnsupportedFormatError(ValueError):
    """Raised when a file is neither BLF nor ASC."""


def detect_format(path: Path) -> str:
    """Return ``"blf"`` or ``"asc"`` by looking at the file content.

    The extension is only a hint; a BLF file is identified by its ``LOGG``
    signature, an ASC file by a recognisable text header.
    """
    with open(path, "rb") as f:
        head = f.read(4096)
    if head[:4] == b"LOGG":
        return "blf"
    try:
        text = head.decode("latin-1")
    except Exception:  # pragma: no cover - latin-1 never fails
        text = ""
    if b"\x00" not in head[:512]:
        for line in text.splitlines()[:40]:
            s = line.strip().lower()
            if s.startswith(("date ", "base ", "begin triggerblock")) or "internal events logged" in s:
                return "asc"
        if path.suffix.lower() == ".asc":
            return "asc"
    raise UnsupportedFormatError("unknown file format (not Vector BLF/ASC)")


class _BlfObjectCounter:
    """Counts object types inside decompressed BLF containers.

    python-can silently ignores object types it does not support. This tiny
    walker sees the same decompressed bytes and counts every object header, so
    the number of skipped objects can be reported exactly.
    """

    def __init__(self) -> None:
        self.counts: Counter[int] = Counter()
        self._buf = b""

    def feed(self, data: bytes) -> None:
        buf = self._buf + data if self._buf else data
        pos, end = 0, len(buf)
        while True:
            idx = buf.find(_LOBJ, pos, pos + 8)
            if idx < 0:
                if end - pos >= 8:
                    # Corrupt padding: resynchronise on the next signature.
                    idx = buf.find(_LOBJ, pos)
                    if idx < 0:
                        self._buf = buf[max(end - 3, pos):]
                        return
                else:
                    self._buf = buf[pos:]
                    return
            if idx + _OBJ_BASE.size > end:
                self._buf = buf[idx:]
                return
            _, _, _, size, obj_type = _OBJ_BASE.unpack_from(buf, idx)
            if size < _OBJ_BASE.size:
                pos = idx + 4
                continue
            if idx + size > end:
                self._buf = buf[idx:]
                return
            self.counts[obj_type] += 1
            pos = idx + size


class _CountingBLFReader(BLFReader):
    """BLFReader that yields offsets and records object-type statistics."""

    def __init__(self, file: BinaryIO) -> None:
        super().__init__(file)
        self.real_start_timestamp = self.start_timestamp
        # Make python-can produce offsets from the measurement start.
        self.start_timestamp = 0.0
        self.object_counter = _BlfObjectCounter()
        self.unknown_compression = 0

    def _parse_container(self, data: bytes):  # type: ignore[override]
        self.object_counter.feed(data)
        return super()._parse_container(data)


def _systemtime_from_header(raw: bytes) -> Optional[_dt.datetime]:
    if len(raw) < _FILE_HEADER_MIN:
        return None
    y, mo, _dow, d, h, mi, s, ms = struct.unpack_from("<8H", raw, 0x28)
    try:
        return _dt.datetime(y, mo, d, h, mi, s, ms * 1000)
    except ValueError:
        return None


def parse_asc_datetime(text: str) -> Optional[_dt.datetime]:
    """Parse an ASC header date such as ``Sun Dec 13 12:03:21.773 2026``."""
    parts = text.split()
    if len(parts) < 4:
        return None
    # Drop the weekday if present.
    if parts[0][:3].isalpha() and parts[0][:3] not in _MONTH_ALIASES:
        parts = parts[1:]
    month_name = parts[0][:3]
    month = _MONTH_ALIASES.get(month_name) or _MONTH_ALIASES.get(parts[0])
    if month is None:
        return None
    rest = " ".join([f"{month:02d}"] + parts[1:])
    for fmt in (
        "%m %d %I:%M:%S.%f %p %Y",
        "%m %d %I:%M:%S %p %Y",
        "%m %d %H:%M:%S.%f %Y",
        "%m %d %H:%M:%S %Y",
    ):
        try:
            return _dt.datetime.strptime(rest, fmt)
        except ValueError:
            continue
    return None


class LogReader:
    """Common interface over BLF and ASC input files."""

    format: str = ""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.size = self.path.stat().st_size
        self.start_time: Optional[_dt.datetime] = None
        self.warnings: list[str] = []
        self._raw: Optional[BinaryIO] = None

    # -- progress ---------------------------------------------------------
    def bytes_read(self) -> Optional[int]:
        raw = self._raw
        if raw is None or raw.closed:
            return None
        try:
            return raw.tell()
        except (OSError, ValueError):
            return None

    def __iter__(self) -> Iterator[can.Message]:  # pragma: no cover - abstract
        raise NotImplementedError

    def skipped_summary(self) -> Optional[dict[str, int]]:
        """Objects that were present but not converted.

        Returns ``None`` when the count is not known (never report 0 then).
        """
        return None

    def close(self) -> None:
        if self._raw is not None and not self._raw.closed:
            self._raw.close()


class BlfLogReader(LogReader):
    format = "blf"

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self._raw = open(self.path, "rb")
        header = self._raw.read(_FILE_HEADER_MIN)
        self._raw.seek(0)
        self.start_time = _systemtime_from_header(header)
        self._reader = _CountingBLFReader(self._raw)
        if self.start_time is None:
            self.warnings.append("BLF 文件头没有有效的起始时间")

    def __iter__(self) -> Iterator[can.Message]:
        yield from self._reader

    def object_counts(self) -> Counter[int]:
        return self._reader.object_counter.counts

    def skipped_summary(self) -> Optional[dict[str, int]]:
        out: dict[str, int] = {}
        for obj_type, n in sorted(self.object_counts().items()):
            if obj_type in BLF_SUPPORTED_OBJECT_TYPES or obj_type == BLF_LOG_CONTAINER:
                continue
            name = BLF_OBJECT_NAMES.get(obj_type, "unknown")
            out[f"type {obj_type} ({name})"] = n
        return out


_ASC_TRIGGER = re.compile(r"^\s*begin\s+triggerblock\s+(?:\w+\s+)?(.+)$", re.IGNORECASE)
_ASC_DATE = re.compile(r"^\s*date\s+(?:\w+\s+)?(.+)$", re.IGNORECASE)
_ASC_BASE = re.compile(r"^\s*base\s+(hex|dec)(?:\s+timestamps\s+(absolute|relative))?", re.IGNORECASE)


class AscLogReader(LogReader):
    format = "asc"

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.timestamps_mode = "absolute"
        self._scan_header()
        self._raw = open(self.path, "rb")
        self._text = io.TextIOWrapper(self._raw, encoding="latin-1", newline=None)
        # relative_timestamp=True: python-can yields the time column as-is,
        # i.e. the offset from the start of measurement.
        self._reader = can.ASCReader(self._text, relative_timestamp=True)
        if self.timestamps_mode == "relative":
            self.warnings.append(
                "ASC 文件头声明 'timestamps relative'（相对上一事件）；python-can 按绝对偏移读取，时间可能不正确"
            )

    def _scan_header(self) -> None:
        date_dt = trigger_dt = None
        with open(self.path, "r", encoding="latin-1", newline=None) as f:
            for i, line in enumerate(f):
                if i > 200:
                    break
                if m := _ASC_DATE.match(line):
                    date_dt = date_dt or parse_asc_datetime(line.split(None, 1)[1])
                elif m := _ASC_BASE.match(line):
                    if m.group(2):
                        self.timestamps_mode = m.group(2).lower()
                elif m := _ASC_TRIGGER.match(line):
                    trigger_dt = parse_asc_datetime(line.strip().split(None, 2)[2])
                    break
        self.start_time = trigger_dt or date_dt
        if self.start_time is None:
            self.warnings.append("ASC 文件头没有可识别的起始时间")

    def __iter__(self) -> Iterator[can.Message]:
        yield from self._reader

    def skipped_summary(self) -> Optional[dict[str, int]]:
        # python-can silently skips unsupported ASC lines and does not count them.
        return None


def open_log(path: Path) -> LogReader:
    fmt = detect_format(Path(path))
    if fmt == "blf":
        return BlfLogReader(path)
    return AscLogReader(path)


def iter_blf_objects_raw(path: Path) -> Counter[int]:
    """Count all object types in a BLF file (used by tests/diagnostics)."""
    counter = _BlfObjectCounter()
    with open(path, "rb") as f:
        head = f.read(8)
        header_size = struct.unpack_from("<L", head, 4)[0]
        f.seek(header_size)
        while True:
            base = f.read(_OBJ_BASE.size)
            if len(base) < _OBJ_BASE.size:
                break
            sig, _, _, size, obj_type = _OBJ_BASE.unpack(base)
            if sig != _LOBJ:
                break
            body = f.read(size - _OBJ_BASE.size)
            f.read(size % 4)
            if obj_type == BLF_LOG_CONTAINER:
                method = struct.unpack_from("<H", body, 0)[0]
                payload = body[16:]
                counter.feed(zlib.decompress(payload) if method == 2 else payload)
            else:
                counter.counts[obj_type] += 1
    return counter.counts
