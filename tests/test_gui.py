"""Headless GUI smoke test: add files, convert in the background, check results."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QEventLoop, QSettings, QTimer  # noqa: E402

from fixtures import make_evcc_like_blf  # noqa: E402


@pytest.fixture(scope="module")
def app():
    a = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield a


@pytest.fixture()
def config(tmp_path: Path):
    from utils.config import Config

    return Config(QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))


def wait_idle(page, timeout_ms=20000):
    loop = QEventLoop()
    page.busy_changed.connect(lambda busy: None if busy else loop.quit())
    QTimer.singleShot(timeout_ms, loop.quit)
    if page.is_busy():
        loop.exec()


def test_main_window_converts_batch(app, config, tmp_path: Path):
    from ui.main_window import MainWindow
    from ui.theme import apply_theme

    assert apply_theme(app, "dark") == "dark"
    src = make_evcc_like_blf(tmp_path / "中文 样本.blf")
    bad = tmp_path / "broken.asc"
    bad.write_bytes(b"\x00\x01garbage")
    win = MainWindow(config)
    win.show()
    page = win.converter
    assert page.add_paths([src, bad, src]) == 2  # duplicate removed
    assert page.table.rowCount() == 2
    page.rb_custom.setChecked(True)
    page.out_dir_edit.setText(str(tmp_path / "out"))
    page.fmt_combo.setCurrentIndex(page.fmt_combo.findData("asc"))
    page.start()
    wait_idle(page)
    assert not page.is_busy()
    assert page.results[0].status == "success"
    assert page.results[1].status == "failed"
    assert (tmp_path / "out" / "中文 样本.asc").exists()
    assert "成功 1" in page.stats_label.text()
    assert "880" in page.log_view.toPlainText()
    win.close()
    # preferences persisted
    assert config.get("output_mode") == "custom"
    assert config.get("output_format") == "asc"


def test_ascii_page_options(app, config, tmp_path: Path):
    from ui.converter_page import ConverterPage

    page = ConverterPage(config)
    page.fmt_combo.setCurrentIndex(page.fmt_combo.findData("txt"))
    page.groups_edit.setText("1:0EA80000x:Rx; 2:7E8")
    opts = page.build_options()
    assert opts.output_format == "txt"
    assert len(opts.ascii.groups) == 3  # 2:7E8 without direction -> Rx and Tx
    page.filter_group.setChecked(True)
    page.ids_edit.setText("zz")
    with pytest.raises(Exception):
        page.build_options()


def test_settings_restore_defaults(app, config):
    from ui.settings_page import SettingsPage

    page = SettingsPage(config)
    page.theme.setCurrentIndex(page.theme.findData("dark"))
    assert config.get("theme") == "dark"
    config.restore_defaults()
    page.load()
    assert page.theme.currentData() == "system"
