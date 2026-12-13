"""Message filtering by CAN ID, channel and time range.

ID syntax (case-insensitive, separated by commas, semicolons or spaces):

* ``123``          - ID 0x123, standard or extended frame
* ``0x18FEF100``   - the ``0x`` prefix is optional; values are always hex
* ``18FEF100x``    - trailing ``x``: extended (29-bit) frames only (ASC style)
* ``123s``         - trailing ``s``: standard (11-bit) frames only
* ``100-1FF``      - inclusive range; a suffix applies to the whole range

Channels use the numbering shown in the file (Vector channel 1, 2, ...).
Internally python-can stores ``channel = file channel - 1``.

Time range is in seconds relative to the start of measurement of the source
log. Filtering never changes the time base of the output.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

import can

FRAME_ANY = "any"
FRAME_STD = "std"
FRAME_EXT = "ext"

_TOKEN_SPLIT = re.compile(r"[\s,;，；]+")
_HEX = r"(?:0x)?([0-9a-f]+)"
_TOKEN = re.compile(rf"^{_HEX}(?:\s*-\s*{_HEX})?([xs])?$", re.IGNORECASE)


class FilterSyntaxError(ValueError):
    pass


@dataclass(frozen=True)
class IdRule:
    low: int
    high: int
    frame: str = FRAME_ANY  # any / std / ext

    def matches(self, arb_id: int, is_extended: bool) -> bool:
        if self.frame == FRAME_STD and is_extended:
            return False
        if self.frame == FRAME_EXT and not is_extended:
            return False
        return self.low <= arb_id <= self.high

    def describe(self) -> str:
        suffix = {FRAME_ANY: "", FRAME_STD: "s", FRAME_EXT: "x"}[self.frame]
        if self.low == self.high:
            return f"{self.low:X}{suffix}"
        return f"{self.low:X}-{self.high:X}{suffix}"


def parse_id_rules(text: str) -> list[IdRule]:
    rules: list[IdRule] = []
    text = (text or "").strip()
    if not text:
        return rules
    # Normalise "100 - 1FF" into "100-1FF" before splitting on spaces.
    text = re.sub(r"\s*-\s*", "-", text)
    for tok in _TOKEN_SPLIT.split(text):
        if not tok:
            continue
        m = _TOKEN.match(tok)
        if not m:
            raise FilterSyntaxError(f"无法解析的 ID: {tok!r}")
        low = int(m.group(1), 16)
        high = int(m.group(2), 16) if m.group(2) else low
        if high < low:
            raise FilterSyntaxError(f"ID 区间起点大于终点: {tok!r}")
        if high > 0x1FFFFFFF:
            raise FilterSyntaxError(f"ID 超出 29 位范围: {tok!r}")
        frame = {None: FRAME_ANY, "x": FRAME_EXT, "s": FRAME_STD}[
            m.group(3).lower() if m.group(3) else None
        ]
        if frame == FRAME_STD and high > 0x7FF:
            raise FilterSyntaxError(f"标准帧 ID 超出 11 位范围: {tok!r}")
        rules.append(IdRule(low, high, frame))
    return rules


def parse_channels(text: str) -> list[int]:
    """Parse ``"1, 2, 4-6"`` into file channel numbers."""
    out: list[int] = []
    text = re.sub(r"\s*-\s*", "-", (text or "").strip())
    if not text:
        return out
    for tok in _TOKEN_SPLIT.split(text):
        if not tok:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", tok)
        if not m:
            raise FilterSyntaxError(f"无法解析的通道: {tok!r}")
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else a
        if a < 1 or b < a:
            raise FilterSyntaxError(f"通道编号必须从 1 开始: {tok!r}")
        out.extend(range(a, b + 1))
    return sorted(set(out))


def file_channel(msg: can.Message) -> Optional[int]:
    """Channel number as written in the file (1-based), or None."""
    ch = msg.channel
    if ch is None:
        return None
    try:
        return int(ch) + 1
    except (TypeError, ValueError):
        return None


@dataclass
class MessageFilter:
    id_rules: list[IdRule] = field(default_factory=list)
    frame_type: str = FRAME_ANY
    channels: list[int] = field(default_factory=list)
    time_start: Optional[float] = None
    time_end: Optional[float] = None
    include_error_frames: bool = True

    @classmethod
    def from_text(
        cls,
        ids: str = "",
        frame_type: str = FRAME_ANY,
        channels: str = "",
        time_start: Optional[float] = None,
        time_end: Optional[float] = None,
        include_error_frames: bool = True,
    ) -> "MessageFilter":
        if time_start is not None and time_end is not None and time_end < time_start:
            raise FilterSyntaxError("结束时间早于开始时间")
        return cls(
            id_rules=parse_id_rules(ids),
            frame_type=frame_type,
            channels=parse_channels(channels),
            time_start=time_start,
            time_end=time_end,
            include_error_frames=include_error_frames,
        )

    @property
    def active(self) -> bool:
        return bool(
            self.id_rules
            or self.frame_type != FRAME_ANY
            or self.channels
            or self.time_start is not None
            or self.time_end is not None
            or not self.include_error_frames
        )

    def matches(self, msg: can.Message) -> bool:
        """``msg.timestamp`` must be the offset from measurement start."""
        t = msg.timestamp
        if self.time_start is not None and t < self.time_start:
            return False
        if self.time_end is not None and t > self.time_end:
            return False
        if self.channels and file_channel(msg) not in self.channels:
            return False
        if msg.is_error_frame:
            # Error frames carry no meaningful ID; only channel/time apply.
            return self.include_error_frames
        ext = bool(msg.is_extended_id)
        if self.frame_type == FRAME_STD and ext:
            return False
        if self.frame_type == FRAME_EXT and not ext:
            return False
        if self.id_rules:
            return any(r.matches(msg.arbitration_id, ext) for r in self.id_rules)
        return True

    def describe(self) -> str:
        if not self.active:
            return "无（转换全部报文）"
        parts = []
        if self.id_rules:
            parts.append("ID=" + ",".join(r.describe() for r in self.id_rules))
        if self.frame_type != FRAME_ANY:
            parts.append({FRAME_STD: "仅标准帧", FRAME_EXT: "仅扩展帧"}[self.frame_type])
        if self.channels:
            parts.append("通道=" + ",".join(map(str, self.channels)))
        if self.time_start is not None or self.time_end is not None:
            a = "起点" if self.time_start is None else f"{self.time_start:g}s"
            b = "终点" if self.time_end is None else f"{self.time_end:g}s"
            parts.append(f"时间={a}~{b}")
        if not self.include_error_frames:
            parts.append("排除错误帧")
        return "; ".join(parts)


def apply(messages: Iterable[can.Message], flt: Optional[MessageFilter]) -> Iterable[can.Message]:
    if flt is None or not flt.active:
        return messages
    return (m for m in messages if flt.matches(m))
