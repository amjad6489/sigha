"""نوافذ الاختيار البصري: صفحات PDF (وملفات أوفيس) ولقطات الفيديو."""
from __future__ import annotations

import shutil
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QLabel, QListView, QListWidget,
                               QListWidgetItem, QPushButton, QSlider, QVBoxLayout, QWidget)

from . import converters as cv

INK, MUTED = "#0F172A", "#64748B"

CSS = f"""
QDialog {{ background: #F8FAFC; }}
QLabel {{ color: {INK}; }}
QLabel#h {{ color: {INK}; font-size: 17px; font-weight: 700; }}
QLabel#sub {{ color: {MUTED}; font-size: 12px; }}
QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ background: white; border: 2px solid #E2E8F0; border-radius: 12px; padding: 6px;
    color: {MUTED}; margin: 4px; }}
QListWidget::item:hover {{ border-color: #A5B4FC; }}
QListWidget::item:selected {{ background: #EEF2FF; border: 3px solid #6366F1; color: #3730A3; }}
QPushButton {{ border: none; border-radius: 9px; padding: 8px 16px; font-size: 13px; }}
QPushButton#primary {{ background: #6366F1; color: white; font-weight: 700; }}
QPushButton#primary:hover {{ background: #4F46E5; }}
QPushButton#primary:disabled {{ background: #C7D2FE; }}
QPushButton#plain {{ background: #E2E8F0; color: {INK}; }}
QPushButton#plain:hover {{ background: #CBD5E1; }}
QSlider::groove:horizontal {{ height: 6px; background: #E2E8F0; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: #6366F1; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: white; border: 3px solid #6366F1; width: 14px; height: 14px;
    margin: -7px 0; border-radius: 10px; }}
QLabel#preview {{ background: #0F172A; border-radius: 12px; }}
"""


def tstr(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def _grid() -> QListWidget:
    g = QListWidget()
    g.setViewMode(QListView.IconMode)
    g.setSelectionMode(QAbstractItemView.MultiSelection)
    g.setMovement(QListView.Static)
    g.setResizeMode(QListView.Adjust)
    g.setUniformItemSizes(True)
    g.setWordWrap(True)
    g.setLayoutDirection(Qt.RightToLeft)
    return g


def _placeholder(w, h) -> QIcon:
    pm = QPixmap(w, h)
    pm.fill(QColor("#F1F5F9"))
    return QIcon(pm)


class Base(QDialog):
    def __init__(self, title, hint):
        super().__init__(None)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setStyleSheet(CSS)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(20, 16, 20, 16)
        self.lay.addWidget(QLabel(title, objectName="h"))
        self.lay.addWidget(QLabel(hint, objectName="sub"))
        self.answer = None

    def footer(self, extra_buttons=()):
        row = QHBoxLayout()
        for b in extra_buttons:
            row.addWidget(b)
        row.addStretch(1)
        self.count = QLabel("", objectName="sub")
        row.addWidget(self.count)
        self.ok = QPushButton("", objectName="primary", cursor=Qt.PointingHandCursor)
        self.ok.clicked.connect(self.finish)
        row.addWidget(self.ok)
        c = QPushButton("إلغاء", objectName="plain", cursor=Qt.PointingHandCursor)
        c.clicked.connect(self.reject)
        row.addWidget(c)
        self.lay.addLayout(row)


# ------------------------------------------------------------------ الصفحات
class PagePicker(Base):
    TW = 150  # عرض المصغّر

    def __init__(self, pdf: Path, title: str, verb: str, unit="صفحة"):
        super().__init__(title, f"اضغط على كل {unit} تريدها لتحديدها، واضغط مرة أخرى لإلغاء تحديدها. "
                                f"اضغط مرتين لعرضها بحجم أكبر.")
        import pymupdf
        self.doc = pymupdf.open(pdf)
        self.verb, self.unit = verb, unit
        self.grid = _grid()
        p0 = self.doc[0].rect
        self.th = int(self.TW * p0.height / max(p0.width, 1))
        self.th = max(80, min(self.th, 260))
        self.grid.setIconSize(QSize(self.TW, self.th))
        self.grid.setGridSize(QSize(self.TW + 34, self.th + 50))
        ph = _placeholder(self.TW, self.th)
        for i in range(self.doc.page_count):
            it = QListWidgetItem(ph, str(i + 1))
            it.setTextAlignment(Qt.AlignHCenter)
            self.grid.addItem(it)
        self.grid.itemSelectionChanged.connect(self.changed)
        self.grid.itemDoubleClicked.connect(self.big)
        self.lay.addWidget(self.grid, 1)
        allb = QPushButton("تحديد الكل", objectName="plain", cursor=Qt.PointingHandCursor)
        allb.clicked.connect(self.grid.selectAll)
        nob = QPushButton("إلغاء التحديد", objectName="plain", cursor=Qt.PointingHandCursor)
        nob.clicked.connect(self.grid.clearSelection)
        self.footer([allb, nob])
        self.changed()
        self.resize(860, 640)
        self.next_i = 0
        self.timer = QTimer(self, interval=0)
        self.timer.timeout.connect(self.render_some)
        self.timer.start()

    def render(self, i, width) -> QPixmap:
        import pymupdf
        pg = self.doc[i]
        z = width / pg.rect.width
        pix = pg.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
        return QPixmap.fromImage(img)

    def render_some(self):
        dpr = self.devicePixelRatioF()
        for _ in range(3):
            if self.next_i >= self.doc.page_count:
                self.timer.stop()
                return
            pm = self.render(self.next_i, self.TW * dpr)
            pm.setDevicePixelRatio(dpr)
            self.grid.item(self.next_i).setIcon(QIcon(pm))
            self.next_i += 1

    def big(self, item):
        i = self.grid.row(item)
        d = QDialog(self)
        d.setWindowTitle(f"{self.unit} {i + 1}")
        v = QVBoxLayout(d)
        lab = QLabel()
        dpr = self.devicePixelRatioF()
        pm = self.render(i, 720 * dpr)
        pm.setDevicePixelRatio(dpr)
        lab.setPixmap(pm)
        v.addWidget(lab)
        d.exec()

    def changed(self):
        n = len(self.grid.selectedItems())
        self.count.setText(f"المحدد: {n} من {self.doc.page_count}")
        self.ok.setText(f"{self.verb} ({n})" if n else self.verb)
        self.ok.setEnabled(n > 0)

    def finish(self):
        rows = sorted(self.grid.row(i) for i in self.grid.selectedItems())
        if rows:
            self.answer = ",".join(str(r + 1) for r in rows)
            self.accept()


# ------------------------------------------------------------------ لقطات الفيديو
class _Sig(QObject):
    thumb = Signal(int, str)
    preview = Signal(float, str)


class FramePicker(Base):
    N = 24
    TW = 200

    def __init__(self, video: Path, title: str, mode: str = "frames", hint: str | None = None):
        self.mode = mode
        hint = hint or ("حرّك الشريط لمشاهدة أي لحظة في الفيديو، واضغط «أضف هذه اللقطة». أو اختر من اللقطات تحت مباشرة."
                if mode == "frames" else
                "حرّك الشريط إلى أول الجزء واضغط «البداية من هنا»، ثم إلى آخره واضغط «النهاية هنا».")
        super().__init__(title, hint)
        self.video = video
        self.dur = max(cv.media_duration(video), 0.1)
        self.tmp = Path(tempfile.mkdtemp(prefix="sigha_frames_"))
        self.sig = _Sig()
        self.sig.thumb.connect(self.on_thumb)
        self.sig.preview.connect(self.on_preview)
        self.closed = False

        top = QHBoxLayout()
        self.prev = self.make_preview()
        self.prev.setFixedSize(560, 315)
        self.prev.setAlignment(Qt.AlignCenter)
        top.addWidget(self.prev, 0, Qt.AlignTop)
        side = QVBoxLayout()
        self.tlabel = QLabel("0:00", objectName="h")
        side.addWidget(self.tlabel)
        side.addWidget(QLabel(f"مدة الفيديو {tstr(self.dur)}", objectName="sub"))
        side.addSpacing(10)
        if mode == "frames":
            add = QPushButton("أضف هذه اللقطة", objectName="primary", cursor=Qt.PointingHandCursor)
            add.clicked.connect(self.add_current)
            side.addWidget(add)
        else:
            self.start_t, self.end_t = 0.0, self.dur
            self.range_lbl = QLabel("", objectName="sub")
            self.range_lbl.setStyleSheet("font-size:14px;")
            bs = QPushButton("البداية من هنا", objectName="primary", cursor=Qt.PointingHandCursor)
            bs.clicked.connect(lambda: self.set_edge("start"))
            be = QPushButton("النهاية هنا", objectName="primary", cursor=Qt.PointingHandCursor)
            be.clicked.connect(lambda: self.set_edge("end"))
            side.addWidget(bs)
            side.addWidget(be)
            side.addSpacing(6)
            side.addWidget(self.range_lbl)
        stepr = QHBoxLayout()
        for txt, d in (("ثانية للخلف", -1.0), ("ثانية للأمام", 1.0)):
            b = QPushButton(txt, objectName="plain", cursor=Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, d=d: self.slider.setValue(
                max(0, min(self.slider.maximum(), self.slider.value() + int(d * 10)))))
            stepr.addWidget(b)
        side.addLayout(stepr)
        side.addStretch(1)
        top.addLayout(side, 1)
        self.side = side
        self.lay.addLayout(top)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setLayoutDirection(Qt.LeftToRight)  # الزمن يمشي من اليسار لليمين مثل مشغلات الفيديو
        self.slider.setRange(0, int(self.dur * 10))
        self.slider.valueChanged.connect(self.moved)
        self.lay.addWidget(self.slider)

        self.grid = _grid()
        if mode != "frames":
            self.grid.hide()
        th = int(self.TW * 9 / 16)
        self.grid.setIconSize(QSize(self.TW, th))
        self.grid.setGridSize(QSize(self.TW + 26, th + 44))
        ph = _placeholder(self.TW, th)
        for i in range(self.N):
            t = self.dur * (i + 0.5) / self.N
            it = QListWidgetItem(ph, tstr(t))
            it.setData(Qt.UserRole, t)
            it.setTextAlignment(Qt.AlignHCenter)
            self.grid.addItem(it)
        self.grid.itemSelectionChanged.connect(self.changed)
        self.grid.itemClicked.connect(lambda it: self.slider.setValue(int(it.data(Qt.UserRole) * 10)))
        self.lay.addWidget(self.grid, 1)
        self.footer()
        self.changed()
        self.resize(980, 760 if mode == "frames" else 560)

        self.want = 0.0
        self.event = threading.Event()
        if mode == "frames":
            threading.Thread(target=self.thumbs_worker, daemon=True).start()
        threading.Thread(target=self.preview_worker, daemon=True).start()
        self.debounce = QTimer(self, singleShot=True, interval=120)
        self.debounce.timeout.connect(self.request_preview)
        self.request_preview()

    def make_preview(self):
        return QLabel(objectName="preview")

    # الخيوط الخلفية
    def thumbs_worker(self):
        for i in range(self.N):
            if self.closed:
                return
            t = self.dur * (i + 0.5) / self.N
            p = cv.video_thumb(self.video, t, self.tmp / f"g{i}.jpg", width=self.TW * 2)
            self.sig.thumb.emit(i, str(p))

    def preview_worker(self):
        k = 0
        while not self.closed:
            self.event.wait()
            self.event.clear()
            if self.closed:
                return
            t = self.want
            k += 1
            p = cv.video_thumb(self.video, t, self.tmp / f"p{k % 3}.jpg", width=1120)
            self.sig.preview.emit(t, str(p))

    def on_thumb(self, i, path):
        if Path(path).exists() and i < self.grid.count():
            self.grid.item(i).setIcon(QIcon(QPixmap(path)))

    def on_preview(self, t, path):
        pm = QPixmap(path)
        if not pm.isNull():
            self.prev.setPixmap(pm.scaled(self.prev.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def moved(self, v):
        self.tlabel.setText(tstr(v / 10))
        self.debounce.start()

    def request_preview(self):
        self.want = self.slider.value() / 10
        self.event.set()

    def add_current(self):
        t = self.slider.value() / 10
        for i in range(self.grid.count()):
            if abs(self.grid.item(i).data(Qt.UserRole) - t) < 0.05:
                self.grid.item(i).setSelected(True)
                self.grid.scrollToItem(self.grid.item(i))
                return
        pm = self.prev.pixmap()
        icon = QIcon(pm.scaled(self.TW, int(self.TW * 9 / 16), Qt.KeepAspectRatio, Qt.SmoothTransformation)) \
            if pm and not pm.isNull() else _placeholder(self.TW, 112)
        it = QListWidgetItem(icon, "★ " + tstr(t))
        it.setData(Qt.UserRole, t)
        it.setTextAlignment(Qt.AlignHCenter)
        self.grid.insertItem(0, it)
        it.setSelected(True)
        self.grid.doItemsLayout()
        self.grid.scrollToItem(it)

    def set_edge(self, which):
        t = self.slider.value() / 10
        if which == "start":
            self.start_t = t
            if self.end_t <= t:
                self.end_t = self.dur
        else:
            self.end_t = t
            if self.start_t >= t:
                self.start_t = 0.0
        self.changed()

    def changed(self):
        if self.mode != "frames":
            d = getattr(self, "end_t", self.dur) - getattr(self, "start_t", 0.0)
            if hasattr(self, "range_lbl"):
                self.range_lbl.setText(f"من {tstr(self.start_t)}  إلى {tstr(self.end_t)}")
            self.count.setText(f"المدة: {tstr(d)}")
            self.ok.setText("تنفيذ")
            self.ok.setEnabled(d > 0.2)
            return
        n = len(self.grid.selectedItems())
        self.count.setText(f"المحدد: {n}")
        self.ok.setText(f"حفظ اللقطات ({n})" if n else "حفظ اللقطات")
        self.ok.setEnabled(n > 0)

    def finish(self):
        if self.mode != "frames":
            self.answer = f"{self.start_t:.2f}-{self.end_t:.2f}"
            self.accept()
            return
        ts = sorted(it.data(Qt.UserRole) for it in self.grid.selectedItems())
        if ts:
            self.answer = ",".join(f"{t:.2f}" for t in ts)
            self.accept()

    def done(self, r):
        self.closed = True
        self.event.set()
        super().done(r)
        QTimer.singleShot(2000, lambda: shutil.rmtree(self.tmp, ignore_errors=True))


# ------------------------------------------------------------------ الصور داخل الملف
class ImagePicker(Base):
    TW = 170

    def __init__(self, images: list[Path], title: str):
        super().__init__(title, "اضغط على الصور التي تريدها لتحديدها، ثم اضغط «حفظ».")
        self.images = images
        self.grid = _grid()
        self.grid.setIconSize(QSize(self.TW, self.TW))
        self.grid.setGridSize(QSize(self.TW + 30, self.TW + 44))
        for p in images:
            pm = QPixmap(str(p))
            icon = QIcon(pm.scaled(self.TW * 2, self.TW * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)) \
                if not pm.isNull() else _placeholder(self.TW, self.TW)
            it = QListWidgetItem(icon, f"{pm.width()}×{pm.height()}" if not pm.isNull() else p.suffix)
            it.setTextAlignment(Qt.AlignHCenter)
            self.grid.addItem(it)
        self.grid.itemSelectionChanged.connect(self.changed)
        self.lay.addWidget(self.grid, 1)
        allb = QPushButton("تحديد الكل", objectName="plain", cursor=Qt.PointingHandCursor)
        allb.clicked.connect(self.grid.selectAll)
        nob = QPushButton("إلغاء التحديد", objectName="plain", cursor=Qt.PointingHandCursor)
        nob.clicked.connect(self.grid.clearSelection)
        self.footer([allb, nob])
        self.changed()
        self.resize(860, 620)

    def changed(self):
        n = len(self.grid.selectedItems())
        self.count.setText(f"المحدد: {n} من {len(self.images)}")
        self.ok.setText(f"حفظ ({n})" if n else "حفظ")
        self.ok.setEnabled(n > 0)

    def finish(self):
        rows = sorted(self.grid.row(i) for i in self.grid.selectedItems())
        if rows:
            self.answer = "|".join(str(self.images[r]) for r in rows)
            self.accept()


# ------------------------------------------------------------------ تعديل الصورة
class _Canvas(QWidget):
    """يعرض الصورة مصغّرة ويستقبل الرسم: سحب مستطيل للتغبيش، أو ضغطة لوضع نص أو ملصق."""

    def __init__(self, editor):
        super().__init__()
        self.ed = editor
        self.setMinimumSize(640, 440)
        self.setCursor(Qt.CrossCursor)
        self.drag = None   # (نقطة البداية, النقطة الحالية) بإحداثيات الشاشة
        self.setLayoutDirection(Qt.LeftToRight)

    def geo(self):
        """مستطيل الصورة داخل المساحة، ومعامل التحويل من الشاشة للصورة الأصلية."""
        from PySide6.QtCore import QRectF
        W, H = self.ed.full_w, self.ed.full_h
        k = min(self.width() / W, self.height() / H)
        w, h = W * k, H * k
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), k

    def to_img(self, pt):
        r, k = self.geo()
        return (pt.x() - r.x()) / k, (pt.y() - r.y()) / k

    def paintEvent(self, e):
        from PySide6.QtCore import QRectF
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#E2E8F0"))
        r, _ = self.geo()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(r, self.ed.preview)
        if self.drag:
            a, b = self.drag
            p.setPen(QColor("#6366F1"))
            p.setBrush(QColor(99, 102, 241, 60))
            p.drawRect(QRectF(a, b).normalized())
        p.end()

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        if self.ed.mode == "blur":
            self.drag = (e.position(), e.position())
        else:
            self.ed.place(*self.to_img(e.position()))

    def mouseMoveEvent(self, e):
        if self.drag:
            self.drag = (self.drag[0], e.position())
            self.update()

    def mouseReleaseEvent(self, e):
        if not self.drag:
            return
        a, b = self.drag
        self.drag = None
        x1, y1 = self.to_img(a)
        x2, y2 = self.to_img(b)
        x, y = max(0, min(x1, x2)), max(0, min(y1, y2))
        w = min(self.ed.full_w, max(x1, x2)) - x
        h = min(self.ed.full_h, max(y1, y2)) - y
        if w > 4 and h > 4:
            self.ed.add({"t": "blur", "r": [round(x), round(y), round(w), round(h)]})
        self.update()


class ImageEditor(Base):
    """تغبيش أجزاء من الصورة، والكتابة عليها، ووضع ملصقات."""
    PREVIEW_MAX = 1600

    def __init__(self, image: Path, title: str):
        super().__init__(title, "اختر الأداة من الأعلى: «تغبيش» ثم اسحب مستطيلًا على الجزء المراد إخفاؤه، "
                                "أو «كتابة» أو «ملصق» ثم اضغط على المكان المناسب في الصورة.")
        from . import edit
        from PySide6.QtWidgets import QButtonGroup, QGridLayout, QToolButton
        self.edit = edit
        full = edit.pil_to_qimage(cv._open_image(image))
        self.full_w, self.full_h = full.width(), full.height()
        k = min(1.0, self.PREVIEW_MAX / max(self.full_w, self.full_h))
        self.k = k
        self.base = full.scaled(int(self.full_w * k), int(self.full_h * k), Qt.KeepAspectRatio,
                                Qt.SmoothTransformation) if k < 1 else full
        self.preview = self.base
        self.ops: list[dict] = []
        self.mode = "blur"
        self.color = "#FFFFFF"
        self.emoji = edit.STICKERS[0]

        bar = QHBoxLayout()
        self.tools = QButtonGroup(self)
        for key, txt in (("blur", "🔳 تغبيش"), ("text", "✍️ كتابة"), ("sticker", "😀 ملصق")):
            b = QPushButton(txt, objectName="plain", cursor=Qt.PointingHandCursor, checkable=True)
            b.setStyleSheet("QPushButton:checked { background: #6366F1; color: white; font-weight: 700; }")
            b.clicked.connect(lambda _=False, k=key: self.set_mode(k))
            self.tools.addButton(b)
            bar.addWidget(b)
            if key == "blur":
                b.setChecked(True)
        bar.addSpacing(14)
        bar.addWidget(QLabel("الحجم", objectName="sub"))
        self.size = QSlider(Qt.Horizontal)
        self.size.setRange(2, 30)
        self.size.setValue(8)
        self.size.setFixedWidth(130)
        bar.addWidget(self.size)
        bar.addStretch(1)
        undo = QPushButton("↩︎ تراجع", objectName="plain", cursor=Qt.PointingHandCursor)
        undo.clicked.connect(self.undo)
        bar.addWidget(undo)
        self.lay.addLayout(bar)

        # ألوان الكتابة
        self.colors_row = QWidget()
        cr = QHBoxLayout(self.colors_row)
        cr.setContentsMargins(0, 0, 0, 0)
        from PySide6.QtWidgets import QFontComboBox
        from PySide6.QtGui import QFont, QFontDatabase
        cr.addWidget(QLabel("الخط:", objectName="sub"))
        self.font_box = QFontComboBox()
        self.font_box.setWritingSystem(QFontDatabase.Arabic)
        self.font_box.setCurrentFont(QFont(edit.default_font_family()))
        self.font_box.setFixedWidth(210)
        cr.addWidget(self.font_box)
        cr.addSpacing(10)
        cr.addWidget(QLabel("اللون:", objectName="sub"))
        for c in edit.COLORS:
            b = QToolButton(cursor=Qt.PointingHandCursor)
            b.setFixedSize(26, 26)
            b.setStyleSheet(f"QToolButton {{ background: {c}; border: 2px solid #CBD5E1; border-radius: 13px; }}")
            b.clicked.connect(lambda _=False, c=c: self.set_color(c))
            cr.addWidget(b)
        cr.addStretch(1)
        self.lay.addWidget(self.colors_row)

        # الملصقات
        self.stick_box = QWidget()
        g = QGridLayout(self.stick_box)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(2)
        self.stick_btns = []
        for i, em in enumerate(edit.STICKERS):
            b = QToolButton(text=em, checkable=True, cursor=Qt.PointingHandCursor)
            b.setFont(edit._emoji_font(20))
            b.setFixedSize(38, 34)
            b.setStyleSheet("QToolButton { background: white; border: 1px solid #E2E8F0; border-radius: 8px; }"
                            "QToolButton:checked { background: #EEF2FF; border: 2px solid #6366F1; }")
            b.clicked.connect(lambda _=False, em=em: self.set_emoji(em))
            g.addWidget(b, i // 20, i % 20)
            self.stick_btns.append(b)
        self.stick_btns[0].setChecked(True)
        self.lay.addWidget(self.stick_box)

        self.canvas = _Canvas(self)
        self.lay.addWidget(self.canvas, 1)
        self.footer()
        self.set_mode("blur")
        self.resize(940, 760)

    def set_mode(self, m):
        self.mode = m
        self.colors_row.setVisible(m == "text")
        self.stick_box.setVisible(m == "sticker")
        self.canvas.setCursor(Qt.CrossCursor if m == "blur" else Qt.PointingHandCursor)
        self.changed()

    def set_color(self, c):
        self.color = c

    def set_emoji(self, em):
        self.emoji = em
        for b in self.stick_btns:
            b.setChecked(b.text() == em)

    def px(self):
        """حجم النص أو الملصق بالبكسل في الصورة الأصلية، نسبة من ضلعها الأقصر."""
        return min(self.full_w, self.full_h) * self.size.value() / 100

    def place(self, x, y):
        if not (0 <= x <= self.full_w and 0 <= y <= self.full_h):
            return
        if self.mode == "sticker":
            self.add({"t": "sticker", "x": round(x), "y": round(y), "s": round(self.px() * 1.6), "e": self.emoji})
            return
        from PySide6.QtWidgets import QInputDialog
        dlg = QInputDialog(self)
        dlg.setLayoutDirection(Qt.RightToLeft)
        dlg.setWindowTitle("كتابة على الصورة")
        dlg.setLabelText("اكتب النص:")
        dlg.setOkButtonText("إضافة")
        dlg.setCancelButtonText("إلغاء")
        if dlg.exec() and dlg.textValue().strip():
            self.add({"t": "text", "x": round(x), "y": round(y), "s": round(self.px()), "c": self.color,
                      "f": self.font_box.currentFont().family(), "txt": dlg.textValue().strip()})

    def add(self, op):
        self.ops.append(op)
        self.refresh()

    def undo(self):
        if self.ops:
            self.ops.pop()
            self.refresh()

    def refresh(self):
        self.preview = self.edit.render_ops(self.base, self.ops, self.k)
        self.canvas.update()
        self.changed()

    def changed(self):
        n = len(self.ops)
        self.count.setText(f"عدد التعديلات: {n}")
        self.ok.setText("حفظ الصورة")
        self.ok.setEnabled(n > 0)

    def finish(self):
        if self.ops:
            import json
            self.answer = json.dumps(self.ops, ensure_ascii=False)
            self.accept()


# ------------------------------------------------------------------ تغبيش جزء من الفيديو
class _RectPreview(QLabel):
    """معاينة الفيديو مع رسم مستطيل التغبيش فوقها."""

    def __init__(self, owner):
        super().__init__(objectName="preview")
        self.owner = owner
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.CrossCursor)
        self.drag = None
        self.cur = None  # المستطيل الحالي كنسب (x, y, w, h)

    def img_rect(self):
        from PySide6.QtCore import QRectF
        pm = self.pixmap()
        if pm is None or pm.isNull():
            return QRectF(0, 0, self.width(), self.height())
        w, h = pm.width() / pm.devicePixelRatioF(), pm.height() / pm.devicePixelRatioF()
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def to_frac(self, pt):
        r = self.img_rect()
        return (min(1, max(0, (pt.x() - r.x()) / r.width())), min(1, max(0, (pt.y() - r.y()) / r.height())))

    def from_frac(self, fr):
        from PySide6.QtCore import QRectF
        r = self.img_rect()
        x, y, w, h = fr
        return QRectF(r.x() + x * r.width(), r.y() + y * r.height(), w * r.width(), h * r.height())

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.drag = (e.position(), e.position())

    def mouseMoveEvent(self, e):
        if self.drag:
            self.drag = (self.drag[0], e.position())
            self.update()

    def mouseReleaseEvent(self, e):
        if not self.drag:
            return
        (x1, y1), (x2, y2) = self.to_frac(self.drag[0]), self.to_frac(self.drag[1])
        self.drag = None
        x, y, w, h = min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)
        if w > 0.01 and h > 0.01:
            self.cur = (x, y, w, h)
        self.update()
        self.owner.changed()

    def paintEvent(self, e):
        super().paintEvent(e)
        from PySide6.QtCore import QRectF
        p = QPainter(self)
        t = self.owner.slider.value() / 10 if hasattr(self.owner, "slider") else 0
        for g in getattr(self.owner, "regions", []):
            on = g["s"] <= t <= g["e"]
            p.setPen(QColor("#F59E0B" if on else "#94A3B8"))
            p.setBrush(QColor(245, 158, 11, 70) if on else Qt.NoBrush)
            p.drawRect(self.from_frac(g["r"]))
        if self.drag:
            p.setPen(QColor("#A5B4FC"))
            p.setBrush(QColor(99, 102, 241, 60))
            p.drawRect(QRectF(self.drag[0], self.drag[1]).normalized())
        elif self.cur:
            p.setPen(QColor("#A5B4FC"))
            p.setBrush(QColor(99, 102, 241, 80))
            p.drawRect(self.from_frac(self.cur))
        p.end()


class VideoBlurPicker(FramePicker):
    def __init__(self, video: Path, title: str):
        self.regions: list[dict] = []
        super().__init__(video, title, mode="range",
                         hint="١) ارسم مستطيلًا على الجزء المراد إخفاؤه.  ٢) حدد وقت ظهوره بـ «البداية من هنا» "
                              "و«النهاية هنا» (كل الفيديو إن لم تحدد).  ٣) اضغط «أضف التغبيش». "
                              "يمكنك إضافة أكثر من جزء.")
        add = QPushButton("➕ أضف التغبيش", objectName="primary", cursor=Qt.PointingHandCursor)
        add.setStyleSheet("background:#F59E0B;")
        add.clicked.connect(self.add_region)
        self.regions_lbl = QLabel("", objectName="sub")
        self.regions_lbl.setWordWrap(True)
        clear = QPushButton("حذف آخر تغبيش", objectName="plain", cursor=Qt.PointingHandCursor)
        clear.clicked.connect(self.pop_region)
        at = self.side.count() - 1
        for w in (add, clear, self.regions_lbl):
            self.side.insertWidget(at, w)
            at += 1
        self.slider.valueChanged.connect(lambda _: self.prev.update())
        self.changed()

    def make_preview(self):
        return _RectPreview(self)

    def add_region(self):
        if not self.prev.cur:
            return
        self.regions.append({"r": [round(v, 4) for v in self.prev.cur], "s": round(self.start_t, 2),
                             "e": round(self.end_t, 2)})
        self.prev.cur = None
        self.start_t, self.end_t = 0.0, self.dur
        self.prev.update()
        self.changed()

    def pop_region(self):
        if self.regions:
            self.regions.pop()
            self.prev.update()
            self.changed()

    def changed(self):
        if not hasattr(self, "range_lbl") or not hasattr(self, "regions_lbl"):
            return super().changed()
        self.range_lbl.setText(f"وقت التغبيش: من {tstr(self.start_t)} إلى {tstr(self.end_t)}")
        self.regions_lbl.setText("\n".join(f"تغبيش {i + 1}: من {tstr(g['s'])} إلى {tstr(g['e'])}"
                                           for i, g in enumerate(self.regions)))
        n = len(self.regions) + (1 if self.prev.cur else 0)
        self.count.setText(f"أجزاء التغبيش: {n}")
        self.ok.setText("تنفيذ")
        self.ok.setEnabled(n > 0)

    def finish(self):
        if self.prev.cur:
            self.add_region()
        if self.regions:
            import json
            self.answer = json.dumps(self.regions)
            self.accept()
