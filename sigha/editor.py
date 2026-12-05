"""نافذة تعديل الصورة: كل كتابة أو ملصق أو تغبيش قطعة مستقلة تُسحب لأي مكان، وتُكبَّر وتُصغَّر
من ركنها أو من شريط الحجم، وتُعدَّل أو تُحذف بعد وضعها. والصورة المحفوظة تُرسم بنفس طريقة المعاينة."""
from __future__ import annotations

import json
import math
import tempfile
import uuid
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QSettings
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QFontComboBox, QGraphicsItem, QGraphicsPixmapItem, QGraphicsScene,
                               QGraphicsView, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QPushButton,
                               QSlider, QToolButton, QWidget)

from . import converters as cv
from . import edit
from .pickers import Base

HANDLE = 14  # حجم مقبض التكبير بنقاط الشاشة


def _ask_text(parent, title, value=""):
    dlg = QInputDialog(parent)
    dlg.setLayoutDirection(Qt.RightToLeft)
    dlg.setWindowTitle(title)
    dlg.setLabelText("اكتب النص:")
    dlg.setTextValue(value)
    dlg.setOkButtonText("تم")
    dlg.setCancelButtonText("إلغاء")
    return dlg.textValue().strip() if dlg.exec() else None


class Piece(QGraphicsItem):
    """قطعة قابلة للسحب، ولها مقبض في الركن لتغيير الحجم."""
    kind = ""

    def __init__(self, ed):
        super().__init__()
        self.ed = ed
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable |
                      QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.resizing = None

    def view_scale(self):
        v = self.scene().views()[0] if self.scene() and self.scene().views() else None
        return v.transform().m11() if v else 1.0

    def handle_rect(self) -> QRectF:
        r = self.box()
        h = HANDLE / self.view_scale()
        return QRectF(r.right() - h / 2, r.bottom() - h / 2, h, h)

    def boundingRect(self):
        h = HANDLE / self.view_scale()
        return self.box().adjusted(-h, -h, h, h)

    def paint_frame(self, p: QPainter):
        if not self.isSelected():
            return
        s = self.view_scale()
        pen = QPen(QColor("#6366F1"), 2 / s, Qt.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRect(self.box())
        p.setPen(QPen(QColor("white"), 2 / s))
        p.setBrush(QColor("#6366F1"))
        p.drawRect(self.handle_rect())

    def hoverMoveEvent(self, e):
        on = self.isSelected() and self.handle_rect().contains(e.pos())
        self.setCursor(Qt.SizeFDiagCursor if on else Qt.SizeAllCursor)

    def mousePressEvent(self, e):
        if self.isSelected() and self.handle_rect().contains(e.pos()) and e.button() == Qt.LeftButton:
            self.resizing = (e.scenePos(), self.state())
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.resizing:
            self.prepareGeometryChange()
            self.resize_to(e.scenePos(), *self.resizing)
            self.update()
            self.ed.sync_controls()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.resizing:
            self.resizing = None
            self.ed.changed()
            return
        super().mouseReleaseEvent(e)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged and self.kind == "blur":
            self.update()
        return super().itemChange(change, value)


class SizedPiece(Piece):
    """كتابة أو ملصق: موضعه هو مركزه، وحجمه رقم واحد."""

    def __init__(self, ed, size):
        super().__init__(ed)
        self.size = size

    def state(self):
        return self.size

    def resize_to(self, now, start, s0):
        c = self.scenePos()
        d0 = max(4.0, math.dist((start.x(), start.y()), (c.x(), c.y())))
        d1 = math.dist((now.x(), now.y()), (c.x(), c.y()))
        self.size = max(6.0, s0 * d1 / d0)

    def set_size(self, s):
        self.prepareGeometryChange()
        self.size = s
        self.update()


class TextPiece(SizedPiece):
    kind = "text"

    def __init__(self, ed, txt, size, color, family):
        super().__init__(ed, size)
        self.txt, self.color, self.family = txt, color, family

    def box(self):
        fm = QFontMetricsF(edit._text_font(self.size, self.family))
        lines = self.txt.split("\n")
        w = max(fm.horizontalAdvance(ln) for ln in lines)
        h = fm.height() * len(lines)
        m = self.size / 8 + 4
        return QRectF(-w / 2 - m, -h / 2 - m, w + 2 * m, h + 2 * m)

    def paint(self, p, opt, w=None):
        edit.draw_text(p, self.txt, QPointF(0, 0), self.size, self.color, self.family)
        self.paint_frame(p)

    def mouseDoubleClickEvent(self, e):
        t = _ask_text(self.ed, "تعديل النص", self.txt)
        if t:
            self.prepareGeometryChange()
            self.txt = t
            self.update()
            self.ed.changed()

    def op(self, k):
        return {"t": "text", "x": round(self.x() / k), "y": round(self.y() / k), "s": round(self.size / k, 1),
                "c": self.color, "f": self.family, "txt": self.txt}


class StickerPiece(SizedPiece):
    kind = "sticker"

    def __init__(self, ed, emoji, size):
        super().__init__(ed, size)
        self.emoji = emoji

    def box(self):
        h = self.size * 1.3
        return QRectF(-h / 2, -h / 2, h, h)

    def paint(self, p, opt, w=None):
        edit.draw_sticker(p, self.emoji, QPointF(0, 0), self.size)
        self.paint_frame(p)

    def op(self, k):
        return {"t": "sticker", "x": round(self.x() / k), "y": round(self.y() / k), "s": round(self.size / k, 1),
                "e": self.emoji}


class BlurPiece(Piece):
    """مستطيل تغبيش: موضعه ركنه الأعلى الأيسر، ويرسم الصورة الأصلية التي تحته مغبّشة."""
    kind = "blur"

    def __init__(self, ed, w, h):
        super().__init__(ed)
        self.w, self.h = w, h
        self.setZValue(1)

    def box(self):
        return QRectF(0, 0, self.w, self.h)

    def state(self):
        return (self.w, self.h)

    def resize_to(self, now, start, s0):
        loc = self.mapFromScene(now)
        self.w, self.h = max(10.0, loc.x()), max(10.0, loc.y())

    def paint(self, p, opt, w=None):
        r = QRectF(self.scenePos(), self.box().size()).toAlignedRect().intersected(self.ed.base.rect())
        if r.width() > 2 and r.height() > 2:
            part = self.ed.base.copy(r)
            edit.blur_rect(part, part.rect())
            p.drawImage(self.mapFromScene(QPointF(r.topLeft())), part)
        self.paint_frame(p)

    def op(self, k):
        return {"t": "blur", "r": [round(self.x() / k), round(self.y() / k), round(self.w / k), round(self.h / k)]}


class View(QGraphicsView):
    def __init__(self, ed):
        super().__init__()
        self.ed = ed
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.setLayoutDirection(Qt.LeftToRight)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QGraphicsView { background: #E2E8F0; border: none; border-radius: 12px; }")
        self.making = None

    def fit(self):
        self.fitInView(self.ed.bg, Qt.KeepAspectRatio)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def piece_at(self, pos):
        it = self.itemAt(pos)
        return it if isinstance(it, Piece) else None

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton or self.piece_at(e.position().toPoint()):
            super().mousePressEvent(e)
            return
        sp = self.mapToScene(e.position().toPoint())
        if not self.ed.bg.contains(sp):
            self.scene().clearSelection()
            return
        mode = self.ed.mode
        if mode == "blur":
            b = BlurPiece(self.ed, 1, 1)
            b.setPos(sp)
            self.ed.add_piece(b)
            self.making = (b, sp)
        elif mode == "text":
            t = _ask_text(self.ed, "كتابة على الصورة")
            if t:
                self.ed.add_piece(TextPiece(self.ed, t, self.ed.new_size(), self.ed.color, self.ed.family()), sp)
        elif mode == "sticker":
            self.ed.add_piece(StickerPiece(self.ed, self.ed.emoji, self.ed.new_size() * 1.6), sp)
        else:
            self.scene().clearSelection()

    def mouseMoveEvent(self, e):
        if self.making:
            b, a = self.making
            sp = self.mapToScene(e.position().toPoint())
            b.prepareGeometryChange()
            b.setPos(min(a.x(), sp.x()), min(a.y(), sp.y()))
            b.w, b.h = abs(sp.x() - a.x()), abs(sp.y() - a.y())
            b.update()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.making:
            b, _ = self.making
            self.making = None
            if b.w < 8 or b.h < 8:
                self.ed.remove_piece(b)
            else:
                b.setSelected(True)
                self.ed.changed()
            return
        super().mouseReleaseEvent(e)

    def wheelEvent(self, e):
        sel = self.ed.selected()
        if isinstance(sel, SizedPiece):
            sel.set_size(max(6.0, sel.size * (1.08 if e.angleDelta().y() > 0 else 1 / 1.08)))
            self.ed.sync_controls()
            return
        super().wheelEvent(e)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.ed.delete_selected()
            return
        super().keyPressEvent(e)


class ImageEditor(Base):
    PREVIEW_MAX = 1600

    def __init__(self, image: Path, title: str):
        super().__init__(title, "اختر أداة ثم اضغط على الصورة. اسحب أي كتابة أو ملصق أو تغبيش لتحريكه، "
                                "واسحب المربع في ركنه لتكبيره أو تصغيره، واضغط مرتين على الكتابة لتعديلها.")
        self.settings = QSettings("Sigha", "Sigha")
        self.full = edit.pil_to_qimage(cv._open_image(image))
        self.full_w, self.full_h = self.full.width(), self.full.height()
        self.k = min(1.0, self.PREVIEW_MAX / max(self.full_w, self.full_h))
        self.base = self.full.scaled(int(self.full_w * self.k), int(self.full_h * self.k), Qt.KeepAspectRatio,
                                     Qt.SmoothTransformation) if self.k < 1 else self.full
        self.pieces: list[Piece] = []
        self.mode = "text"
        self.color = self.settings.value("edit/color", "#FFFFFF")
        self.emoji = edit.STICKERS[0]

        # الأدوات
        bar = QHBoxLayout()
        self.tools = QButtonGroup(self)
        self.tool_btns = {}
        for key, txt in (("select", "✋ تحريك"), ("text", "✍️ كتابة"), ("sticker", "😀 ملصق"), ("blur", "🔳 تغبيش")):
            b = QPushButton(txt, objectName="plain", cursor=Qt.PointingHandCursor, checkable=True)
            b.setStyleSheet("QPushButton:checked { background: #6366F1; color: white; font-weight: 700; }")
            b.clicked.connect(lambda _=False, k=key: self.set_mode(k))
            self.tools.addButton(b)
            self.tool_btns[key] = b
            bar.addWidget(b)
        bar.addSpacing(14)
        bar.addWidget(QLabel("الحجم", objectName="sub"))
        self.size = QSlider(Qt.Horizontal)
        self.size.setRange(2, 40)
        self.size.setValue(8)
        self.size.setFixedWidth(150)
        self.size.valueChanged.connect(self.size_moved)
        bar.addWidget(self.size)
        bar.addStretch(1)
        dele = QPushButton("🗑 حذف المحدد", objectName="plain", cursor=Qt.PointingHandCursor)
        dele.clicked.connect(self.delete_selected)
        bar.addWidget(dele)
        undo = QPushButton("↩︎ تراجع", objectName="plain", cursor=Qt.PointingHandCursor)
        undo.clicked.connect(self.undo)
        bar.addWidget(undo)
        self.lay.addLayout(bar)

        # الخط واللون
        self.text_row = QWidget()
        cr = QHBoxLayout(self.text_row)
        cr.setContentsMargins(0, 0, 0, 0)
        cr.addWidget(QLabel("الخط:", objectName="sub"))
        self.font_box = QFontComboBox()
        from PySide6.QtGui import QFontDatabase
        self.font_box.setWritingSystem(QFontDatabase.Arabic)
        saved = self.settings.value("edit/font", "")
        self.font_box.setCurrentFont(QFont(saved if saved in QFontDatabase.families() else edit.default_font_family()))
        self.font_box.setFixedWidth(230)
        self.font_box.currentFontChanged.connect(self.font_changed)
        cr.addWidget(self.font_box)
        cr.addSpacing(10)
        cr.addWidget(QLabel("اللون:", objectName="sub"))
        self.color_btns = {}
        for c in edit.COLORS:
            b = QToolButton(cursor=Qt.PointingHandCursor)
            b.setFixedSize(28, 28)
            b.clicked.connect(lambda _=False, c=c: self.set_color(c))
            cr.addWidget(b)
            self.color_btns[c] = b
        cr.addStretch(1)
        self.lay.addWidget(self.text_row)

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

        self.scene = QGraphicsScene(self)
        self.bg = QGraphicsPixmapItem(QPixmap.fromImage(self.base))
        self.bg.setTransformationMode(Qt.SmoothTransformation)
        self.bg.setZValue(0)
        self.scene.addItem(self.bg)
        self.scene.setSceneRect(self.bg.boundingRect())
        self.scene.selectionChanged.connect(self.sync_controls)
        self.view = View(self)
        self.view.setScene(self.scene)
        self.view.setMinimumSize(640, 420)
        self.lay.addWidget(self.view, 1)
        self.footer()
        self.set_color(self.color)
        self.set_mode("text")
        self.resize(980, 800)

    # ---------------- الحالة
    def family(self):
        return self.font_box.currentFont().family()

    def new_size(self):
        return min(self.base.width(), self.base.height()) * self.size.value() / 100

    def selected(self):
        sel = self.scene.selectedItems()
        return sel[0] if sel else None

    def set_mode(self, m):
        self.mode = m
        self.tool_btns[m].setChecked(True)
        self.text_row.setVisible(m == "text" or isinstance(self.selected(), TextPiece))
        self.stick_box.setVisible(m == "sticker")
        self.view.setCursor(Qt.CrossCursor if m == "blur" else Qt.ArrowCursor if m == "select"
                            else Qt.PointingHandCursor)
        self.changed()

    def set_color(self, c):
        self.color = c
        self.settings.setValue("edit/color", c)
        for col, b in self.color_btns.items():
            ring = "3px solid #6366F1" if col == c else "2px solid #CBD5E1"
            b.setStyleSheet(f"QToolButton {{ background: {col}; border: {ring}; border-radius: 14px; }}")
        sel = self.selected()
        if isinstance(sel, TextPiece):
            sel.color = c
            sel.update()

    def font_changed(self, f):
        self.settings.setValue("edit/font", f.family())
        sel = self.selected()
        if isinstance(sel, TextPiece):
            sel.prepareGeometryChange()
            sel.family = f.family()
            sel.update()

    def set_emoji(self, em):
        self.emoji = em
        for b in self.stick_btns:
            b.setChecked(b.text() == em)
        sel = self.selected()
        if isinstance(sel, StickerPiece):
            sel.emoji = em
            sel.update()

    def size_moved(self, v):
        sel = self.selected()
        if isinstance(sel, SizedPiece) and not getattr(self, "_syncing", False):
            mult = 1.6 if isinstance(sel, StickerPiece) else 1.0
            sel.set_size(self.new_size() * mult)

    def sync_controls(self):
        """لما تختار قطعة، الأدوات تعرض خطها ولونها وحجمها، وأي تغيير ينطبق عليها."""
        sel = self.selected()
        self._syncing = True
        if isinstance(sel, SizedPiece):
            mult = 1.6 if isinstance(sel, StickerPiece) else 1.0
            base = min(self.base.width(), self.base.height())
            self.size.setValue(max(2, min(40, round(sel.size / mult / base * 100))))
        if isinstance(sel, TextPiece):
            self.font_box.blockSignals(True)
            self.font_box.setCurrentFont(QFont(sel.family))
            self.font_box.blockSignals(False)
            self.color = sel.color
            for col, b in self.color_btns.items():
                ring = "3px solid #6366F1" if col == sel.color else "2px solid #CBD5E1"
                b.setStyleSheet(f"QToolButton {{ background: {col}; border: {ring}; border-radius: 14px; }}")
        self._syncing = False
        self.text_row.setVisible(self.mode == "text" or isinstance(sel, TextPiece))

    # ---------------- القطع
    def add_piece(self, piece, pos=None):
        if pos is not None:
            piece.setPos(pos)
        if not isinstance(piece, BlurPiece):
            piece.setZValue(10 + len(self.pieces))
        self.scene.addItem(piece)
        self.pieces.append(piece)
        self.scene.clearSelection()
        piece.setSelected(True)
        self.changed()

    def remove_piece(self, piece):
        if piece in self.pieces:
            self.pieces.remove(piece)
        self.scene.removeItem(piece)
        self.changed()

    def delete_selected(self):
        for it in list(self.scene.selectedItems()):
            if isinstance(it, Piece):
                self.remove_piece(it)

    def undo(self):
        if self.pieces:
            self.remove_piece(self.pieces[-1])

    def add(self, op):
        """يضيف قطعة من وصف بمقاس الصورة الأصلية (يستخدمه الاختبار الذاتي)."""
        k = self.k
        if op["t"] == "blur":
            x, y, w, h = (v * k for v in op["r"])
            p = BlurPiece(self, w, h)
            self.add_piece(p, QPointF(x, y))
        elif op["t"] == "text":
            p = TextPiece(self, op["txt"], op["s"] * k, op.get("c", "#FFFFFF"), op.get("f") or self.family())
            self.add_piece(p, QPointF(op["x"] * k, op["y"] * k))
        else:
            p = StickerPiece(self, op["e"], op["s"] * k)
            self.add_piece(p, QPointF(op["x"] * k, op["y"] * k))

    def ops(self):
        blurs = [p for p in self.pieces if isinstance(p, BlurPiece)]
        rest = sorted((p for p in self.pieces if not isinstance(p, BlurPiece)), key=lambda p: p.zValue())
        return [p.op(self.k) for p in blurs + rest]

    def changed(self):
        n = len(self.pieces)
        self.count.setText(f"عدد التعديلات: {n}")
        self.ok.setText("حفظ الصورة")
        self.ok.setEnabled(n > 0)

    def finish(self):
        """نرسم الصورة النهائية هنا بنفس خطوط المعاينة، فيطلع المحفوظ مطابقًا لما تراه."""
        if not self.pieces:
            return
        ops = self.ops()
        img = edit.render_ops(self.full, ops)
        tmp = Path(tempfile.gettempdir()) / f"sigha_edit_{uuid.uuid4().hex[:8]}.png"
        if not img.save(str(tmp), "PNG"):
            return
        self.answer = json.dumps({"rendered": str(tmp), "ops": ops}, ensure_ascii=False)
        self.accept()
