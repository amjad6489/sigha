"""صيغة — أداة عائمة لتحويل الملفات. من تصميم أمجد الردادي."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QObject, QPoint, QPropertyAnimation, QRectF, QSettings, QSize, Qt,
                            QThread, QTimer, QUrl, Signal, Property)
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QFontDatabase, QGuiApplication, QIcon, QLinearGradient,
                           QPainter, QPainterPath, QPen, QPixmap)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QFrame, QGraphicsDropShadowEffect,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QPushButton, QScrollArea,
                               QSystemTrayIcon, QVBoxLayout, QWidget)

import tempfile
import threading
from datetime import date

from . import __version__, converters as cv, updater
from .config import APP_NAME, APP_NAME_EN, AUTHOR, HOME_URL

C1, C2 = QColor("#0EA5E9"), QColor("#6366F1")
INK, MUTED, CARD = "#0F172A", "#64748B", "#FFFFFF"
SERVER = "sigha-single-instance"


def res(name: str) -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    for p in (base / "assets" / name, Path(__file__).resolve().parent.parent / "assets" / name):
        if p.exists():
            return str(p)
    return ""


def close_safe(w):
    """يسكّر النافذة لو كانت للحين موجودة (النوافذ تنحذف تلقائيًا بعد ما تتسكّر)."""
    try:
        from shiboken6 import isValid
        if w is not None and isValid(w):
            w.close()
    except Exception:
        pass


def reveal(path: Path):
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


def human(n: int) -> str:
    for u in ("بايت", "ك.ب", "م.ب", "ج.ب"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "بايت" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} ت.ب"


def size_of(p: Path) -> int:
    if p.is_dir():
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
    return p.stat().st_size if p.exists() else 0


# ------------------------------------------------------------------ التشغيل بالخلفية
class Worker(QObject):
    progress = Signal(float, str)
    done = Signal(list)
    failed = Signal(str)

    def __init__(self, action, files, answer):
        super().__init__()
        self.action, self.files, self.answer = action, files, answer

    def run(self):
        try:
            outs = cv.run_action(self.action, self.files, lambda v, m: self.progress.emit(v, m), self.answer)
            self.done.emit(outs)
        except cv.Cancelled:
            self.failed.emit("__cancel__")
        except Exception as e:  # noqa
            self.failed.emit(str(e) or e.__class__.__name__)


class Bridge(QObject):
    """ينقل نتائج الخيوط الخلفية لواجهة البرنامج بأمان."""
    found = Signal(object)
    nothing = Signal(bool)
    progress = Signal(float, str)
    failed = Signal(str)
    ready = Signal(str)


# ------------------------------------------------------------------ الفقاعة العائمة
class Bubble(QWidget):
    SIZE, MARGIN = 74, 14

    def __init__(self, settings: QSettings):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.settings = settings
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
        self.setAcceptDrops(True)
        s = self.SIZE + self.MARGIN * 2
        self.setFixedSize(s, s)
        self.setToolTip(f"{APP_NAME} — اسحب ملفك إلى هنا\nمن تصميم {AUTHOR}")
        self._hover = 0.0
        self._drag_off = None
        self._moved = False
        self.busy = None  # (0..1, msg)
        self.logo = None
        self.anim = QPropertyAnimation(self, b"hover", self)
        self.anim.setDuration(160)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)
        self.panel = None
        self.toast = None
        self.thread = None
        pos = settings.value("pos")
        scr = QGuiApplication.primaryScreen().availableGeometry()
        if isinstance(pos, QPoint) and any(sc.availableGeometry().contains(pos + QPoint(40, 40))
                                           for sc in QGuiApplication.screens()):
            self.move(pos)
        else:
            self.move(scr.right() - s - 24, scr.top() + int(scr.height() * 0.35))

    # --- حركة التكبير عند السحب
    def get_hover(self):
        return self._hover

    def set_hover(self, v):
        self._hover = v
        self.update()

    hover = Property(float, get_hover, set_hover)

    def animate_hover(self, to):
        self.anim.stop()
        self.anim.setStartValue(self._hover)
        self.anim.setEndValue(to)
        self.anim.start()

    # --- الرسم
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        m, sz = self.MARGIN, self.SIZE
        grow = 8 * self._hover
        r = QRectF(m - grow / 2, m - grow / 2, sz + grow, sz + grow)
        # ظل ناعم دائري
        p.setPen(Qt.NoPen)
        for i in range(8, 0, -1):
            p.setBrush(QColor(15, 23, 42, int(4 + 2 * (8 - i))))
            p.drawEllipse(r.adjusted(-i + 2, -i + 5, i - 2, i + 3))
        if self.logo is None:
            self.logo = QPixmap(res("icon.png"))
        if not self.logo.isNull():
            # الأيقونة فيها هامش 40 من 1024 حول الدائرة
            k = r.width() / (1 - 80 / 1024)
            p.drawPixmap(QRectF(r.center().x() - k / 2, r.center().y() - k / 2, k, k), self.logo, QRectF(self.logo.rect()))
        else:
            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0, C1)
            g.setColorAt(1, C2)
            p.setBrush(g)
            p.drawEllipse(r)
        if self._hover > 0.6:
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 200), 2.5))
            p.drawEllipse(r.adjusted(2, 2, -2, -2))
        if self.busy is not None:
            v, _ = self.busy
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(15, 23, 42, 150))
            p.drawEllipse(r)
            cx, cy = r.center().x(), r.center().y()
            ring = QRectF(cx - 26, cy - 26, 52, 52)
            pen = QPen(QColor(255, 255, 255, 60), 5, Qt.SolidLine, Qt.RoundCap)
            p.setPen(pen)
            p.drawArc(ring, 0, 360 * 16)
            pen.setColor(QColor("white"))
            p.setPen(pen)
            p.drawArc(ring, 90 * 16, -int(360 * 16 * max(v, 0.02)))
            f = QFont(self.font())
            f.setPointSizeF(10)
            f.setBold(True)
            p.setFont(f)
            p.drawText(ring, Qt.AlignCenter, f"{int(v * 100)}%")

    # --- السحب والإفلات
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self.animate_hover(1.0)

    def dragLeaveEvent(self, e):
        self.animate_hover(0.0)

    def dropEvent(self, e):
        self.animate_hover(0.0)
        files = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            e.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.open_files(files))

    def enterEvent(self, e):
        if self.busy is None:
            self.animate_hover(0.45)

    def leaveEvent(self, e):
        self.animate_hover(0.0)

    # --- تحريك الفقاعة بالماوس
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag_off = e.globalPosition().toPoint() - self.pos()
            self._moved = False

    def mouseMoveEvent(self, e):
        if self._drag_off is not None and e.buttons() & Qt.LeftButton:
            np = e.globalPosition().toPoint() - self._drag_off
            if (np - self.pos()).manhattanLength() > 3:
                self._moved = True
            self.move(np)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            if self._moved:
                self.settings.setValue("pos", self.pos())
            elif self.busy is None:
                self.pick_files()
            else:
                self.show_progress()
        self._drag_off = None

    def contextMenuEvent(self, e):
        self.app_menu().exec(e.globalPos())

    def app_menu(self):
        m = QMenu(self)
        m.setLayoutDirection(Qt.RightToLeft)
        if self.busy is not None:
            m.addAction("إلغاء العملية الجارية", cv.CANCEL.set)
            m.addSeparator()
        m.addAction("اختيار ملفات…", self.pick_files)
        m.addSeparator()
        st = QAction("التشغيل مع بدء الجهاز", m, checkable=True)
        st.setChecked(autostart_enabled())
        st.toggled.connect(set_autostart)
        m.addAction(st)
        m.addAction("البحث عن تحديثات", lambda: self.check_updates(manual=True))
        m.addAction(f"عن {APP_NAME}", lambda: AboutDialog(self).exec())
        m.addSeparator()
        m.addAction("إغلاق", QApplication.quit)
        return m

    # --- الملفات
    def pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(None, "اختر الملفات")
        if paths:
            self.open_files([Path(p) for p in paths])

    def open_files(self, files: list[Path]):
        if self.busy is not None:
            self.show_toast("انتظر قليلًا، فهناك عملية قيد التنفيذ", None, error=True)
            return
        files = [f for f in files if f.exists()]
        if not files:
            return
        close_safe(self.panel)
        close_safe(self.toast)
        self.panel = ActionPanel(self, files)
        self.panel.chosen.connect(lambda a: self.start(a, files))
        self.panel.show_near(self)
        self.raise_()

    def start(self, action, files, answer=None):
        if action.pick and answer is None:
            self.pick(action, files)
            return
        if action.ask:
            dlg = QInputDialog(None)
            dlg.setWindowFlag(Qt.WindowStaysOnTopHint)
            dlg.setLayoutDirection(Qt.RightToLeft)
            dlg.setStyleSheet(PANEL_CSS)
            dlg.setWindowTitle(cv.label_for(action, files).rstrip("…"))
            dlg.setLabelText(cv.adapt(action.ask, files))
            if "كلمة المرور" in action.ask:
                dlg.setTextEchoMode(QLineEdit.Password)
            dlg.setOkButtonText("تنفيذ")
            dlg.setCancelButtonText("إلغاء")
            if not dlg.exec() or not dlg.textValue().strip():
                return
            answer = dlg.textValue()
        self.busy = (0.0, "")
        self.update()
        self.thread = QThread()
        self.worker = Worker(action, files, answer)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self.on_progress)
        self.worker.done.connect(self.on_done)
        self.worker.failed.connect(self.on_failed)
        self.worker.done.connect(self.thread.quit)
        self.worker.failed.connect(self.thread.quit)
        self.before = sum(size_of(f) for f in files)
        self.current = cv.label_for(action, files).rstrip("…")
        self.thread.start()

    def pick(self, action, files):
        from . import pickers
        f = files[0]
        title = cv.label_for(action, files).rstrip("…")
        if action.pick in ("frames", "range"):
            dlg = pickers.FramePicker(f, title, mode=action.pick)
            if dlg.exec() and dlg.answer:
                self.start(action, files, dlg.answer)
            return
        if action.pick == "edit":
            dlg = pickers.ImageEditor(f, title)
            if dlg.exec() and dlg.answer:
                self.start(action, files, dlg.answer)
            return
        if action.pick == "vblur":
            dlg = pickers.VideoBlurPicker(f, title)
            if dlg.exec() and dlg.answer:
                self.start(action, files, dlg.answer)
            return
        if action.pick == "images":
            self.prepare(lambda: cv.images_inside(f, Path(tempfile.mkdtemp(prefix="sigha_imgs_"))),
                         lambda imgs: self._open_images(imgs, action, files, title), "تجهيز الصور")
            return
        unit = "شريحة" if f.suffix.lower() in cv.SLIDES else "صفحة"
        verb = {"pdf_delete": "حذف المحدد"}.get(action.id, "حفظ المحدد")
        if "لقطات" in action.label:
            verb = "حفظ صور المحدد"

        def open_picker(pdf):
            dlg = pickers.PagePicker(Path(pdf), title, verb, unit)
            if dlg.exec() and dlg.answer:
                self.start(action, files, dlg.answer)

        if cv.kind_of(f) == "pdf":
            open_picker(f)
            return
        # ملف أوفيس: نحوله لـ PDF بالخلفية أول عشان نعرض صفحاته
        self.prepare(lambda: cv.cached_pdf(f), open_picker, "تجهيز المعاينة")

    def prepare(self, job, then, label):
        """يشغّل تجهيزًا بطيئًا بالخلفية (والحلقة تدور على الأيقونة) ثم يفتح نافذة الاختيار."""
        if not hasattr(self, "pbridge"):
            self.pbridge = Bridge()
            self.pbridge.failed.connect(self.on_failed)
            self.pbridge.found.connect(lambda r: (self._idle(), self._then(r)))
        self._then = then
        self.busy = (0.3, "")
        self.current = label
        self.update()

        def work():
            try:
                self.pbridge.found.emit(job())
            except Exception as e:
                self.pbridge.failed.emit(str(e))
        threading.Thread(target=work, daemon=True).start()

    def _open_images(self, imgs, action, files, title):
        from . import pickers
        if not imgs:
            self.show_toast("لا توجد صور داخل الملف", None)
            return
        dlg = pickers.ImagePicker(imgs, title)
        if dlg.exec() and dlg.answer:
            self.start(action, files, dlg.answer)

    def _idle(self):
        self.busy = None
        self.update()

    def on_progress(self, v, msg):
        self.busy = (v, msg)
        self.setToolTip(msg)
        self.update()

    def on_done(self, outs):
        self.busy = None
        self.setToolTip(f"{APP_NAME} — اسحب ملفك إلى هنا\nمن تصميم {AUTHOR}")
        self.update()
        outs = [Path(o) for o in outs if o]
        if not outs:
            return
        after = sum(size_of(o) for o in outs)
        title = "تم ✓" if len(outs) == 1 else f"تم ✓ — {len(outs)} ملفات"
        detail = outs[0].name
        if "مضغوط" in outs[0].name or "720p" in outs[0].name or "480p" in outs[0].name:
            if self.before and after < self.before:
                detail += f"\n{human(self.before)} ← {human(after)}  (توفير {100 - after * 100 // self.before}٪)"
        self.show_toast(title, outs[0], detail=detail)

    def on_failed(self, msg):
        self.busy = None
        self.update()
        if msg == "__cancel__":
            self.show_toast("أُلغيت العملية", None)
        else:
            self.show_toast("تعذّر التنفيذ", None, detail=msg[:300], error=True)

    def show_progress(self):
        close_safe(self.toast)
        self.toast = Toast(f"جارٍ التنفيذ: {getattr(self, 'current', '')}", "", None,
                           cancel=lambda: cv.CANCEL.set())
        self.toast.show_near(self)

    # --- التحديثات
    def check_updates(self, manual=False):
        if not hasattr(self, "bridge"):
            self.bridge = Bridge()
            self.bridge.found.connect(self.on_update)
            self.bridge.nothing.connect(lambda m: m and self.show_toast("عندك آخر إصدار ✓", None,
                                                                         detail=f"{APP_NAME} {__version__}"))
            self.bridge.progress.connect(self.on_progress)
            self.bridge.failed.connect(self.on_failed)
            self.bridge.ready.connect(self.on_update_ready)
        self.settings.setValue("update_check", date.today().isoformat())

        def work():
            try:
                info = updater.latest()
            except Exception:
                if manual:
                    self.bridge.failed.emit("تعذّر الاتصال، تأكد من الإنترنت ثم حاول مرة أخرى")
                return
            if info:
                self.bridge.found.emit(info)
            else:
                self.bridge.nothing.emit(manual)
        threading.Thread(target=work, daemon=True).start()

    def on_update(self, info):
        close_safe(self.toast)
        self.toast = UpdateCard(info, self.install_update)
        self.toast.show_near(self)

    def install_update(self, info):
        if not (updater.can_self_install() and info.get("setup_url")):
            QDesktopServices.openUrl(QUrl(updater.PAGE))
            return
        self.busy = (0.0, "")
        self.current = "تحميل التحديث"
        self.update()

        def work():
            try:
                setup = updater.download(info["setup_url"], lambda v, m: self.bridge.progress.emit(v, m))
                self.bridge.ready.emit(str(setup))
            except Exception as e:
                self.bridge.failed.emit(str(e))
        threading.Thread(target=work, daemon=True).start()

    def on_update_ready(self, setup):
        self.busy = (1.0, "")
        self.update()
        updater.run_installer(Path(setup))
        QTimer.singleShot(300, QApplication.quit)

    def show_toast(self, title, path, detail="", error=False):
        close_safe(self.toast)
        self.toast = Toast(title, detail, path, error)
        self.toast.show_near(self)


# ------------------------------------------------------------------ قائمة الخيارات
GROUP_ICON = {"تحويل الصيغة": "🔄", "تعديل": "✏️", "لقطات": "📸", "الجودة والحجم": "🗜️", "فصل ودمج": "✂️", "ضغط وفك": "📦"}
KIND_ICON = {"img": "🖼️", "pdf": "📄", "vid": "🎬", "aud": "🎵", "office": "📊", "zip": "📦", "other": "📁"}
KIND_COLOR = {"img": "#DCFCE7", "pdf": "#FEE2E2", "vid": "#E0E7FF", "aud": "#FEF3C7", "office": "#DBEAFE",
              "zip": "#F3E8FF", "other": "#E2E8F0"}

PANEL_CSS = f"""
QDialog {{ background: #F8FAFC; }}
QLabel {{ color: {INK}; }}
#card {{ background: {CARD}; border-radius: 18px; }}
QLabel#title {{ color: {INK}; font-size: 15px; font-weight: 700; }}
QLabel#sub {{ color: {MUTED}; font-size: 12px; }}
QLabel#group {{ color: {MUTED}; font-size: 11px; font-weight: 700; padding: 8px 4px 2px 4px; }}
QLabel#credit {{ color: #94A3B8; font-size: 11px; }}
QPushButton#act {{ text-align: right; padding: 9px 12px; border: none; border-radius: 10px;
    background: #F1F5F9; color: {INK}; font-size: 13px; }}
QPushButton#act:hover {{ background: #E0E7FF; color: #3730A3; }}
QPushButton#act:pressed {{ background: #C7D2FE; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QScrollBar:vertical {{ width: 6px; background: transparent; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #CBD5E1; border-radius: 3px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QPushButton#close {{ border: none; color: {MUTED}; font-size: 16px; background: transparent; }}
QPushButton#close:hover {{ color: {INK}; }}
QPushButton#primary {{ background: #6366F1; color: white; border: none; border-radius: 9px;
    padding: 7px 14px; font-weight: 700; }}
QPushButton#primary:hover {{ background: #4F46E5; }}
QLabel#chip {{ border-radius: 12px; font-size: 20px; }}
QPushButton#danger {{ background: #FEE2E2; color: #B91C1C; border: none; border-radius: 9px; padding: 7px 14px;
    font-weight: 700; }}
QPushButton#danger:hover {{ background: #FECACA; }}
QDialog {{ background: white; }}
QLineEdit {{ border: 1px solid #CBD5E1; border-radius: 9px; padding: 8px; font-size: 13px; }}
"""


POPUP = Qt.Tool if sys.platform == "darwin" else Qt.Popup  # الماك يخفي النوافذ المنبثقة لما يكون Finder نشط


class Card(QWidget):
    """نافذة عائمة بخلفية بطاقة بيضاء وظل."""

    def __init__(self, flags=Qt.Popup):
        super().__init__(None, flags | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setLayoutDirection(Qt.RightToLeft)
        self.setStyleSheet(PANEL_CSS)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        self.card = QFrame(objectName="card")
        sh = QGraphicsDropShadowEffect(blurRadius=28, xOffset=0, yOffset=6, color=QColor(15, 23, 42, 70))
        self.card.setGraphicsEffect(sh)
        outer.addWidget(self.card)
        self.body = QVBoxLayout(self.card)
        self.body.setContentsMargins(14, 12, 14, 12)
        self.body.setSpacing(4)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(e)

    def show_near(self, bubble: QWidget):
        self.adjustSize()
        scr = (bubble.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        b = bubble.geometry()
        x = b.left() - self.width() + 10 if b.center().x() > scr.center().x() else b.right() - 10
        y = min(max(b.top() - 20, scr.top()), scr.bottom() - self.height())
        self.move(max(scr.left(), min(x, scr.right() - self.width())), y)
        self.show()
        self.activateWindow()


class ActionPanel(Card):
    chosen = Signal(object)

    def __init__(self, bubble, files: list[Path]):
        super().__init__(POPUP)
        kinds = {cv.kind_of(f) for f in files}
        k1 = kinds.pop() if len(kinds) == 1 else "other"
        kind = cv.KIND_NAMES[k1] if not kinds else "ملفات مختلفة"
        head = QHBoxLayout()
        head.setSpacing(10)
        chip = QLabel(KIND_ICON.get(k1, "📁"), objectName="chip")
        chip.setAlignment(Qt.AlignCenter)
        chip.setFixedSize(42, 42)
        chip.setStyleSheet(f"background:{KIND_COLOR.get(k1, '#E2E8F0')};")
        head.addWidget(chip)
        col = QVBoxLayout()
        col.setSpacing(0)
        t = QLabel(objectName="title")
        name = files[0].name if len(files) == 1 else f"{len(files)} ملفات"
        t.setText(t.fontMetrics().elidedText(name, Qt.ElideMiddle, 200))
        col.addWidget(t)
        col.addWidget(QLabel(f"{kind} · {human(sum(size_of(f) for f in files))}", objectName="sub"))
        head.addLayout(col, 1)
        x = QPushButton("✕", objectName="close", cursor=Qt.PointingHandCursor)
        x.clicked.connect(self.close)
        head.addWidget(x, 0, Qt.AlignTop)
        self.body.addLayout(head)
        self.body.addSpacing(4)

        acts = cv.actions_for(files)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        if not acts:
            lay.addWidget(QLabel("لا تتوفر عمليات لهذا النوع من الملفات", objectName="sub"))
        for g in cv.GROUP_ORDER:
            ga = [a for a in acts if a.group == g]
            if not ga:
                continue
            lay.addWidget(QLabel(f"{GROUP_ICON.get(g, '')}  {g}", objectName="group"))
            for a in ga:
                b = QPushButton(cv.label_for(a, files), objectName="act", cursor=Qt.PointingHandCursor)
                b.clicked.connect(lambda _=False, a=a: (self.close(), self.chosen.emit(a)))
                lay.addWidget(b)
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sc.setWidget(inner)
        inner.adjustSize()
        sc.setFixedHeight(min(inner.sizeHint().height() + 4, 540))
        sc.setFixedWidth(300)
        self.body.addWidget(sc)
        self.body.addSpacing(6)
        self.body.addWidget(QLabel(f"{APP_NAME} · من تصميم {AUTHOR}", objectName="credit"), 0, Qt.AlignCenter)


class Toast(Card):
    def __init__(self, title, detail, path: Path | None, error=False, cancel=None):
        super().__init__(Qt.Tool)
        t = QLabel(title, objectName="title")
        if error:
            t.setStyleSheet("color:#DC2626;")
        self.body.addWidget(t)
        if detail:
            d = QLabel(detail, objectName="sub")
            d.setWordWrap(True)
            d.setMaximumWidth(280)
            self.body.addWidget(d)
        row = QHBoxLayout()
        if path:
            b = QPushButton("فتح المجلد", objectName="primary", cursor=Qt.PointingHandCursor)
            b.clicked.connect(lambda: (reveal(path), self.close()))
            row.addWidget(b)
            o = QPushButton("فتح الملف", objectName="act", cursor=Qt.PointingHandCursor)
            o.clicked.connect(lambda: (QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))), self.close()))
            row.addWidget(o)
        if cancel:
            k = QPushButton("إلغاء العملية", objectName="danger", cursor=Qt.PointingHandCursor)
            k.clicked.connect(lambda: (cancel(), self.close()))
            row.addWidget(k)
        c = QPushButton("إغلاق", objectName="act", cursor=Qt.PointingHandCursor)
        c.clicked.connect(self.close)
        row.addWidget(c)
        self.body.addSpacing(6)
        self.body.addLayout(row)
        QTimer.singleShot(12000 if error else 9000, self.close)


class UpdateCard(Card):
    def __init__(self, info, on_install):
        super().__init__(Qt.Tool)
        self.card.setMinimumWidth(290)
        t = QLabel(f"تحديث جديد: {APP_NAME} {info['version']}", objectName="title")
        self.body.addWidget(t)
        self.body.addWidget(QLabel(f"النسخة الحالية {__version__}", objectName="sub"))
        if info.get("notes"):
            self.body.addSpacing(4)
            n = QLabel("الجديد:\n" + info["notes"])
            n.setWordWrap(True)
            n.setMaximumWidth(300)
            n.setStyleSheet(f"color:{INK}; font-size:12px;")
            self.body.addWidget(n)
        row = QHBoxLayout()
        go = QPushButton("حدّث الآن" if updater.can_self_install() else "صفحة التحميل", objectName="primary",
                         cursor=Qt.PointingHandCursor)
        go.clicked.connect(lambda: (self.close(), on_install(info)))
        row.addWidget(go)
        later = QPushButton("لاحقًا", objectName="act", cursor=Qt.PointingHandCursor)
        later.clicked.connect(self.close)
        row.addWidget(later)
        self.body.addSpacing(8)
        self.body.addLayout(row)


# ------------------------------------------------------------------ نوافذ
class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(None)
        self.setWindowTitle(f"عن {APP_NAME}")
        self.setLayoutDirection(Qt.RightToLeft)
        self.setStyleSheet(PANEL_CSS)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 20)
        ic = QLabel()
        ic.setPixmap(app_icon().pixmap(72, 72))
        lay.addWidget(ic, 0, Qt.AlignCenter)
        t = QLabel(f"{APP_NAME}  ·  {APP_NAME_EN}", objectName="title")
        t.setStyleSheet("font-size:20px;")
        lay.addWidget(t, 0, Qt.AlignCenter)
        lay.addWidget(QLabel(f"الإصدار {__version__}", objectName="sub"), 0, Qt.AlignCenter)
        lay.addSpacing(8)
        msg = QLabel("اسحب أي ملف إلى الأيقونة العائمة، ثم اختر ما تريد:\nتحويل الصيغ، والتقاط اللقطات، والضغط، وفصل الصفحات ودمجها.")
        msg.setAlignment(Qt.AlignCenter)
        lay.addWidget(msg)
        lay.addSpacing(10)
        cr = QLabel(f"من تصميم <b>{AUTHOR}</b>")
        cr.setStyleSheet("font-size:15px;")
        lay.addWidget(cr, 0, Qt.AlignCenter)
        link = QLabel(f'<a href="{HOME_URL}">{HOME_URL.replace("https://", "")}</a>', objectName="sub")
        link.setOpenExternalLinks(True)
        lay.addWidget(link, 0, Qt.AlignCenter)
        ok = QPushButton("حسنًا", objectName="primary")
        ok.clicked.connect(self.accept)
        lay.addSpacing(8)
        lay.addWidget(ok, 0, Qt.AlignCenter)


class WelcomeDialog(QDialog):
    def __init__(self, settings):
        super().__init__(None)
        self.settings = settings
        self.setWindowTitle(f"أهلًا بك في {APP_NAME}")
        self.setLayoutDirection(Qt.RightToLeft)
        self.setStyleSheet(PANEL_CSS)
        self.setMinimumWidth(380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 22, 26, 20)
        ic = QLabel()
        ic.setPixmap(app_icon().pixmap(64, 64))
        lay.addWidget(ic, 0, Qt.AlignCenter)
        t = QLabel(f"أهلًا بك في {APP_NAME}", objectName="title")
        t.setStyleSheet("font-size:19px;")
        lay.addWidget(t, 0, Qt.AlignCenter)
        lay.addWidget(QLabel(f"من تصميم {AUTHOR}", objectName="sub"), 0, Qt.AlignCenter)
        lay.addSpacing(10)
        how = QLabel("ستظهر أيقونة عائمة على طرف الشاشة.\nاسحب إليها أي ملف — صورة أو PDF أو فيديو أو صوت —\n"
                     "ثم اختر ما تريد فعله به، ويمكنك نقلها إلى أي مكان.")
        how.setAlignment(Qt.AlignCenter)
        lay.addWidget(how)
        lay.addSpacing(10)
        lay.addSpacing(8)
        b = QPushButton("لنبدأ", objectName="primary")
        b.clicked.connect(self.accept)
        lay.addWidget(b, 0, Qt.AlignCenter)

    def accept(self):
        self.settings.setValue("welcomed", True)
        super().accept()


# ------------------------------------------------------------------ أيقونة وتشغيل تلقائي
def app_icon() -> QIcon:
    p = res("icon.png")
    if p:
        return QIcon(p)
    pm = QPixmap(64, 64)
    pm.fill(C2)
    return QIcon(pm)


RUN_KEY = r"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run"
AGENT = Path.home() / "Library/LaunchAgents/app.sigha.plist"


def _exe_cmd() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "sigha"]


def autostart_enabled() -> bool:
    if sys.platform == "win32":
        return QSettings(RUN_KEY, QSettings.NativeFormat).contains(APP_NAME_EN)
    if sys.platform == "darwin":
        return AGENT.exists()
    return False


def set_autostart(on: bool):
    if sys.platform == "win32":
        s = QSettings(RUN_KEY, QSettings.NativeFormat)
        if on:
            s.setValue(APP_NAME_EN, " ".join(f'"{c}"' for c in _exe_cmd()))
        else:
            s.remove(APP_NAME_EN)
    elif sys.platform == "darwin":
        if on:
            AGENT.parent.mkdir(parents=True, exist_ok=True)
            args = "".join(f"<string>{c}</string>" for c in _exe_cmd())
            AGENT.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>Label</key><string>app.sigha</string>
<key>ProgramArguments</key><array>{args}</array><key>RunAtLoad</key><true/></dict></plist>""")
        else:
            AGENT.unlink(missing_ok=True)


# ------------------------------------------------------------------ البداية
def force_light(app):
    """ألوان الأداة فاتحة دائمًا: في الوضع الداكن بالويندوز كان النص يطلع أبيض على خلفية بيضاء."""
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    except Exception:
        pass
    from PySide6.QtGui import QPalette
    pal = QPalette()
    for role, col in ((QPalette.Window, "#F8FAFC"), (QPalette.WindowText, INK), (QPalette.Base, "#FFFFFF"),
                      (QPalette.AlternateBase, "#F1F5F9"), (QPalette.Text, INK), (QPalette.Button, "#FFFFFF"),
                      (QPalette.ButtonText, INK), (QPalette.ToolTipBase, "#FFFFFF"), (QPalette.ToolTipText, INK),
                      (QPalette.PlaceholderText, MUTED), (QPalette.Highlight, "#6366F1"),
                      (QPalette.HighlightedText, "#FFFFFF"), (QPalette.Link, "#4F46E5")):
        pal.setColor(role, QColor(col))
    app.setPalette(pal)


def load_fonts(app):
    force_light(app)
    fam = None
    for fn in ("Cairo-Regular.ttf", "Cairo-Bold.ttf"):
        fp = res("fonts/" + fn)
        if fp:
            ids = QFontDatabase.addApplicationFont(fp)
            fam = fam or (QFontDatabase.applicationFontFamilies(ids) or [None])[0]
    if fam:
        f = QFont(fam, 10)
        f.setHintingPreference(QFont.PreferNoHinting)
        app.setFont(f)
    elif sys.platform == "win32":
        app.setFont(QFont("Segoe UI", 9))


def main():
    if sys.stdout is None or sys.stderr is None:  # نسخة النوافذ بدون كونسول
        sys.stdout = sys.stderr = open(os.devnull, "w")
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME_EN)
    app.setOrganizationName("AmjadAlraddadi")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    load_fonts(app)

    files = [a for a in sys.argv[1:] if os.path.exists(a)]
    # نسخة وحدة فقط: لو الأداة شغالة نرسل لها الملفات ونطلع
    sock = QLocalSocket()
    sock.connectToServer(SERVER)
    if sock.waitForConnected(300):
        sock.write("\n".join(files or ["--show"]).encode())
        sock.waitForBytesWritten(1000)
        return 0
    QLocalServer.removeServer(SERVER)
    server = QLocalServer()
    server.listen(SERVER)

    settings = QSettings()
    if not settings.value("welcomed", False, type=bool):
        WelcomeDialog(settings).exec()
        if settings.value("welcomed", False, type=bool) and not autostart_enabled():
            set_autostart(True)

    bubble = Bubble(settings)
    bubble.show()

    def on_conn():
        c = server.nextPendingConnection()

        def read():
            data = bytes(c.readAll()).decode(errors="ignore").splitlines()
            bubble.show()
            bubble.raise_()
            paths = [Path(x) for x in data if x and x != "--show"]
            if paths:
                bubble.open_files(paths)
        c.readyRead.connect(read)
    server.newConnection.connect(on_conn)

    tray = QSystemTrayIcon(app_icon())
    tray.setToolTip(f"{APP_NAME} — من تصميم {AUTHOR}")
    menu = bubble.app_menu()
    menu.insertAction(menu.actions()[0], QAction("إظهار الأيقونة العائمة أو إخفاؤها", menu,
                                                 triggered=lambda: bubble.setVisible(not bubble.isVisible())))
    tray.setContextMenu(menu)
    tray.activated.connect(lambda r: (bubble.show(), bubble.raise_()) if r == QSystemTrayIcon.Trigger else None)
    tray.show()

    if files:
        QTimer.singleShot(300, lambda: bubble.open_files([Path(f) for f in files]))
    if settings.value("update_check", "") != date.today().isoformat():
        QTimer.singleShot(8000, lambda: bubble.check_updates(manual=False))
    # لو الجهاز يبقى شغال أيام، نفحص مرة كل يوم
    daily = QTimer(app)
    daily.timeout.connect(lambda: settings.value("update_check", "") != date.today().isoformat()
                          and bubble.check_updates(manual=False))
    daily.start(3 * 3600 * 1000)
    return app.exec()
