"""Generate resources/app.png and resources/app.ico (run once; output is committed)."""

import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPainterPath, QPen

out = Path(__file__).resolve().parent.parent / "resources"
app = QGuiApplication(sys.argv[:1] + ["-platform", "offscreen"])


def draw(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(size * 0.04, size * 0.04, size * 0.92, size * 0.92)
    path = QPainterPath()
    path.addRoundedRect(r, size * 0.2, size * 0.2)
    p.fillPath(path, QColor(37, 110, 200))
    pen = QPen(QColor(255, 255, 255), max(1.0, size * 0.06))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    # stylised CAN differential signal
    y_hi, y_lo = size * 0.36, size * 0.56
    xs = [0.16, 0.3, 0.3, 0.46, 0.46, 0.58, 0.58, 0.84]
    ys = [y_hi, y_hi, y_lo, y_lo, y_hi, y_hi, y_lo, y_lo]
    sig = QPainterPath()
    sig.moveTo(size * xs[0], ys[0])
    for x, y in zip(xs[1:], ys[1:]):
        sig.lineTo(size * x, y)
    p.drawPath(sig)
    if size >= 32:
        f = QFont()
        f.setBold(True)
        f.setPixelSize(int(size * 0.2))
        p.setFont(f)
        p.drawText(QRectF(0, size * 0.62, size, size * 0.3), Qt.AlignCenter, "LOG")
    p.end()
    return img


draw(256).save(str(out / "app.png"))
draw(256).save(str(out / "app.ico"))
print("written", out / "app.png", out / "app.ico")
