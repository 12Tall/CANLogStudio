"""File conversion page: drop area, task list, output/filter/ASCII settings,
start/cancel, progress and conversion log."""

from __future__ import annotations

import datetime as _dt
import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSplitter,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from core import ascii_extract as ax
from core.converter import (
    CONFLICT_OVERWRITE,
    CONFLICT_RENAME,
    CONFLICT_SKIP,
    STATUS_CANCELLED,
    STATUS_FAILED,
    STATUS_SKIPPED,
    STATUS_SUCCESS,
    STATUS_TEXT,
    AsciiOptions,
    ConversionResult,
    ConvertOptions,
    collect_inputs,
)
from core.message_filter import FRAME_ANY, FRAME_EXT, FRAME_STD, FilterSyntaxError, MessageFilter
from core.readers import UnsupportedFormatError, detect_format
from utils.config import Config
from utils.i18n import tr
from workers.convert_worker import ConvertWorker

COL_NAME, COL_PATH, COL_SIZE, COL_FMT, COL_STATUS, COL_PROGRESS, COL_COUNT, COL_ERROR = range(8)

OUTPUT_FORMATS = [
    ("asc", "Vector ASC (.asc)"),
    ("blf", "Vector BLF (.blf)"),
    ("csv", "CSV 表格 (.csv)"),
    ("txt", "ASCII 调试日志 TXT（非 Vector ASC）"),
]
CONFLICTS = [
    (CONFLICT_RENAME, "自动编号（默认）"),
    (CONFLICT_SKIP, "跳过"),
    (CONFLICT_OVERWRITE, "覆盖已有输出（从不覆盖源文件）"),
]


def human_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


class DropArea(QFrame):
    files_dropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("dropArea")
        self.setAcceptDrops(True)
        self.setMinimumHeight(56)
        lay = QHBoxLayout(self)
        label = QLabel(tr("将 BLF / ASC 文件或文件夹拖拽到此处，或使用上方工具栏添加"))
        label.setObjectName("hint")
        label.setAlignment(Qt.AlignCenter)
        lay.addWidget(label)

    def _set_active(self, on: bool) -> None:
        self.setProperty("dragActive", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._set_active(True)

    def dragLeaveEvent(self, e):
        self._set_active(False)

    def dropEvent(self, e):
        self._set_active(False)
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            e.acceptProposedAction()


class ConverterPage(QWidget):
    busy_changed = Signal(bool)

    def __init__(self, config: Config, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self.setAcceptDrops(True)
        self.results: dict[int, ConversionResult] = {}
        self._thread: Optional[QThread] = None
        self._worker: Optional[ConvertWorker] = None
        self._counts = {k: 0 for k in STATUS_TEXT}
        self._msgs_done = 0
        self._row_msgs: dict[int, int] = {}
        self._build()
        self.load_preferences()

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 6, 10, 10)
        root.addWidget(self._build_toolbar())

        splitter = QSplitter(Qt.Vertical)
        splitter.setChildrenCollapsible(False)

        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        self.drop = DropArea()
        self.drop.files_dropped.connect(self.add_paths)
        tl.addWidget(self.drop)
        self.table = self._build_table()
        tl.addWidget(self.table, 1)
        splitter.addWidget(top)

        settings = QWidget()
        sl = QHBoxLayout(settings)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(self._build_output_group(), 1)
        sl.addWidget(self._build_filter_group(), 1)
        sl.addWidget(self._build_ascii_group(), 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(settings)
        splitter.addWidget(scroll)

        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addLayout(self._build_run_row())
        bl.addWidget(self._build_log(), 1)
        splitter.addWidget(bottom)
        splitter.setSizes([300, 260, 220])
        root.addWidget(splitter, 1)
        self._on_format_changed()

    def _build_toolbar(self) -> QToolBar:
        tb = QToolBar()
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        st = self.style()
        self.act_add_files = QAction(st.standardIcon(QStyle.SP_FileIcon), tr("添加文件"), self)
        self.act_add_files.setShortcut(QKeySequence.Open)
        self.act_add_dir = QAction(st.standardIcon(QStyle.SP_DirIcon), tr("添加目录"), self)
        self.act_remove = QAction(st.standardIcon(QStyle.SP_DialogDiscardButton), tr("移除选中"), self)
        self.act_remove.setShortcut(QKeySequence.Delete)
        self.act_clear = QAction(st.standardIcon(QStyle.SP_TrashIcon), tr("清空列表"), self)
        self.act_open_out = QAction(st.standardIcon(QStyle.SP_DirOpenIcon), tr("打开输出目录"), self)
        self.act_show_error = QAction(st.standardIcon(QStyle.SP_MessageBoxWarning), tr("查看失败原因"), self)
        self.act_add_files.triggered.connect(self.choose_files)
        self.act_add_dir.triggered.connect(self.choose_dir)
        self.act_remove.triggered.connect(self.remove_selected)
        self.act_clear.triggered.connect(self.clear_list)
        self.act_open_out.triggered.connect(self.open_output_dir)
        self.act_show_error.triggered.connect(self.show_selected_result)
        for a in (self.act_add_files, self.act_add_dir, self.act_remove, self.act_clear):
            tb.addAction(a)
        tb.addSeparator()
        tb.addAction(self.act_open_out)
        tb.addAction(self.act_show_error)
        return tb

    def _build_table(self) -> QTableWidget:
        t = QTableWidget(0, 8)
        t.setHorizontalHeaderLabels(
            [tr("名称"), tr("路径"), tr("大小"), tr("格式"), tr("状态"), tr("进度"), tr("报文数"), tr("错误信息")]
        )
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setAlternatingRowColors(True)
        t.verticalHeader().setVisible(False)
        h = t.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setSectionResizeMode(COL_ERROR, QHeaderView.Stretch)
        for col, w in ((COL_NAME, 200), (COL_PATH, 260), (COL_SIZE, 80), (COL_FMT, 60),
                       (COL_STATUS, 70), (COL_PROGRESS, 120), (COL_COUNT, 80)):
            t.setColumnWidth(col, w)
        t.doubleClicked.connect(lambda _: self.show_selected_result())
        return t

    def _build_output_group(self) -> QGroupBox:
        g = QGroupBox(tr("输出设置"))
        f = QFormLayout(g)
        self.fmt_combo = QComboBox()
        for key, label in OUTPUT_FORMATS:
            self.fmt_combo.addItem(tr(label), key)
        self.fmt_combo.currentIndexChanged.connect(self._on_format_changed)
        f.addRow(tr("输出格式"), self.fmt_combo)

        self.rb_source = QRadioButton(tr("源文件所在目录"))
        self.rb_custom = QRadioButton(tr("自定义目录"))
        bg = QButtonGroup(self)
        bg.addButton(self.rb_source)
        bg.addButton(self.rb_custom)
        self.rb_source.setChecked(True)
        self.out_dir_edit = QLineEdit()
        self.out_dir_edit.setPlaceholderText(tr("选择输出目录"))
        browse = QPushButton(tr("浏览…"))
        browse.clicked.connect(self.choose_output_dir)
        row = QHBoxLayout()
        row.addWidget(self.out_dir_edit, 1)
        row.addWidget(browse)
        self.rb_custom.toggled.connect(lambda on: (self.out_dir_edit.setEnabled(on), browse.setEnabled(on)))
        self.out_dir_edit.setEnabled(False)
        browse.setEnabled(False)
        box = QVBoxLayout()
        box.addWidget(self.rb_source)
        box.addWidget(self.rb_custom)
        box.addLayout(row)
        f.addRow(tr("输出目录"), box)

        self.conflict_combo = QComboBox()
        for key, label in CONFLICTS:
            self.conflict_combo.addItem(tr(label), key)
        f.addRow(tr("同名文件"), self.conflict_combo)
        self.csv_bom = QCheckBox(tr("CSV 使用 UTF-8 BOM（便于 Excel 打开）"))
        f.addRow("", self.csv_bom)
        note = QLabel(tr("默认保持原文件名，仅修改扩展名；先写临时文件，成功后再生成正式文件。"))
        note.setObjectName("hint")
        note.setWordWrap(True)
        f.addRow(note)
        return g

    def _build_filter_group(self) -> QGroupBox:
        g = QGroupBox(tr("筛选（默认关闭，转换全部报文）"))
        g.setCheckable(True)
        g.setChecked(False)
        self.filter_group = g
        f = QFormLayout(g)
        self.ids_edit = QLineEdit()
        self.ids_edit.setPlaceholderText(tr("例: 123, 18FEF100x, 100-1FF, 7DFs"))
        self.ids_edit.setToolTip(
            tr("十六进制 ID，逗号分隔；区间用 -；后缀 x=仅扩展帧，s=仅标准帧，无后缀=两者均可")
        )
        f.addRow(tr("CAN ID"), self.ids_edit)
        self.frame_combo = QComboBox()
        self.frame_combo.addItem(tr("全部"), FRAME_ANY)
        self.frame_combo.addItem(tr("仅标准帧 (11 位)"), FRAME_STD)
        self.frame_combo.addItem(tr("仅扩展帧 (29 位)"), FRAME_EXT)
        f.addRow(tr("帧类型"), self.frame_combo)
        self.ch_edit = QLineEdit()
        self.ch_edit.setPlaceholderText(tr("例: 1, 2（与文件中的通道编号一致）"))
        f.addRow(tr("通道"), self.ch_edit)

        self.t_start_on = QCheckBox(tr("开始"))
        self.t_start = QDoubleSpinBox()
        self.t_end_on = QCheckBox(tr("结束"))
        self.t_end = QDoubleSpinBox()
        for sp in (self.t_start, self.t_end):
            sp.setDecimals(6)
            sp.setRange(0, 1e9)
            sp.setSuffix(" s")
            sp.setEnabled(False)
        self.t_start_on.toggled.connect(self.t_start.setEnabled)
        self.t_end_on.toggled.connect(self.t_end.setEnabled)
        grid = QGridLayout()
        grid.addWidget(self.t_start_on, 0, 0)
        grid.addWidget(self.t_start, 0, 1)
        grid.addWidget(self.t_end_on, 1, 0)
        grid.addWidget(self.t_end, 1, 1)
        f.addRow(tr("时间范围"), grid)
        self.err_frames = QCheckBox(tr("包含错误帧"))
        self.err_frames.setChecked(True)
        f.addRow("", self.err_frames)
        note = QLabel(tr("时间相对源日志测量起点（秒）。筛选不重置时间基准，输出保留原始时间。"))
        note.setObjectName("hint")
        note.setWordWrap(True)
        f.addRow(note)
        return g

    def _build_ascii_group(self) -> QGroupBox:
        g = QGroupBox(tr("ASCII 调试日志提取（P1）"))
        self.ascii_group = g
        f = QFormLayout(g)
        warn = QLabel(tr("此 TXT 为调试文本流，不是 Vector ASC 日志。"))
        warn.setObjectName("warnNote")
        warn.setWordWrap(True)
        f.addRow(warn)
        self.groups_edit = QLineEdit()
        self.groups_edit.setPlaceholderText(tr("例: 1:0EA80000x:Rx; 2:7E8 （留空=全部分组）"))
        self.groups_edit.setToolTip(tr("格式 通道:ID[x][:Rx|Tx]，x 表示扩展帧；多组用分号分隔，每组单独导出"))
        f.addRow(tr("分组"), self.groups_edit)
        scan = QPushButton(tr("扫描分组 / 预览…"))
        scan.clicked.connect(self.open_ascii_preview)
        f.addRow("", scan)
        self.pad_combo = QComboBox()
        for key in (ax.PAD_NONE, ax.PAD_00, ax.PAD_FF, ax.PAD_BOTH):
            self.pad_combo.addItem(tr(ax.PAD_RULES_TEXT[key]), key)
        f.addRow(tr("末尾填充"), self.pad_combo)
        self.rb_text = QRadioButton(tr("文本（不可打印字节转义为 \\xHH）"))
        self.rb_raw = QRadioButton(tr("原始二进制 (.bin)"))
        self.rb_text.setChecked(True)
        bg = QButtonGroup(self)
        bg.addButton(self.rb_text)
        bg.addButton(self.rb_raw)
        box = QVBoxLayout()
        box.addWidget(self.rb_text)
        box.addWidget(self.rb_raw)
        f.addRow(tr("导出方式"), box)
        self.ts_check = QCheckBox(tr("每行标注时间戳 [秒]"))
        self.rb_raw.toggled.connect(lambda on: self.ts_check.setEnabled(not on))
        f.addRow("", self.ts_check)
        return g

    def _build_run_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.start_btn = QPushButton(tr("开始转换"))
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton(tr("取消"))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel)
        self.total_bar = QProgressBar()
        self.total_bar.setFormat(tr("总进度 %v / %m"))
        self.total_bar.setValue(0)
        self.total_bar.setMaximum(1)
        self.stats_label = QLabel(tr("就绪"))
        row.addWidget(self.start_btn)
        row.addWidget(self.cancel_btn)
        row.addWidget(self.total_bar, 1)
        row.addWidget(self.stats_label)
        return row

    def _build_log(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        head.addWidget(QLabel(tr("转换日志")))
        head.addStretch(1)
        copy = QPushButton(tr("复制日志"))
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.log_view.toPlainText()))
        export = QPushButton(tr("导出日志…"))
        export.clicked.connect(self.export_log)
        clear = QPushButton(tr("清空日志"))
        clear.clicked.connect(lambda: self.log_view.clear())
        for b in (copy, export, clear):
            head.addWidget(b)
        lay.addLayout(head)
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("logView")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(50000)
        lay.addWidget(self.log_view, 1)
        return w

    # ------------------------------------------------------------------ preferences
    def load_preferences(self) -> None:
        c = self.config
        idx = self.fmt_combo.findData(c.get("output_format"))
        self.fmt_combo.setCurrentIndex(max(0, idx))
        if c.get("output_mode") == "custom":
            self.rb_custom.setChecked(True)
        else:
            self.rb_source.setChecked(True)
        self.out_dir_edit.setText(c.get("output_dir") or "")
        idx = self.conflict_combo.findData(c.get("conflict"))
        self.conflict_combo.setCurrentIndex(max(0, idx))
        self.csv_bom.setChecked(c.get("csv_bom"))

    def save_preferences(self) -> None:
        c = self.config
        c.set("output_format", self.fmt_combo.currentData())
        c.set("output_mode", "custom" if self.rb_custom.isChecked() else "source")
        c.set("output_dir", self.out_dir_edit.text())
        c.set("conflict", self.conflict_combo.currentData())
        c.set("csv_bom", self.csv_bom.isChecked())

    def _on_format_changed(self, *_):
        fmt = self.fmt_combo.currentData()
        self.ascii_group.setVisible(fmt == "txt")
        self.csv_bom.setEnabled(fmt == "csv")

    # ------------------------------------------------------------------ file list
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        self.add_paths(paths)

    def choose_files(self) -> None:
        start = self.config.get("last_input_dir") or str(Path.home())
        files, _ = QFileDialog.getOpenFileNames(
            self, tr("选择日志文件"), start, tr("CAN 日志 (*.blf *.asc);;所有文件 (*)")
        )
        if files:
            self.config.set("last_input_dir", str(Path(files[0]).parent))
            self.add_paths([Path(f) for f in files])

    def choose_dir(self) -> None:
        start = self.config.get("last_input_dir") or str(Path.home())
        d = QFileDialog.getExistingDirectory(self, tr("选择包含日志的目录"), start)
        if d:
            self.config.set("last_input_dir", d)
            self.add_paths([Path(d)])

    def choose_output_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, tr("选择输出目录"), self.out_dir_edit.text() or str(Path.home()))
        if d:
            self.out_dir_edit.setText(d)
            self.rb_custom.setChecked(True)

    def _existing_keys(self) -> set[str]:
        return {
            os.path.normcase(str(Path(self.table.item(r, COL_PATH).data(Qt.UserRole)).resolve()))
            for r in range(self.table.rowCount())
        }

    def add_paths(self, paths: list[Path]) -> int:
        if self.is_busy():
            return 0
        existing = self._existing_keys()
        added = dup = 0
        for p in collect_inputs(paths, recursive=self.config.get("recursive")):
            key = os.path.normcase(str(p.resolve()))
            if key in existing:
                dup += 1
                continue
            existing.add(key)
            self._append_row(p)
            added += 1
        if dup:
            self.log(tr(f"已忽略 {dup} 个重复文件"))
        return added

    def _append_row(self, p: Path) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        try:
            size = p.stat().st_size
            fmt = detect_format(p).upper()
        except UnsupportedFormatError:
            fmt = tr("未知")
        except OSError:
            size, fmt = 0, tr("不可读")
        name = QTableWidgetItem(p.name)
        path = QTableWidgetItem(str(p.parent))
        path.setData(Qt.UserRole, str(p))
        path.setToolTip(str(p))
        size_item = QTableWidgetItem(human_size(size))
        size_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        for col, it in ((COL_NAME, name), (COL_PATH, path), (COL_SIZE, size_item),
                        (COL_FMT, QTableWidgetItem(fmt)), (COL_STATUS, QTableWidgetItem(tr("等待"))),
                        (COL_COUNT, QTableWidgetItem("")), (COL_ERROR, QTableWidgetItem(""))):
            self.table.setItem(r, col, it)
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(0)
        bar.setTextVisible(True)
        self.table.setCellWidget(r, COL_PROGRESS, bar)

    def row_path(self, row: int) -> Path:
        return Path(self.table.item(row, COL_PATH).data(Qt.UserRole))

    def remove_selected(self) -> None:
        if self.is_busy():
            return
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
        self.results.clear()

    def clear_list(self) -> None:
        if self.is_busy():
            return
        self.table.setRowCount(0)
        self.results.clear()

    # ------------------------------------------------------------------ options
    def build_options(self) -> ConvertOptions:
        fmt = self.fmt_combo.currentData()
        out_dir = None
        if self.rb_custom.isChecked():
            text = self.out_dir_edit.text().strip()
            if not text:
                raise ValueError(tr("请选择自定义输出目录"))
            out_dir = Path(text)
        flt = None
        if self.filter_group.isChecked():
            flt = MessageFilter.from_text(
                ids=self.ids_edit.text(),
                frame_type=self.frame_combo.currentData(),
                channels=self.ch_edit.text(),
                time_start=self.t_start.value() if self.t_start_on.isChecked() else None,
                time_end=self.t_end.value() if self.t_end_on.isChecked() else None,
                include_error_frames=self.err_frames.isChecked(),
            )
        ascii_opts = AsciiOptions()
        if fmt == "txt":
            ascii_opts = AsciiOptions(
                groups=ax.parse_group_spec(self.groups_edit.text()) or None,
                pad_rule=self.pad_combo.currentData(),
                raw_binary=self.rb_raw.isChecked(),
                timestamps=self.ts_check.isChecked() and not self.rb_raw.isChecked(),
            )
        return ConvertOptions(
            output_format=fmt,
            output_dir=out_dir,
            conflict=self.conflict_combo.currentData(),
            csv_bom=self.csv_bom.isChecked(),
            filter=flt,
            ascii=ascii_opts,
        )

    # ------------------------------------------------------------------ run
    def is_busy(self) -> bool:
        return self._thread is not None

    def start(self) -> None:
        if self.is_busy():
            return
        if self.table.rowCount() == 0:
            QMessageBox.information(self, tr("提示"), tr("请先添加要转换的文件"))
            return
        try:
            opts = self.build_options()
        except (ValueError, FilterSyntaxError) as e:
            QMessageBox.warning(self, tr("设置有误"), str(e))
            return
        self.save_preferences()
        jobs = []
        for r in range(self.table.rowCount()):
            jobs.append((r, self.row_path(r)))
            self.table.item(r, COL_STATUS).setText(tr("等待"))
            self.table.item(r, COL_ERROR).setText("")
            self.table.item(r, COL_COUNT).setText("")
            bar = self.table.cellWidget(r, COL_PROGRESS)
            bar.setRange(0, 100)
            bar.setValue(0)
        self.results.clear()
        self._counts = {k: 0 for k in STATUS_TEXT}
        self._msgs_done = 0
        self._row_msgs = {}
        self.total_bar.setMaximum(len(jobs))
        self.total_bar.setValue(0)
        self.log("=" * 60)
        self.log(tr(f"开始批量转换：{len(jobs)} 个文件 -> {opts.output_format.upper()}，"
                    f"输出目录：{opts.output_dir or '源文件所在目录'}，同名策略：{self.conflict_combo.currentText()}"))
        self.log(tr("筛选条件：") + (opts.filter.describe() if opts.filter else "无（转换全部报文）"))

        self._thread = QThread(self)
        self._worker = ConvertWorker(jobs, opts)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.file_started.connect(self._on_file_started)
        self._worker.file_progress.connect(self._on_file_progress)
        self._worker.file_finished.connect(self._on_file_finished)
        self._worker.batch_finished.connect(self._on_batch_finished)
        self._set_busy(True)
        self._thread.start()

    def cancel(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self.cancel_btn.setEnabled(False)
            self.stats_label.setText(tr("正在取消…"))

    def _set_busy(self, busy: bool) -> None:
        self.start_btn.setEnabled(not busy)
        self.cancel_btn.setEnabled(busy)
        for a in (self.act_add_files, self.act_add_dir, self.act_remove, self.act_clear):
            a.setEnabled(not busy)
        self.drop.setEnabled(not busy)
        self.busy_changed.emit(busy)

    def _on_file_started(self, row: int) -> None:
        self.table.item(row, COL_STATUS).setText(tr("转换中"))
        self.table.scrollToItem(self.table.item(row, COL_NAME))

    def _on_file_progress(self, row: int, frac: float, n: int) -> None:
        bar: QProgressBar = self.table.cellWidget(row, COL_PROGRESS)
        if frac < 0:
            bar.setRange(0, 0)  # indeterminate: no made-up percentage
        else:
            if bar.maximum() == 0:
                bar.setRange(0, 100)
            bar.setValue(int(frac * 100))
        self.table.item(row, COL_COUNT).setText(str(n))
        self._row_msgs[row] = n
        self._update_stats()

    def _on_file_finished(self, row: int, res: ConversionResult) -> None:
        self.results[row] = res
        self._counts[res.status] = self._counts.get(res.status, 0) + 1
        self._row_msgs[row] = res.stats.total
        bar: QProgressBar = self.table.cellWidget(row, COL_PROGRESS)
        bar.setRange(0, 100)
        bar.setValue(100 if res.status == STATUS_SUCCESS else bar.value())
        self.table.item(row, COL_STATUS).setText(tr(STATUS_TEXT.get(res.status, res.status)))
        self.table.item(row, COL_COUNT).setText(f"{res.messages_written}/{res.stats.total}")
        self.table.item(row, COL_COUNT).setToolTip(tr("已写出 / 已读取"))
        err = res.error
        if res.status == STATUS_SUCCESS and res.skipped_objects:
            err = tr("有未转换对象，详见日志")
        self.table.item(row, COL_ERROR).setText(err)
        self.table.item(row, COL_ERROR).setToolTip(err)
        color = {STATUS_FAILED: Qt.red, STATUS_CANCELLED: Qt.darkYellow, STATUS_SKIPPED: Qt.gray}.get(res.status)
        if color is not None:
            self.table.item(row, COL_STATUS).setForeground(color)
        else:
            self.table.item(row, COL_STATUS).setData(Qt.ForegroundRole, None)
        self.total_bar.setValue(self.total_bar.value() + 1)
        self.log("-" * 60)
        for line in res.log_lines():
            self.log(line)
        self._update_stats()

    def _on_batch_finished(self, elapsed: float, cancelled: bool) -> None:
        if cancelled:
            for r in range(self.table.rowCount()):
                if r not in self.results:
                    self.table.item(r, COL_STATUS).setText(tr("未执行"))
        c = self._counts
        summary = (
            f"完成：成功 {c.get(STATUS_SUCCESS, 0)}，失败 {c.get(STATUS_FAILED, 0)}，"
            f"取消 {c.get(STATUS_CANCELLED, 0)}，跳过 {c.get(STATUS_SKIPPED, 0)}；"
            f"报文 {sum(self._row_msgs.values())}；耗时 {elapsed:.2f} s"
        )
        self.log("=" * 60)
        self.log(tr(summary))
        self.stats_label.setText(tr(summary))
        self._thread.quit()
        self._thread.wait()
        self._worker.deleteLater()
        self._thread.deleteLater()
        self._thread = None
        self._worker = None
        self._set_busy(False)

    def _update_stats(self) -> None:
        c = self._counts
        self.stats_label.setText(
            tr(
                f"已处理报文 {sum(self._row_msgs.values())} | 成功 {c.get(STATUS_SUCCESS, 0)} "
                f"失败 {c.get(STATUS_FAILED, 0)} 取消 {c.get(STATUS_CANCELLED, 0)} 跳过 {c.get(STATUS_SKIPPED, 0)}"
            )
        )

    # ------------------------------------------------------------------ misc actions
    def log(self, text: str) -> None:
        stamp = _dt.datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{stamp}] {text}")

    def export_log(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, tr("导出转换日志"), str(Path.home() / "CANLogStudio_log.txt"), tr("文本文件 (*.txt)")
        )
        if path:
            try:
                Path(path).write_text(self.log_view.toPlainText(), encoding="utf-8")
            except OSError as e:
                QMessageBox.warning(self, tr("导出失败"), str(e))

    def _selected_row(self) -> Optional[int]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return rows[0] if rows else None

    def open_output_dir(self) -> None:
        row = self._selected_row()
        target: Optional[Path] = None
        if row is not None and row in self.results and self.results[row].outputs:
            target = self.results[row].outputs[0].parent
        elif self.rb_custom.isChecked() and self.out_dir_edit.text().strip():
            target = Path(self.out_dir_edit.text().strip())
        elif row is not None:
            target = self.row_path(row).parent
        if target is None:
            QMessageBox.information(self, tr("提示"), tr("请选择一个文件或设置自定义输出目录"))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def show_selected_result(self) -> None:
        row = self._selected_row()
        if row is None:
            return
        res = self.results.get(row)
        if res is None:
            QMessageBox.information(self, tr("转换结果"), tr("该文件尚未转换"))
            return
        box = QMessageBox(self)
        box.setWindowTitle(tr("转换结果") + f" - {res.input_path.name}")
        box.setIcon(QMessageBox.Warning if res.status == STATUS_FAILED else QMessageBox.Information)
        box.setText(tr(STATUS_TEXT.get(res.status, res.status)) + (f"：{res.error}" if res.error else ""))
        box.setDetailedText("\n".join(res.log_lines()))
        box.exec()

    def open_ascii_preview(self) -> None:
        from ui.ascii_preview import AsciiPreviewDialog

        row = self._selected_row()
        if row is None:
            if self.table.rowCount() == 0:
                QMessageBox.information(self, tr("提示"), tr("请先添加并选中一个 BLF/ASC 文件"))
                return
            row = 0
        dlg = AsciiPreviewDialog(self.row_path(row), self.pad_combo.currentData(), self)
        if dlg.exec() and dlg.selected_specs:
            existing = [s.strip() for s in self.groups_edit.text().split(";") if s.strip()]
            for s in dlg.selected_specs:
                if s not in existing:
                    existing.append(s)
            self.groups_edit.setText("; ".join(existing))
