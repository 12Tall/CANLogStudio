"""Main window: sidebar navigation + pages (conversion, settings)."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QSize
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QStyle,
    QWidget,
)

from core import APP_NAME, __version__
from ui.converter_page import ConverterPage
from ui.settings_page import SettingsPage
from ui.theme import apply_theme
from utils.config import Config
from utils.i18n import tr


class MainWindow(QMainWindow):
    def __init__(self, config: Config) -> None:
        super().__init__()
        self.config = config
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setMinimumSize(980, 680)

        central = QWidget()
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.nav = QListWidget()
        self.nav.setObjectName("navList")
        self.nav.setFixedWidth(150)
        self.nav.setIconSize(QSize(18, 18))
        self.stack = QStackedWidget()
        lay.addWidget(self.nav)
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.converter = ConverterPage(config)
        self.settings = SettingsPage(config)
        st = self.style()
        self._add_page(st.standardIcon(QStyle.SP_FileDialogContentsView), tr("文件转换"), self.converter)
        self._add_page(st.standardIcon(QStyle.SP_FileDialogDetailedView), tr("设置"), self.settings)
        # Reserved for V2.0: 报文分析, DBC 解析
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

        self.settings.theme_changed.connect(lambda t: apply_theme(QApplication.instance(), t))
        self.settings.defaults_restored.connect(self.converter.load_preferences)
        self.statusBar().showMessage(tr("离线模式：所有数据仅在本机处理"))

        geom = config.get("window_geometry")
        if isinstance(geom, (QByteArray, bytes)) and geom:
            self.restoreGeometry(QByteArray(geom))
        else:
            self.resize(1280, 860)

    def _add_page(self, icon, title: str, widget: QWidget) -> None:
        self.nav.addItem(QListWidgetItem(icon, title))
        self.stack.addWidget(widget)

    def closeEvent(self, e) -> None:
        if self.converter.is_busy():
            ans = QMessageBox.question(self, tr("正在转换"), tr("转换仍在进行，确定取消并退出？"))
            if ans != QMessageBox.Yes:
                e.ignore()
                return
            self.converter.cancel()
            if self.converter._thread is not None:
                self.converter._thread.quit()
                self.converter._thread.wait(10000)
        self.converter.save_preferences()
        self.config.set("window_geometry", self.saveGeometry())
        self.config.s.sync()
        super().closeEvent(e)
