"""يرسم أيقونة صِيغة: دائرة بتدرج، واسم «صيغة» بخط عربي أبيض في وسطها.
الاستخدام: make_icons.py <ملف الخط> [مجلد الإخراج] [حجم الخط النسبي] [إزاحة رأسية]"""
import sys
from pathlib import Path
from PySide6.QtCore import QRectF, Qt, QPointF
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QGuiApplication, QImage, QLinearGradient, QPainter,
                           QPainterPath, QRadialGradient)

app = QGuiApplication(["x", "-platform", "offscreen"])
font_file = sys.argv[1]
out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parent.parent / "assets"
scale = float(sys.argv[3]) if len(sys.argv) > 3 else 0.42
shift = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0
out.mkdir(parents=True, exist_ok=True)
fid = QFontDatabase.addApplicationFont(font_file)
family = QFontDatabase.applicationFontFamilies(fid)[0]
S = 1024  # الافتراضي: make_icons.py assets/fonts/ArefRuqaa-Bold.ttf assets 0.43 -0.03
img = QImage(S, S, QImage.Format_ARGB32)
img.fill(Qt.transparent)
p = QPainter(img)
p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
r = QRectF(40, 40, S - 80, S - 80)
g = QLinearGradient(r.topLeft(), r.bottomRight())
g.setColorAt(0, QColor("#0EA5E9"))
g.setColorAt(1, QColor("#6366F1"))
p.setPen(Qt.NoPen)
p.setBrush(g)
p.drawEllipse(r)
hl = QRadialGradient(QPointF(S * 0.38, S * 0.28), S * 0.55)
hl.setColorAt(0, QColor(255, 255, 255, 70))
hl.setColorAt(1, QColor(255, 255, 255, 0))
p.setBrush(hl)
p.drawEllipse(r)
f = QFont(family)
f.setPixelSize(int(S * scale))
path = QPainterPath()
path.addText(0, 0, f, "صيغة")
path.setFillRule(Qt.WindingFill)
b = path.boundingRect()
path.translate(S / 2 - b.center().x(), S / 2 - b.center().y() + S * shift)
p.setBrush(QColor(15, 23, 42, 60))
p.drawPath(path.translated(0, 10))
p.setBrush(QColor("white"))
p.drawPath(path)
p.end()
img.save(str(out / "icon.png"))
print(family, "->", out / "icon.png")
