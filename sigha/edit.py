"""التعديل: تغبيش أجزاء من الصورة والكتابة والملصقات، وتغبيش جزء من الفيديو لمدة محددة،
وإزالة خلفية الصورة على الجهاز نفسه (بدون رفع الصورة لأي مكان)."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

STICKERS = ["😀", "😂", "😍", "😎", "🤩", "🥳", "👍", "👏", "🙏", "💪", "🔥", "⭐", "✨", "❤️", "💙", "💚",
            "✅", "❌", "⚠️", "❓", "❗", "💡", "🎉", "🏆", "🥇", "📌", "📍", "👉", "👈", "👆", "👇", "🎯",
            "📚", "✏️", "🎓", "⏰", "🇸🇦", "☕", "🌟", "💯"]
if sys.platform == "win32":  # الويندوز ما يرسم أعلام الدول (يطلع حرفين بدل العلم)
    STICKERS = ["🌴" if e == "🇸🇦" else e for e in STICKERS]
COLORS = ["#FFFFFF", "#0F172A", "#EF4444", "#F59E0B", "#22C55E", "#3B82F6", "#A855F7"]


# ---------------------------------------------------------------- الصورة
def pil_to_qimage(im) -> QImage:
    im = im.convert("RGBA")
    return QImage(im.tobytes(), im.width, im.height, im.width * 4, QImage.Format_RGBA8888).copy()


def blur_rect(img: QImage, r: QRect):
    """تغبيش قوي لمستطيل داخل الصورة (تصغير ثم تكبير ناعم مرتين)."""
    r = r.intersected(img.rect())
    if r.width() < 2 or r.height() < 2:
        return
    part = img.copy(r)
    for k in (14, 6):
        small = part.scaled(max(1, r.width() // k), max(1, r.height() // k), Qt.IgnoreAspectRatio,
                            Qt.SmoothTransformation)
        part = small.scaled(r.width(), r.height(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    p = QPainter(img)
    p.drawImage(r.topLeft(), part)
    p.end()


def _emoji_font(px: float) -> QFont:
    fam = {"win32": "Segoe UI Emoji", "darwin": "Apple Color Emoji"}.get(sys.platform, "Noto Color Emoji")
    f = QFont(fam)
    f.setPixelSize(max(4, int(px)))
    return f


def default_font_family() -> str:
    """خط هوية المدرسة (DIN Next العربي) إن كان مثبتًا، وإلا خط الأداة.
    أسماؤه تختلف بين الماك والويندوز، فنبحث بالاسم الجزئي ونفضّل الوزن المتوسط."""
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
    fams = QFontDatabase.families()
    din = [f for f in fams if "din next" in f.lower() and ("w23" in f.lower() or "arabic" in f.lower())]
    din.sort(key=lambda f: (0 if "medium" in f.lower() else 1 if "w23" == f.lower()[-3:] else 2, f))
    return din[0] if din else QApplication.font().family()


def _text_font(px: float, family: str | None = None) -> QFont:
    """يرجع خطًا حقيقيًا من ملفات الخط المثبتة (أثقل وزن متوفر حتى العريض)، بدل عريض مصطنع
    قد يجعل النظام يستبدل الخط بخط آخر."""
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication
    fam = family or QApplication.font().family()
    styles = QFontDatabase.styles(fam)
    style = next((st for want in ("Bold", "SemiBold", "Medium", "Regular", "Normal", "Book")
                  for st in styles if st.lower().replace(" ", "") == want.lower()), styles[0] if styles else "")
    f = QFontDatabase.font(fam, style, 12) if style else QFont(fam)
    f.setFamily(fam)
    if fam == QApplication.font().family():
        f.setWeight(QFont.Bold)  # خط الأداة (Cairo) متغير الوزن، فالعريض فيه حقيقي
    f.setPixelSize(max(4, int(px)))
    return f


def draw_text(p: QPainter, txt: str, center: QPointF, px: float, color: str, family: str | None = None):
    """نص بحد داكن حوله عشان يبان على أي خلفية."""
    f = _text_font(px, family)
    lines = txt.split("\n")
    fm = QFontMetricsF(f)
    lh = fm.height()
    path = QPainterPath()
    for i, ln in enumerate(lines):
        w = fm.horizontalAdvance(ln)
        y = center.y() - lh * len(lines) / 2 + lh * i + fm.ascent()
        path.addText(QPointF(center.x() - w / 2, y), f, ln)
    c = QColor(color)
    dark = c.lightness() > 110
    p.setRenderHint(QPainter.Antialiasing)
    p.strokePath(path, QPen(QColor(0, 0, 0, 170) if dark else QColor(255, 255, 255, 200), max(2.0, px / 9),
                            Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.fillPath(path, c)


def draw_sticker(p: QPainter, emoji: str, center: QPointF, px: float):
    f = _emoji_font(px)
    p.setFont(f)
    fm = QFontMetricsF(f)
    w = fm.horizontalAdvance(emoji)
    p.drawText(QPointF(center.x() - w / 2, center.y() + (fm.ascent() - fm.descent()) / 2), emoji)


def render_ops(img: QImage, ops: list[dict], k: float = 1.0) -> QImage:
    """يطبّق التعديلات على نسخة من الصورة. الإحداثيات بمقاس الصورة الأصلية، وk معامل التصغير للمعاينة."""
    out = img.convertToFormat(QImage.Format_ARGB32)
    for op in ops:
        t = op["t"]
        if t == "blur":
            x, y, w, h = (v * k for v in op["r"])
            blur_rect(out, QRectF(x, y, w, h).toAlignedRect())
            continue
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        c = QPointF(op["x"] * k, op["y"] * k)
        if t == "text":
            draw_text(p, op["txt"], c, op["s"] * k, op.get("c", "#FFFFFF"), op.get("f"))
        elif t == "sticker":
            draw_sticker(p, op["e"], c, op["s"] * k)
        p.end()
    return out


def apply_edits(src: Path, answer: str, dst: Path):
    """الصورة تُرسم في نافذة التعديل نفسها (بنفس خطوط المعاينة) ونحفظها هنا بالصيغة المناسبة.
    وإن جاءت تعديلات فقط (مثل الاختبار الذاتي) نرسمها هنا."""
    from .converters import _open_image
    data = json.loads(answer)
    if isinstance(data, dict) and data.get("rendered"):
        tmp = Path(data["rendered"])
        img = QImage(str(tmp))
        tmp.unlink(missing_ok=True)
        if img.isNull():
            raise RuntimeError("تعذّر حفظ الصورة")
    else:
        ops = data["ops"] if isinstance(data, dict) else data
        img = render_ops(pil_to_qimage(_open_image(src)), ops)
    if dst.suffix.lower() in (".jpg", ".jpeg"):
        img = img.convertToFormat(QImage.Format_RGB32)
        ok = img.save(str(dst), "JPG", 95)
    else:
        ok = img.save(str(dst), "PNG")
    if not ok:
        raise RuntimeError("تعذّر حفظ الصورة")
    return dst


# ---------------------------------------------------------------- الفيديو
def vblur_filter(regions: list[dict]) -> str:
    """سلسلة فلاتر ffmpeg: لكل منطقة نقص الجزء ونغبّشه ونرجّعه مكانه بين وقتين.
    الإحداثيات نسب من عرض الفيديو وطوله (0..1)."""
    parts, cur = [], "0:v"
    for i, g in enumerate(regions):
        fx, fy, fw, fh = g["r"]
        s, e = g["s"], g["e"]
        w = f"max(2\\,trunc(iw*{fw:.4f}/2)*2)"
        h = f"max(2\\,trunc(ih*{fh:.4f}/2)*2)"
        parts.append(f"[{cur}]split[m{i}][c{i}]")
        parts.append(f"[c{i}]crop=w={w}:h={h}:x=iw*{fx:.4f}:y=ih*{fy:.4f},"
                     f"boxblur=luma_radius='min(w,h)/5':luma_power=3:chroma_radius='min(cw,ch)/5':chroma_power=3[b{i}]")
        nxt = f"v{i}"
        parts.append(f"[m{i}][b{i}]overlay=x=W*{fx:.4f}:y=H*{fy:.4f}:enable='between(t,{s:.2f},{e:.2f})'[{nxt}]")
        cur = nxt
    return ";".join(parts), f"[{cur}]"


# ---------------------------------------------------------------- إزالة الخلفية
MODEL_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx"
MODEL_SIZE = 178648008
MODEL_SHA256 = "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a"


def data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    d = base / "Sigha" / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def model_path(progress) -> Path:
    """أداة إزالة الخلفية تُحمَّل مرة واحدة فقط (قرابة ١٧٠ م.ب) ثم تعمل بدون إنترنت."""
    dst = data_dir() / "isnet-general-use.onnx"
    if dst.exists() and dst.stat().st_size == MODEL_SIZE:
        return dst
    from .updater import _open
    from .converters import CANCEL, Cancelled
    part = dst.with_suffix(".part")
    req = urllib.request.Request(MODEL_URL, headers={"User-Agent": "Sigha"})
    h = hashlib.sha256()
    try:
        with _open(req, 60) as r, open(part, "wb") as out:
            total = int(r.headers.get("Content-Length") or MODEL_SIZE)
            got = 0
            while chunk := r.read(1 << 17):
                if CANCEL.is_set():
                    raise Cancelled()
                out.write(chunk)
                h.update(chunk)
                got += len(chunk)
                progress(0.75 * got / total, f"تحميل أداة إزالة الخلفية لأول مرة ({got >> 20} من {total >> 20} م.ب)")
    except Exception as e:
        part.unlink(missing_ok=True)
        if e.__class__.__name__ == "Cancelled":
            raise
        raise RuntimeError("تعذّر تحميل أداة إزالة الخلفية، تأكد من الإنترنت ثم حاول مرة أخرى")
    if h.hexdigest() != MODEL_SHA256:
        part.unlink(missing_ok=True)
        raise RuntimeError("ملف أداة إزالة الخلفية غير سليم، حاول مرة أخرى")
    part.replace(dst)
    return dst


_SESSION = None


def remove_background(im, progress):
    """يرجع الصورة بخلفية شفافة (PIL RGBA)."""
    global _SESSION
    import numpy as np
    from PIL import Image
    mp = model_path(progress)
    progress(0.8, "جاري إزالة الخلفية")
    if _SESSION is None:
        import onnxruntime as ort
        _SESSION = ort.InferenceSession(str(mp), providers=["CPUExecutionProvider"])
    rgb = im.convert("RGB")
    x = np.asarray(rgb.resize((1024, 1024), Image.LANCZOS), dtype=np.float32)
    x = x / max(float(x.max()), 1e-6) - 0.5
    x = x.transpose(2, 0, 1)[None]
    inp = _SESSION.get_inputs()[0].name
    pred = _SESSION.run(None, {inp: x})[0][:, 0, :, :]
    mi, ma = pred.min(), pred.max()
    pred = (pred - mi) / max(ma - mi, 1e-6)
    mask = Image.fromarray((np.squeeze(pred) * 255).astype("uint8"), "L").resize(rgb.size, Image.LANCZOS)
    out = rgb.convert("RGBA")
    out.putalpha(mask)
    return out
