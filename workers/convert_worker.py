"""Background batch conversion: one QThread, files processed sequentially."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from core.converter import ConversionResult, ConvertOptions, convert_file
from utils.logger import LOG


class ConvertWorker(QObject):
    # row, fraction (-1 = unknown), messages read
    file_progress = Signal(int, float, int)
    file_started = Signal(int)
    file_finished = Signal(int, object)  # row, ConversionResult
    batch_finished = Signal(float, bool)  # elapsed seconds, cancelled

    def __init__(self, jobs: list[tuple[int, Path]], opts: ConvertOptions) -> None:
        super().__init__()
        self.jobs = jobs
        self.opts = opts
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    @Slot()
    def run(self) -> None:
        t0 = time.monotonic()
        for row, path in self.jobs:
            if self.cancel_event.is_set():
                break
            self.file_started.emit(row)
            last_emit = [0.0]

            def progress(frac, n, row=row):
                now = time.monotonic()
                if frac == 1.0 or now - last_emit[0] > 0.1:
                    last_emit[0] = now
                    self.file_progress.emit(row, -1.0 if frac is None else float(frac), int(n))

            try:
                res = convert_file(path, self.opts, progress=progress, cancel=self.cancel_event)
            except Exception as e:  # pragma: no cover - convert_file does not raise
                LOG.exception("unexpected failure")
                res = ConversionResult(input_path=path, error=str(e))
            for line in res.log_lines():
                LOG.info(line)
            self.file_finished.emit(row, res)
        self.batch_finished.emit(time.monotonic() - t0, self.cancel_event.is_set())
