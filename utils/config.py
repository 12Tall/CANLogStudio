"""User preferences stored with QSettings (registry on Windows, ini on Linux)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSettings

ORG = "CANLogStudio"
APP = "CANLogStudio"

DEFAULTS: dict[str, Any] = {
    "theme": "system",  # system / light / dark
    "language": "zh_CN",
    "output_format": "asc",
    "output_mode": "source",  # source / custom
    "output_dir": "",
    "conflict": "rename",  # rename / skip / overwrite
    "csv_bom": False,
    "recursive": True,
    "window_geometry": None,
    "last_input_dir": "",
}


class Config:
    def __init__(self, settings: QSettings | None = None) -> None:
        self.s = settings or QSettings(QSettings.IniFormat, QSettings.UserScope, ORG, APP)

    def get(self, key: str) -> Any:
        default = DEFAULTS.get(key)
        val = self.s.value(key, default)
        if isinstance(default, bool):
            if isinstance(val, str):
                return val.lower() in ("1", "true", "yes")
            return bool(val)
        return val

    def set(self, key: str, value: Any) -> None:
        self.s.setValue(key, value)

    def restore_defaults(self) -> None:
        geom = self.s.value("window_geometry")
        self.s.clear()
        if geom is not None:
            self.s.setValue("window_geometry", geom)
        self.s.sync()

    def file_path(self) -> str:
        return self.s.fileName()
