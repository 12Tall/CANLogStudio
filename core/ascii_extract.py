"""ASCII debug log extraction (P1).

Some ECUs print text debug logs over CAN by splitting a byte stream into
frames. This module groups frames by (channel, ID, standard/extended,
direction), concatenates their payloads in source order and renders the
result as text.

This TXT output is *not* a Vector ASC file.

Rules (all defaults keep the original bytes):

* Groups are never mixed across channel, ID, frame type or direction.
* The payload length of each frame is the actual data length of that frame.
* Optional trailing padding cleanup removes trailing ``00`` and/or ``FF``
  bytes *per frame* before concatenation. It never touches ASC/BLF/CSV output.
* Text mode keeps CR and LF as they are (CRLF and LF lines are both
  recognised), keeps TAB, and escapes every other non-printable byte as
  ``\\xHH``. A literal backslash is written as ``\\\\`` so the escaping can be
  reversed exactly.
* Raw mode writes the concatenated bytes unchanged.
* Timestamp annotation (optional) prefixes each line with the offset of the
  frame in which that line started.
* No device-specific segmentation protocol is guessed.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable, Iterator, Optional

import can

from .message_filter import FilterSyntaxError, file_channel

PAD_NONE = "none"
PAD_00 = "00"
PAD_FF = "ff"
PAD_BOTH = "both"

PAD_RULES_TEXT = {
    PAD_NONE: "不清理（保留全部原始字节）",
    PAD_00: "去除每帧末尾连续的 00 字节",
    PAD_FF: "去除每帧末尾连续的 FF 字节",
    PAD_BOTH: "去除每帧末尾连续的 00/FF 字节",
}


@dataclass(frozen=True)
class GroupKey:
    channel: Optional[int]  # file numbering, 1-based
    arbitration_id: int
    is_extended: bool
    is_rx: bool

    @classmethod
    def of(cls, msg: can.Message) -> "GroupKey":
        return cls(file_channel(msg), msg.arbitration_id, bool(msg.is_extended_id), bool(msg.is_rx))

    def label(self) -> str:
        ident = f"{self.arbitration_id:08X}x" if self.is_extended else f"{self.arbitration_id:03X}"
        return f"CAN{self.channel if self.channel is not None else '?'}_{ident}_{'Rx' if self.is_rx else 'Tx'}"

    def describe(self) -> str:
        kind = "扩展帧" if self.is_extended else "标准帧"
        ident = f"0x{self.arbitration_id:08X}" if self.is_extended else f"0x{self.arbitration_id:03X}"
        return f"通道 {self.channel} / {ident} ({kind}) / {'Rx' if self.is_rx else 'Tx'}"


def scan_groups(messages: Iterable[can.Message]) -> Counter[GroupKey]:
    """Count data frames per group (error and remote frames are ignored)."""
    c: Counter[GroupKey] = Counter()
    for m in messages:
        if m.is_error_frame or m.is_remote_frame:
            continue
        c[GroupKey.of(m)] += 1
    return c


def strip_padding(data: bytes, rule: str) -> bytes:
    if rule == PAD_NONE:
        return data
    pad = {PAD_00: b"\x00", PAD_FF: b"\xff", PAD_BOTH: b"\x00\xff"}[rule]
    return data.rstrip(pad)


def escape_bytes(data: bytes) -> str:
    out = []
    for b in data:
        if b in (0x0A, 0x0D, 0x09) or 0x20 <= b < 0x7F and b != 0x5C:
            out.append(chr(b))
        elif b == 0x5C:
            out.append("\\\\")
        else:
            out.append(f"\\x{b:02X}")
    return "".join(out)


def unescape_text(text: str) -> bytes:
    """Inverse of :func:`escape_bytes`."""
    out = bytearray()
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            if text[i + 1] == "\\":
                out.append(0x5C)
                i += 2
                continue
            if text[i + 1] == "x" and i + 3 < len(text):
                out.append(int(text[i + 2 : i + 4], 16))
                i += 4
                continue
        out.append(ord(ch))
        i += 1
    return bytes(out)


@dataclass
class ExtractOptions:
    pad_rule: str = PAD_NONE
    raw_binary: bool = False
    timestamps: bool = False  # annotate each line with the offset of its first frame


@dataclass
class GroupStream:
    key: GroupKey
    frames: int = 0
    data: bytearray = field(default_factory=bytearray)
    # (byte offset in data, timestamp) for every frame - used for annotation
    frame_offsets: list[tuple[int, float]] = field(default_factory=list)

    def add(self, msg: can.Message, pad_rule: str) -> None:
        payload = strip_padding(bytes(msg.data or b""), pad_rule)
        self.frame_offsets.append((len(self.data), float(msg.timestamp or 0.0)))
        self.data.extend(payload)
        self.frames += 1


def collect(
    messages: Iterable[can.Message], keys: Optional[set[GroupKey]], pad_rule: str = PAD_NONE
) -> dict[GroupKey, GroupStream]:
    """Collect payload streams for the selected groups (all groups if None)."""
    streams: dict[GroupKey, GroupStream] = {}
    for m in messages:
        if m.is_error_frame or m.is_remote_frame:
            continue
        k = GroupKey.of(m)
        if keys is not None and k not in keys:
            continue
        s = streams.get(k)
        if s is None:
            s = streams[k] = GroupStream(k)
        s.add(m, pad_rule)
    return streams


def split_lines(data: bytes) -> Iterator[tuple[int, bytes]]:
    """Yield (start offset, line incl. terminator) recognising CRLF, LF and CR."""
    start = 0
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b == 0x0A:
            yield start, data[start : i + 1]
            start = i + 1
        elif b == 0x0D:
            if i + 1 < n and data[i + 1] == 0x0A:
                i += 1
            yield start, data[start : i + 1]
            start = i + 1
        i += 1
    if start < n:
        yield start, data[start:]  # trailing incomplete line, kept as-is


class TextSink:
    """Streaming renderer: feed frame payloads, get escaped text chunks.

    With ``timestamps`` each line is prefixed with ``[offset]`` of the frame
    holding the first byte of that line. CRLF split across two frames is still
    treated as one line terminator.
    """

    def __init__(self, timestamps: bool) -> None:
        self.timestamps = timestamps
        self._line_start = True
        self._prev_cr = False

    def feed(self, payload: bytes, t: float) -> str:
        if not self.timestamps:
            return escape_bytes(payload)
        out = []
        for b in payload:
            if b == 0x0A and self._prev_cr:
                out.append("\n")
                self._prev_cr = False
                continue
            self._prev_cr = False
            if self._line_start:
                out.append(f"[{t:.6f}] ")
                self._line_start = False
            if b == 0x0A:
                out.append("\n")
                self._line_start = True
            elif b == 0x0D:
                out.append("\r")
                self._line_start = True
                self._prev_cr = True
            else:
                out.append(escape_bytes(bytes((b,))))
        return "".join(out)


def render_text(stream: GroupStream, timestamps: bool) -> str:
    data = bytes(stream.data)
    sink = TextSink(timestamps)
    offsets = stream.frame_offsets + [(len(data), 0.0)]
    return "".join(
        sink.feed(data[offsets[i][0] : offsets[i + 1][0]], offsets[i][1])
        for i in range(len(offsets) - 1)
    )


def hex_preview(data: bytes, limit: int = 4096) -> str:
    lines = []
    for off in range(0, min(len(data), limit), 16):
        chunk = data[off : off + 16]
        hx = " ".join(f"{b:02X}" for b in chunk)
        asc = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in chunk)
        lines.append(f"{off:08X}  {hx:<47}  {asc}")
    if len(data) > limit:
        lines.append(f"... (仅显示前 {limit} 字节，共 {len(data)} 字节)")
    return "\n".join(lines)


_GROUP_RE = re.compile(r"^\s*(\d+)\s*:\s*(?:0x)?([0-9a-f]+)([xs]?)\s*(?::\s*(rx|tx))?\s*$", re.IGNORECASE)


def parse_group_spec(text: str) -> list[GroupKey]:
    """``"1:0EA80000x:Rx; 2:7E8"`` -> group keys. Empty -> []. ``x`` = extended."""
    keys: list[GroupKey] = []
    for part in re.split(r"[;；\n]+", text or ""):
        if not part.strip():
            continue
        m = _GROUP_RE.match(part)
        if not m:
            raise FilterSyntaxError(f"无法解析的分组: {part.strip()!r}（格式: 通道:ID[x][:Rx|Tx]）")
        ch, ident, suffix, direction = int(m.group(1)), int(m.group(2), 16), m.group(3).lower(), m.group(4)
        ext = suffix == "x" or (suffix == "" and ident > 0x7FF)
        dirs = [direction.lower() == "rx"] if direction else [True, False]
        keys.extend(GroupKey(ch, ident, ext, rx) for rx in dirs)
    return keys
