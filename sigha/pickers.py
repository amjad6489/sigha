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

    def __init__(self, video: Path, title: str, mode: str = "frames"):
        self.mode = mode
        hint = ("حرّك الشريط لمشاهدة أي لحظة في الفيديو، واضغط «أضف هذه اللقطة». أو اختر من اللقطات تحت مباشرة."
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
        self.prev = QLabel(objectName="preview")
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
