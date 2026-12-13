"""Scan a log for ASCII debug groups and preview their payload as HEX/ASCII."""

from __future__ import annotations

import threading
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
)

from core import ascii_extract as ax
from core.readers import open_log
from utils.i18n import tr

PREVIEW_BYTES = 16 * 1024


class _Scanner(QObject):
    progress = Signal(float, int)
    finished = Signal(object, object, str)  # counts, previews, error

    def __init__(self, path: Path, pad_rule: str) -> None:
        super().__init__()
        self.path = path
        self.pad_rule = pad_rule
        self.stop = threading.Event()

    @Slot()
    def run(self) -> None:
        counts: Counter = Counter()
        previews: dict[ax.GroupKey, bytearray] = {}
        try:
            reader = open_log(self.path)
            try:
                for i, m in enumerate(reader):
                    if self.stop.is_set():
                        break
                    if m.is_error_frame or m.is_remote_frame:
                        continue
                    k = ax.GroupKey.of(m)
                    counts[k] += 1
                    buf = previews.setdefault(k, bytearray())
                    if len(buf) < PREVIEW_BYTES:
                        buf.extend(ax.strip_padding(bytes(m.data or b""), self.pad_rule))
                    if i % 5000 == 0:
                        pos = reader.bytes_read()
                        self.progress.emit(-1.0 if pos is None else pos / max(1, reader.size), i)
            finally:
                reader.close()
            self.finished.emit(counts, previews, "")
        except Exception as e:
            self.finished.emit(counts, previews, f"{type(e).__name__}: {e}")


class AsciiPreviewDialog(QDialog):
    def __init__(self, path: Path, pad_rule: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("ASCII 调试日志分组") + f" - {path.name}")
        self.resize(900, 620)
        self.selected_specs: list[str] = []
        self._previews: dict = {}
        self._keys: list[ax.GroupKey] = []

        lay = QVBoxLayout(self)
        info = QLabel(
            tr("按 通道 / ID / 帧类型 / 方向 分组，同组按源文件顺序拼接 DATA。预览为每组前 16 KB，"
               f"末尾填充规则：{ax.PAD_RULES_TEXT[pad_rule]}。此 TXT 不是 Vector ASC。")
        )
        info.setWordWrap(True)
        lay.addWidget(info)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        lay.addWidget(self.bar)

        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([tr("通道"), tr("ID"), tr("帧类型"), tr("方向"), tr("帧数")])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self._show_preview)
        split.addWidget(self.table)

        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        self.tabs = QTabWidget()
        self.ascii_view = QPlainTextEdit(readOnly=True)
        self.hex_view = QPlainTextEdit(readOnly=True)
        for v in (self.ascii_view, self.hex_view):
            v.setFont(mono)
            v.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.tabs.addTab(self.ascii_view, "ASCII")
        self.tabs.addTab(self.hex_view, "HEX")
        split.addWidget(self.tabs)
        split.setSizes([220, 380])
        lay.addWidget(split, 1)

        buttons = QDialogButtonBox()
        self.add_btn = buttons.addButton(tr("添加选中分组到导出"), QDialogButtonBox.AcceptRole)
        buttons.addButton(QDialogButtonBox.Close)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        self._thread = QThread(self)
        self._scanner = _Scanner(path, pad_rule)
        self._scanner.moveToThread(self._thread)
        self._thread.started.connect(self._scanner.run)
        self._scanner.progress.connect(self._on_progress)
        self._scanner.finished.connect(self._on_finished)
        self._thread.start()

    def _on_progress(self, frac: float, n: int) -> None:
        if frac >= 0:
            self.bar.setRange(0, 100)
            self.bar.setValue(int(frac * 100))
        self.bar.setFormat(tr(f"已扫描 {n} 帧"))

    def _on_finished(self, counts: Counter, previews: dict, error: str) -> None:
        self._thread.quit()
        self._thread.wait()
        self.bar.setRange(0, 100)
        self.bar.setValue(100)
        self.bar.setFormat(tr("扫描完成") if not error else tr("扫描失败: ") + error)
        self._previews = previews
        self._keys = sorted(counts, key=lambda k: (k.channel or 0, k.is_extended, k.arbitration_id, not k.is_rx))
        self.table.setRowCount(len(self._keys))
        for r, k in enumerate(self._keys):
            ident = f"0x{k.arbitration_id:08X}" if k.is_extended else f"0x{k.arbitration_id:03X}"
            vals = [str(k.channel), ident, tr("扩展帧") if k.is_extended else tr("标准帧"),
                    "Rx" if k.is_rx else "Tx", str(counts[k])]
            for c, v in enumerate(vals):
                self.table.setItem(r, c, QTableWidgetItem(v))

    def _show_preview(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        if not rows:
            return
        data = bytes(self._previews.get(self._keys[rows[0]], b""))
        self.ascii_view.setPlainText(ax.escape_bytes(data))
        self.hex_view.setPlainText(ax.hex_preview(data, PREVIEW_BYTES))

    def _accept(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        for r in rows:
            k = self._keys[r]
            ident = f"{k.arbitration_id:08X}x" if k.is_extended else f"{k.arbitration_id:X}s"
            self.selected_specs.append(f"{k.channel}:{ident}:{'Rx' if k.is_rx else 'Tx'}")
        self.accept()

    def done(self, r: int) -> None:
        self._scanner.stop.set()
        self._thread.quit()
        self._thread.wait(3000)
        super().done(r)
