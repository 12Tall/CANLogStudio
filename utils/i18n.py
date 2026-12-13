"""Minimal translation hook.

UI strings are written in Simplified Chinese (the V1.0 UI language) and
wrapped in ``tr()``. A later release can add English/Japanese catalogs here
(source text -> translation) without touching the UI code.
"""

from __future__ import annotations

_CATALOGS: dict[str, dict[str, str]] = {
    "zh_CN": {},
    # "en_US": {"文件转换": "Convert", ...},
    # "ja_JP": {...},
}
_current = "zh_CN"
AVAILABLE_LANGUAGES = {"zh_CN": "简体中文"}


def set_language(code: str) -> None:
    global _current
    _current = code if code in _CATALOGS else "zh_CN"


def tr(text: str) -> str:
    return _CATALOGS.get(_current, {}).get(text, text)
