"""CAN Log Studio entry point.

Without arguments the GUI starts. With ``--convert`` the same conversion core
runs headless; this is used for automated checks of the packaged binaries.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Make the bundled packages importable when started from another directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import APP_NAME, __version__  # noqa: E402


def build_cli() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="CANLogStudio", description=f"{APP_NAME} {__version__}")
    p.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    p.add_argument("--convert", nargs="+", metavar="PATH", help="convert files/directories without the GUI")
    p.add_argument("--to", choices=["asc", "blf", "csv", "txt"], default="asc", help="output format")
    p.add_argument("--out", metavar="DIR", help="output directory (default: next to each source file)")
    p.add_argument("--conflict", choices=["rename", "skip", "overwrite"], default="rename")
    p.add_argument("--csv-bom", action="store_true")
    p.add_argument("--ids", default="", help="ID filter, e.g. '123, 18FEF100x, 100-1FF'")
    p.add_argument("--frames", choices=["any", "std", "ext"], default="any")
    p.add_argument("--channels", default="", help="channel filter in file numbering, e.g. '1,2'")
    p.add_argument("--t-start", type=float, default=None, help="seconds from measurement start")
    p.add_argument("--t-end", type=float, default=None)
    p.add_argument("--no-error-frames", action="store_true")
    p.add_argument("--groups", default="", help="ASCII groups for --to txt, e.g. '1:0EA80000x:Rx'")
    p.add_argument("--pad", choices=["none", "00", "ff", "both"], default="none")
    p.add_argument("--raw", action="store_true", help="ASCII: raw binary output")
    p.add_argument("--timestamps", action="store_true", help="ASCII: annotate lines with time")
    return p


def run_cli(args: argparse.Namespace) -> int:
    from core.converter import STATUS_FAILED, AsciiOptions, ConvertOptions, collect_inputs, convert_file
    from core.message_filter import MessageFilter

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    groups = None
    if args.groups:
        from core.ascii_extract import parse_group_spec

        groups = parse_group_spec(args.groups)
    opts = ConvertOptions(
        output_format=args.to,
        output_dir=Path(args.out) if args.out else None,
        conflict=args.conflict,
        csv_bom=args.csv_bom,
        filter=MessageFilter.from_text(
            ids=args.ids,
            frame_type=args.frames,
            channels=args.channels,
            time_start=args.t_start,
            time_end=args.t_end,
            include_error_frames=not args.no_error_frames,
        ),
        ascii=AsciiOptions(groups=groups, pad_rule=args.pad, raw_binary=args.raw, timestamps=args.timestamps),
    )
    files = collect_inputs([Path(p) for p in args.convert])
    if not files:
        print("no input files", file=sys.stderr)
        return 2
    failed = 0
    for f in files:
        res = convert_file(f, opts)
        print("\n".join(res.log_lines()))
        print("-" * 60)
        failed += res.status == STATUS_FAILED
    return 1 if failed else 0


def run_gui() -> int:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QIcon
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow
    from ui.theme import RESOURCES, apply_theme
    from utils.config import APP, ORG, Config
    from utils.i18n import set_language
    from utils.logger import setup_logging

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setOrganizationName(ORG)
    app.setApplicationName(APP)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(__version__)
    icon = RESOURCES / "app.png"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    config = Config()
    set_language(config.get("language"))
    setup_logging(Path(config.file_path()).parent / "logs")
    apply_theme(app, config.get("theme"))
    win = MainWindow(config)
    win.show()
    if os.environ.get("CANLOGSTUDIO_SMOKE_TEST"):
        from PySide6.QtCore import QTimer

        QTimer.singleShot(1500, app.quit)
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    args = build_cli().parse_args(argv)
    if args.convert:
        return run_cli(args)
    return run_gui()


if __name__ == "__main__":
    sys.exit(main())
