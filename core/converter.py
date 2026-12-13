"""Single-file conversion pipeline (Qt-free, used by the GUI worker and CLI).

reader (BLF/ASC, streaming) -> filter -> writer (ASC/BLF/CSV/TXT) -> temp file
-> commit to the final name only after the writer closed successfully.
"""

from __future__ import annotations

import os
import struct
import time
import uuid
import zlib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Protocol

from can.io.blf import BLFParseError

from . import ascii_extract as ax
from .message_filter import MessageFilter, file_channel
from .readers import LogReader, UnsupportedFormatError, open_log
from .writers import (
    ASC_PRECISION_NOTE,
    BLF_PRECISION_NOTE,
    CSV_FORMAT_NOTE,
    AscWriter,
    BlfWriter,
    CsvWriter,
    OutputWriter,
)

FORMATS = {
    "asc": ".asc",
    "blf": ".blf",
    "csv": ".csv",
    "txt": ".txt",  # ASCII debug log, not Vector ASC
}
INPUT_EXTENSIONS = {".blf", ".asc"}

CONFLICT_RENAME = "rename"
CONFLICT_SKIP = "skip"
CONFLICT_OVERWRITE = "overwrite"

STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
STATUS_SKIPPED = "skipped"

PROGRESS_EVERY = 2000  # messages between progress callbacks


class CancelToken(Protocol):
    def is_set(self) -> bool: ...


class Cancelled(Exception):
    pass


@dataclass
class AsciiOptions:
    groups: Optional[list[ax.GroupKey]] = None  # None = every group in the file
    pad_rule: str = ax.PAD_NONE
    raw_binary: bool = False
    timestamps: bool = False


@dataclass
class ConvertOptions:
    output_format: str = "asc"
    output_dir: Optional[Path] = None  # None = next to the source file
    conflict: str = CONFLICT_RENAME
    csv_bom: bool = False
    filter: Optional[MessageFilter] = None
    ascii: AsciiOptions = field(default_factory=AsciiOptions)


@dataclass
class SourceStats:
    total: int = 0
    standard: int = 0
    extended: int = 0
    fd: int = 0
    remote: int = 0
    error: int = 0
    rx: int = 0
    tx: int = 0
    channels: Counter = field(default_factory=Counter)
    dlc: Counter = field(default_factory=Counter)
    first_ts: Optional[float] = None
    last_ts: Optional[float] = None

    def add(self, m) -> None:
        self.total += 1
        if m.is_error_frame:
            self.error += 1
        else:
            if m.is_extended_id:
                self.extended += 1
            else:
                self.standard += 1
            if m.is_fd:
                self.fd += 1
            if m.is_remote_frame:
                self.remote += 1
            self.dlc[len(m.data) if not m.is_remote_frame else m.dlc] += 1
        if m.is_rx:
            self.rx += 1
        else:
            self.tx += 1
        self.channels[file_channel(m)] += 1
        t = m.timestamp
        if self.first_ts is None:
            self.first_ts = t
        self.last_ts = t

    def describe(self) -> str:
        chans = ", ".join(f"CAN{c}: {n}" for c, n in sorted(self.channels.items(), key=lambda x: (x[0] is None, x[0] or 0)))
        span = (self.last_ts - self.first_ts) if self.first_ts is not None and self.last_ts is not None else 0.0
        dlc = ", ".join(f"{k}B×{v}" for k, v in sorted(self.dlc.items()))
        return (
            f"报文 {self.total}（标准 {self.standard} / 扩展 {self.extended} / FD {self.fd} / 远程 {self.remote} / 错误 {self.error}；"
            f"Rx {self.rx} / Tx {self.tx}）；{chans}；长度分布 {dlc}；首末时间差 {span:.6f} s"
        )


@dataclass
class ConversionResult:
    input_path: Path
    status: str = STATUS_FAILED
    outputs: list[Path] = field(default_factory=list)
    input_format: str = ""
    output_format: str = ""
    messages_written: int = 0
    stats: SourceStats = field(default_factory=SourceStats)
    skipped_objects: Optional[dict[str, int]] = None  # None = unknown
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    elapsed: float = 0.0
    filter_description: str = ""

    def log_lines(self) -> list[str]:
        lines = [f"输入: {self.input_path}  [{self.input_format.upper() or '?'}]"]
        for o in self.outputs:
            lines.append(f"输出: {o}")
        lines.append(f"状态: {STATUS_TEXT.get(self.status, self.status)}；耗时 {self.elapsed:.2f} s")
        lines.append(f"筛选: {self.filter_description}")
        if self.stats.total:
            lines.append("源报文: " + self.stats.describe())
            lines.append(f"已写出报文: {self.messages_written}")
        if self.skipped_objects is None:
            if self.input_format == "asc":
                lines.append("未转换对象: 数量未知（python-can 读取 ASC 时不统计被忽略的行）")
        elif self.skipped_objects:
            items = "; ".join(f"{k} ×{v}" for k, v in self.skipped_objects.items())
            lines.append(f"未转换对象（不受支持，已跳过）: {items}")
        else:
            lines.append("未转换对象: 0")
        for w in self.warnings:
            lines.append(f"警告: {w}")
        if self.error:
            lines.append(f"错误: {self.error}")
        return lines


STATUS_TEXT = {
    STATUS_SUCCESS: "成功",
    STATUS_FAILED: "失败",
    STATUS_CANCELLED: "已取消",
    STATUS_SKIPPED: "已跳过",
}


# --------------------------------------------------------------------------- paths
def _numbered(path: Path, n: int) -> Path:
    return path.with_name(f"{path.stem} ({n}){path.suffix}")


def same_file(a: Path, b: Path) -> bool:
    try:
        if a.exists() and b.exists():
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))


def resolve_output(candidate: Path, input_path: Path, conflict: str) -> Optional[Path]:
    """Return the final output path, or None to skip.

    Raises ValueError when the output would overwrite the input.
    """
    if same_file(candidate, input_path):
        if conflict == CONFLICT_OVERWRITE:
            raise ValueError("输出路径与输入文件相同，禁止覆盖原始文件")
        if conflict == CONFLICT_SKIP:
            return None
    if not candidate.exists() and not same_file(candidate, input_path):
        return candidate
    if conflict == CONFLICT_SKIP:
        return None
    if conflict == CONFLICT_OVERWRITE:
        return candidate
    n = 1
    while True:
        p = _numbered(candidate, n)
        if not p.exists():
            return p
        n += 1


def output_dir_for(input_path: Path, opts: ConvertOptions) -> Path:
    return Path(opts.output_dir) if opts.output_dir else input_path.parent


class _TempOutput:
    """A temp file in the target directory, committed by atomic rename."""

    def __init__(self, final_candidate: Path) -> None:
        self.candidate = final_candidate
        self.tmp = final_candidate.with_name(f".{final_candidate.name}.{uuid.uuid4().hex[:8]}.part")

    def commit(self, input_path: Path, conflict: str) -> Optional[Path]:
        final = resolve_output(self.candidate, input_path, conflict)
        if final is None:
            self.discard()
            return None
        os.replace(self.tmp, final)
        return final

    def discard(self) -> None:
        try:
            if self.tmp.exists():
                self.tmp.unlink()
        except OSError:
            pass


# --------------------------------------------------------------------------- convert
def _open_writer(fmt: str, tmp: Path, reader: LogReader, opts: ConvertOptions) -> OutputWriter:
    if fmt == "asc":
        fp = open(tmp, "w", encoding="ascii", errors="replace", newline="\r\n")
        return AscWriter(fp, reader.start_time)
    if fmt == "blf":
        return BlfWriter(tmp, reader.start_time)
    if fmt == "csv":
        fp = open(tmp, "w", encoding="utf-8-sig" if opts.csv_bom else "utf-8", newline="")
        return CsvWriter(fp, reader.start_time)
    raise ValueError(f"unsupported output format {fmt}")


def convert_file(
    input_path: Path,
    opts: ConvertOptions,
    progress: Optional[Callable[[Optional[float], int], None]] = None,
    cancel: Optional[CancelToken] = None,
) -> ConversionResult:
    """Convert one file. Never raises for per-file problems; see result.status."""
    input_path = Path(input_path)
    t0 = time.monotonic()
    res = ConversionResult(input_path=input_path, output_format=opts.output_format)
    flt = opts.filter if (opts.filter and opts.filter.active) else None
    res.filter_description = flt.describe() if flt else "无（转换全部报文）"
    temps: list[_TempOutput] = []
    reader: Optional[LogReader] = None
    try:
        if opts.output_format not in FORMATS:
            raise ValueError(f"不支持的输出格式: {opts.output_format}")
        if not input_path.is_file():
            raise FileNotFoundError(f"输入文件不存在: {input_path}")
        reader = open_log(input_path)
        res.input_format = reader.format
        res.warnings.extend(reader.warnings)
        out_dir = output_dir_for(input_path, opts)
        out_dir.mkdir(parents=True, exist_ok=True)

        if opts.output_format == "txt":
            _convert_ascii(reader, input_path, out_dir, opts, flt, res, temps, progress, cancel)
        else:
            _convert_log(reader, input_path, out_dir, opts, flt, res, temps, progress, cancel)

        if opts.output_format == "asc":
            res.warnings.append(ASC_PRECISION_NOTE)
        elif opts.output_format == "blf":
            res.warnings.append(BLF_PRECISION_NOTE)
        elif opts.output_format == "csv":
            res.warnings.append(CSV_FORMAT_NOTE)
        if reader.start_time is None and opts.output_format in ("asc", "blf"):
            res.warnings.append("源文件没有起始时间，输出文件头时间为占位值")
        res.skipped_objects = reader.skipped_summary()
        if res.skipped_objects:
            res.warnings.append("源文件中有 python-can 不支持的对象，未写入输出（见“未转换对象”）")
        if res.status != STATUS_SKIPPED:
            res.status = STATUS_SUCCESS
    except Cancelled:
        res.status = STATUS_CANCELLED
        res.error = "用户取消，未完成的临时输出已删除"
    except (struct.error, zlib.error, BLFParseError, EOFError) as e:
        res.status = STATUS_FAILED
        res.error = f"文件损坏或被截断（{type(e).__name__}: {e}）"
    except UnsupportedFormatError as e:
        res.status = STATUS_FAILED
        res.error = f"未知或不支持的文件格式: {e}"
    except PermissionError as e:
        res.status = STATUS_FAILED
        res.error = f"权限不足: {e}"
    except OSError as e:
        res.status = STATUS_FAILED
        if getattr(e, "errno", None) == 28:
            res.error = f"磁盘空间不足: {e}"
        else:
            res.error = f"文件读写错误: {e}"
    except Exception as e:  # corrupt files, parser errors
        res.status = STATUS_FAILED
        res.error = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
    finally:
        if reader is not None:
            try:
                reader.close()
            except Exception:
                pass
        for t in temps:
            t.discard()  # no-op for committed files
        if res.status in (STATUS_FAILED, STATUS_CANCELLED):
            res.outputs.clear()
        res.elapsed = time.monotonic() - t0
    return res


def _progress_fraction(reader: LogReader) -> Optional[float]:
    pos = reader.bytes_read()
    if pos is None or reader.size <= 0:
        return None
    return min(1.0, pos / reader.size)


def _iterate(reader: LogReader, res: ConversionResult, progress, cancel):
    n = 0
    stats = res.stats
    for msg in reader:
        stats.add(msg)
        n += 1
        if n % PROGRESS_EVERY == 0:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if progress is not None:
                progress(_progress_fraction(reader), n)
        yield msg
    if cancel is not None and cancel.is_set():
        raise Cancelled()
    if progress is not None:
        progress(1.0, n)


def _convert_log(reader, input_path, out_dir, opts, flt, res, temps, progress, cancel) -> None:
    candidate = out_dir / (input_path.stem + FORMATS[opts.output_format])
    if resolve_output(candidate, input_path, opts.conflict) is None:
        res.status = STATUS_SKIPPED
        res.error = f"输出文件已存在，按设置跳过: {candidate}"
        return
    tmp = _TempOutput(candidate)
    temps.append(tmp)
    writer = _open_writer(opts.output_format, tmp.tmp, reader, opts)
    written = 0
    try:
        for msg in _iterate(reader, res, progress, cancel):
            if flt is not None and not flt.matches(msg):
                continue
            writer.write(msg)
            written += 1
    except BaseException:
        writer.abort()
        raise
    writer.close()
    res.messages_written = written
    final = tmp.commit(input_path, opts.conflict)
    if final is None:
        res.status = STATUS_SKIPPED
        res.error = f"输出文件已存在，按设置跳过: {candidate}"
    else:
        res.outputs.append(final)


def _convert_ascii(reader, input_path, out_dir, opts, flt, res, temps, progress, cancel) -> None:
    ao = opts.ascii
    wanted = set(ao.groups) if ao.groups else None
    ext = ".bin" if ao.raw_binary else ".txt"
    sinks: dict[ax.GroupKey, tuple[_TempOutput, object, ax.TextSink]] = {}
    frames: Counter = Counter()
    res.warnings.append("ASCII 调试日志 TXT 不是 Vector ASC 格式")
    res.warnings.append(f"末尾填充规则: {ax.PAD_RULES_TEXT[ao.pad_rule]}")
    if not ao.raw_binary:
        res.warnings.append("非可打印字节以 \\xHH 转义，反斜杠写为 \\\\；CR/LF/TAB 原样保留")
    try:
        for msg in _iterate(reader, res, progress, cancel):
            if msg.is_error_frame or msg.is_remote_frame:
                continue
            if flt is not None and not flt.matches(msg):
                continue
            key = ax.GroupKey.of(msg)
            if wanted is not None and key not in wanted:
                continue
            entry = sinks.get(key)
            if entry is None:
                cand = out_dir / f"{input_path.stem}_{key.label()}{ext}"
                tmp = _TempOutput(cand)
                temps.append(tmp)
                if ao.raw_binary:
                    fp = open(tmp.tmp, "wb")
                else:
                    fp = open(tmp.tmp, "w", encoding="utf-8", newline="")
                entry = sinks[key] = (tmp, fp, ax.TextSink(ao.timestamps))
            tmp, fp, sink = entry
            payload = ax.strip_padding(bytes(msg.data or b""), ao.pad_rule)
            if ao.raw_binary:
                fp.write(payload)
            else:
                fp.write(sink.feed(payload, float(msg.timestamp or 0.0)))
            frames[key] += 1
    except BaseException:
        for _, fp, _ in sinks.values():
            try:
                fp.close()
            except Exception:
                pass
        raise
    for _, fp, _ in sinks.values():
        fp.close()
    if wanted:
        for k in wanted - set(sinks):
            res.warnings.append(f"未找到分组 {k.describe()}，未生成文件")
    if not sinks:
        res.warnings.append("没有匹配的数据帧，未生成 TXT 文件")
    for key, (tmp, _, _) in sinks.items():
        final = tmp.commit(input_path, opts.conflict)
        if final is not None:
            res.outputs.append(final)
            res.warnings.append(f"{key.describe()}: {frames[key]} 帧 -> {final.name}")
        else:
            res.warnings.append(f"{key.describe()}: 输出已存在，按设置跳过")
    res.messages_written = sum(frames.values())


def collect_inputs(paths: list[Path], recursive: bool = True) -> list[Path]:
    """Expand directories to BLF/ASC files; keep explicit files as given."""
    out: list[Path] = []
    seen: set[str] = set()
    for p in paths:
        p = Path(p)
        if p.is_dir():
            it = p.rglob("*") if recursive else p.glob("*")
            cands = sorted(x for x in it if x.is_file() and x.suffix.lower() in INPUT_EXTENSIONS)
        else:
            cands = [p]
        for c in cands:
            key = os.path.normcase(str(c.resolve()))
            if key not in seen:
                seen.add(key)
                out.append(c)
    return out
