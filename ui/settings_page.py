"""Settings page: theme, language, default output options, about/licenses."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

import can
import PySide6
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import APP_NAME, __version__
from utils.config import Config
from utils.i18n import AVAILABLE_LANGUAGES, tr

NOTICES = Path(__file__).resolve().parent.parent / "THIRD_PARTY_NOTICES.md"


class SettingsPage(QWidget):
    theme_changed = Signal(str)
    defaults_restored = Signal()

    def __init__(self, config: Config, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)

        g = QGroupBox(tr("外观"))
        f = QFormLayout(g)
        self.theme = QComboBox()
        for key, label in (("system", "跟随系统"), ("light", "浅色"), ("dark", "深色")):
            self.theme.addItem(tr(label), key)
        self.theme.currentIndexChanged.connect(self._theme_changed)
        f.addRow(tr("主题"), self.theme)
        self.lang = QComboBox()
        for code, label in AVAILABLE_LANGUAGES.items():
            self.lang.addItem(label, code)
        self.lang.setEnabled(False)
        f.addRow(tr("界面语言"), self.lang)
        hint = QLabel(tr("V1.0 仅提供中文界面；英文 / 日文将在后续版本提供。高 DPI 缩放跟随系统设置。"))
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        f.addRow(hint)
        lay.addWidget(g)

        g = QGroupBox(tr("文件处理"))
        f = QFormLayout(g)
        self.recursive = QCheckBox(tr("添加目录时包含子目录"))
        self.recursive.toggled.connect(lambda on: self.config.set("recursive", on))
        f.addRow("", self.recursive)
        f.addRow(QLabel(tr("默认单后台任务顺序批处理；单个文件失败不影响后续文件。")))
        lay.addWidget(g)

        g = QGroupBox(tr("偏好设置"))
        v = QVBoxLayout(g)
        self.cfg_path = QLabel()
        self.cfg_path.setWordWrap(True)
        self.cfg_path.setObjectName("hint")
        v.addWidget(self.cfg_path)
        row = QHBoxLayout()
        reset = QPushButton(tr("恢复默认设置"))
        reset.clicked.connect(self._restore)
        row.addWidget(reset)
        row.addStretch(1)
        v.addLayout(row)
        lay.addWidget(g)

        g = QGroupBox(tr("关于"))
        v = QVBoxLayout(g)
        about = QLabel(
            f"<b>{APP_NAME}</b> {__version__}<br>"
            f"Python {platform.python_version()} · PySide6 {PySide6.__version__} · python-can {can.__version__}<br>"
            + tr("完全离线运行：所有数据仅在本地处理，不联网、不上传。")
        )
        about.setWordWrap(True)
        v.addWidget(about)
        lic = QPushButton(tr("第三方许可证…"))
        lic.clicked.connect(self._show_notices)
        row = QHBoxLayout()
        row.addWidget(lic)
        row.addStretch(1)
        v.addLayout(row)
        lay.addWidget(g)
        lay.addStretch(1)
        self.load()

    def load(self) -> None:
        idx = self.theme.findData(self.config.get("theme"))
        self.theme.blockSignals(True)
        self.theme.setCurrentIndex(max(0, idx))
        self.theme.blockSignals(False)
        self.recursive.blockSignals(True)
        self.recursive.setChecked(self.config.get("recursive"))
        self.recursive.blockSignals(False)
        self.cfg_path.setText(tr("设置保存位置：") + self.config.file_path())

    def _theme_changed(self) -> None:
        key = self.theme.currentData()
        self.config.set("theme", key)
        self.theme_changed.emit(key)

    def _restore(self) -> None:
        if QMessageBox.question(self, tr("恢复默认设置"), tr("确定将所有设置恢复为默认值？")) != QMessageBox.Yes:
            return
        self.config.restore_defaults()
        self.load()
        self.theme_changed.emit(self.config.get("theme"))
        self.defaults_restored.emit()

    def _show_notices(self) -> None:
        try:
            text = NOTICES.read_text(encoding="utf-8")
        except OSError:
            text = tr("未找到 THIRD_PARTY_NOTICES.md")
        box = QMessageBox(self)
        box.setWindowTitle(tr("第三方许可证"))
        view = QPlainTextEdit(text)
        view.setReadOnly(True)
        view.setMinimumSize(640, 420)
        box.layout().addWidget(view, box.layout().rowCount(), 0, 1, box.layout().columnCount())
        box.exec()
