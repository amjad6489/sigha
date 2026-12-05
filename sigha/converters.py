"""محرّك التحويل في صيغة — دوال بدون واجهة، تشتغل على ويندوز والماك."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

IMG = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".heic", ".heif", ".ico"}
PDF = {".pdf"}
VID = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".3gp", ".mts"}
AUD = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".wma", ".opus"}
OFFICE = {".doc", ".docx", ".odt", ".rtf", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".odp"}
ZIP = {".zip"}

KIND_NAMES = {"img": "صور", "pdf": "PDF", "vid": "فيديو", "aud": "صوت", "office": "مستندات أوفيس",
              "zip": "ملف مضغوط", "other": "ملفات"}

Progress = Callable[[float, str], None]  # (0..1, رسالة)

CANCEL = threading.Event()


class Cancelled(Exception):
    pass


def kind_of(p: Path) -> str:
    e = p.suffix.lower()
    for k, s in (("img", IMG), ("pdf", PDF), ("vid", VID), ("aud", AUD), ("office", OFFICE), ("zip", ZIP)):
        if e in s:
            return k
    return "other"


def unique(path: Path) -> Path:
    if not path.exists():
        return path
    stem, ext, i = path.stem, path.suffix, 2
    while True:
        cand = path.with_name(f"{stem} ({i}){ext}")
        if not cand.exists():
            return cand
        i += 1


def out_path(src: Path, ext: str, tag: str = "") -> Path:
    name = src.stem + (f"_{tag}" if tag else "") + ext
    return unique(src.with_name(name))


# ---------------------------------------------------------------- ffmpeg
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        exe = shutil.which("ffmpeg")
        if exe:
            return exe
        raise RuntimeError("تعذّر العثور على ffmpeg")


def media_duration(src: Path) -> float:
    r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", str(src)], capture_output=True, text=True,
                       errors="ignore", creationflags=_NO_WINDOW)
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", r.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0


def run_ffmpeg(args: list[str], duration: float, progress: Progress, label: str, base=0.0, span=1.0):
    cmd = [ffmpeg_exe(), "-hide_banner", "-y", *args]
    p = subprocess.Popen(cmd, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True,
                         errors="ignore", creationflags=_NO_WINDOW)
    tail = []
    for line in iter(p.stderr.readline, ""):
        if CANCEL.is_set():
            p.kill()
            p.wait()
            Path(args[-1]).unlink(missing_ok=True)
            raise Cancelled()
        tail = (tail + [line])[-15:]
        m = re.search(r"time=(\d+):(\d+):([\d.]+)", line)
        if m and duration > 0:
            t = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
            progress(base + span * min(t / duration, 1.0), label)
    if p.wait() != 0:
        Path(args[-1]).unlink(missing_ok=True)
        raise RuntimeError("تعذّر تحويل الملف:\n" + "".join(tail[-3:]).strip())


# ---------------------------------------------------------------- الأفعال
@dataclass
class Action:
    id: str
    label: str
    group: str
    kinds: set[str]
    fn: Callable
    multi_only: bool = False      # يحتاج أكثر من ملف (مثل الدمج)
    ask: str | None = None        # سؤال يُعرض قبل التنفيذ (مثل أرقام الصفحات)
    each: bool = True             # ينفّذ على كل ملف لحاله
    same_ext: tuple = ()          # يختفي لو كل الملفات أصلًا بهالصيغة
    only_ext: tuple = ()          # يظهر فقط لهالصيغ
    pick: str | None = None       # اختيار بصري قبل التنفيذ: "pages" للصفحات أو "frames" للقطات الفيديو
    extra: dict = field(default_factory=dict)


ACTIONS: list[Action] = []


def action(id, label, group, kinds, **kw):
    def deco(fn):
        ACTIONS.append(Action(id, label, group, set(kinds), fn, **kw))
        return fn
    return deco


def actions_for(files: list[Path]) -> list[Action]:
    kinds = {kind_of(f) for f in files}
    res = []
    for a in ACTIONS:
        if a.multi_only and len(files) < 2:
            continue
        if a.pick and len(files) > 1:
            continue
        if a.only_ext and not all(f.suffix.lower() in a.only_ext for f in files):
            continue
        if a.same_ext and all(f.suffix.lower() in a.same_ext for f in files):
            continue
        if "any" in a.kinds or kinds <= a.kinds:
            res.append(a)
    return res


def run_action(a: Action, files: list[Path], progress_cb: Progress, answer: str | None = None) -> list[Path]:
    CANCEL.clear()

    def progress(v, m):
        if CANCEL.is_set():
            raise Cancelled()
        progress_cb(v, m)
    outs: list[Path] = []
    if a.each:
        n = len(files)
        for i, f in enumerate(files):
            def sub(v, msg, i=i):
                progress((i + v) / n, f"{msg} ({i + 1}/{n})" if n > 1 else msg)
            r = a.fn(f, sub, answer) if (a.ask or a.pick) else a.fn(f, sub)
            outs += r if isinstance(r, list) else [r]
    else:
        r = a.fn(files, progress, answer) if (a.ask or a.pick) else a.fn(files, progress)
        outs += r if isinstance(r, list) else [r]
    progress(1.0, "تم")
    return outs


# ---------------------------------------------------------------- الصور
def _open_image(src: Path):
    from PIL import Image, ImageOps
    if src.suffix.lower() in (".heic", ".heif"):
        import pillow_heif
        pillow_heif.register_heif_opener()
    im = Image.open(src)
    im = ImageOps.exif_transpose(im)
    return im


def _save_image(src: Path, ext: str, tag="", quality=92, scale=1.0, max_side=0):
    from PIL import Image
    im = _open_image(src)
    if scale != 1.0:
        im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
    if max_side and max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.LANCZOS)
    dst = out_path(src, ext, tag)
    if ext in (".jpg", ".pdf", ".bmp"):
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, "white")
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
    if ext == ".jpg":
        im.save(dst, "JPEG", quality=quality, optimize=True, progressive=True)
    elif ext == ".webp":
        im.save(dst, "WEBP", quality=quality, method=6)
    elif ext == ".png":
        im.save(dst, "PNG", optimize=True)
    elif ext == ".ico":
        im.save(dst, "ICO", sizes=[(s, s) for s in (16, 32, 48, 64, 128, 256)])
    elif ext == ".pdf":
        im.save(dst, "PDF", resolution=150)
    else:
        im.save(dst)
    return dst


for _ext, _lbl in ((".png", "PNG"), (".jpg", "JPG"), (".webp", "WEBP"), (".pdf", "PDF"), (".ico", "أيقونة ICO")):
    action(f"img_to_{_ext[1:]}", f"إلى {_lbl}", "تحويل الصيغة", {"img"},
           same_ext=(".jpg", ".jpeg") if _ext == ".jpg" else (_ext,))(
        lambda f, p, e=_ext: (p(0.3, "جاري التحويل"), _save_image(f, e))[1])


@action("img_compress", "ضغط الصورة (حجم أقل)", "الجودة والحجم", {"img"})
def img_compress(f, progress):
    progress(0.3, "جاري الضغط")
    ext = ".png" if f.suffix.lower() == ".png" and _open_image(f).mode == "RGBA" else ".jpg"
    if ext == ".png":
        from PIL import Image
        im = _open_image(f)
        if max(im.size) > 2560:
            im.thumbnail((2560, 2560), Image.LANCZOS)
        dst = out_path(f, ".png", "مضغوط")
        im.quantize(256, method=Image.Quantize.FASTOCTREE).save(dst, optimize=True)
        return dst
    return _save_image(f, ".jpg", "مضغوط", quality=72, max_side=2560)


@action("img_half", "تصغير الأبعاد للنصف", "الجودة والحجم", {"img"})
def img_half(f, progress):
    progress(0.3, "جاري التصغير")
    ext = f.suffix.lower() if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else ".jpg"
    return _save_image(f, ".jpg" if ext == ".jpeg" else ext, "نصف", scale=0.5)


# ---------------------------------------------------------------- PDF
def _fitz():
    import pymupdf
    return pymupdf


def parse_pages(text: str, n: int) -> list[int]:
    """'1-3, 5, 8-' → فهارس صفرية."""
    pages: list[int] = []
    text = text.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩،", "0123456789,")).replace(" ", "")
    for part in filter(None, text.split(",")):
        if "-" in part:
            a, b = part.split("-", 1)
            a = int(a) if a else 1
            b = int(b) if b else n
            pages += list(range(a - 1, min(b, n)))
        else:
            if 1 <= int(part) <= n:
                pages.append(int(part) - 1)
    if not pages:
        raise RuntimeError("الصفحات المختارة غير موجودة في الملف")
    return pages


def _pdf_to_images(f, progress, ext, first_only=False, tag=""):
    fz = _fitz()
    doc = fz.open(f)
    n = 1 if first_only else doc.page_count
    outs = []
    folder = f.parent if (first_only or n == 1) else unique(f.with_name(f.stem + "_صفحات"))
    folder.mkdir(exist_ok=True)
    for i in range(n):
        progress(i / n, "جاري تحويل الصفحات")
        pix = doc[i].get_pixmap(dpi=200, alpha=False)
        name = f"{f.stem}{'_' + tag if tag else ''}{ext}" if first_only or n == 1 else f"صفحة_{i + 1:03d}{ext}"
        dst = unique(folder / name)
        if ext == ".jpg":
            pix.save(dst, jpg_quality=90)
        else:
            pix.save(dst)
        outs.append(dst)
    return outs if first_only or n == 1 else [folder]


action("pdf_to_png", "إلى صور PNG (كل صفحة)", "تحويل الصيغة", {"pdf"})(lambda f, p: _pdf_to_images(f, p, ".png"))
action("pdf_to_jpg", "إلى صور JPG (كل صفحة)", "تحويل الصيغة", {"pdf"})(lambda f, p: _pdf_to_images(f, p, ".jpg"))


@action("pdf_to_word", "إلى Word", "تحويل الصيغة", {"pdf"})
def pdf_to_word(f, progress):
    from pdf2docx import Converter
    progress(0.1, "جاري التحويل إلى Word")
    dst = out_path(f, ".docx")
    cv = Converter(str(f))
    try:
        cv.convert(str(dst))
    finally:
        cv.close()
    return dst


@action("pdf_to_txt", "استخراج النص", "تحويل الصيغة", {"pdf"})
def pdf_to_txt(f, progress):
    doc = _fitz().open(f)
    dst = out_path(f, ".txt")
    dst.write_text("\n\n".join(pg.get_text() for pg in doc), encoding="utf-8")
    return dst


action("pdf_shot", "لقطة للصفحة الأولى", "لقطات", {"pdf"})(
    lambda f, p: _pdf_to_images(f, p, ".png", first_only=True, tag="لقطة"))


@action("pdf_split", "فصل كل صفحة في ملف", "فصل ودمج", {"pdf"})
def pdf_split(f, progress):
    fz = _fitz()
    doc = fz.open(f)
    folder = unique(f.with_name(f.stem + "_مفصول"))
    folder.mkdir()
    for i in range(doc.page_count):
        progress(i / doc.page_count, "جاري الفصل")
        one = fz.open()
        one.insert_pdf(doc, from_page=i, to_page=i)
        one.save(folder / f"صفحة_{i + 1:03d}.pdf", garbage=3, deflate=True)
    return folder


@action("pdf_extract", "اختيار صفحات وحفظها في ملف…", "فصل ودمج", {"pdf"}, pick="pages")
def pdf_extract(f, progress, answer):
    fz = _fitz()
    doc = fz.open(f)
    pages = parse_pages(answer or "", doc.page_count)
    out = fz.open()
    for i, pg in enumerate(pages):
        progress(i / len(pages), "جاري الاستخراج")
        out.insert_pdf(doc, from_page=pg, to_page=pg)
    dst = out_path(f, ".pdf", "صفحات")
    out.save(dst, garbage=3, deflate=True)
    return dst


@action("pdf_delete", "حذف صفحات تختارها…", "فصل ودمج", {"pdf"}, pick="pages")
def pdf_delete(f, progress, answer):
    fz = _fitz()
    doc = fz.open(f)
    drop = set(parse_pages(answer or "", doc.page_count))
    keep = [i for i in range(doc.page_count) if i not in drop]
    if not keep:
        raise RuntimeError("لا يمكن حذف جميع الصفحات")
    doc.select(keep)
    dst = out_path(f, ".pdf", "معدل")
    doc.save(dst, garbage=3, deflate=True)
    return dst


@action("pdf_rotate", "تدوير الصفحات ٩٠°", "فصل ودمج", {"pdf"})
def pdf_rotate(f, progress):
    doc = _fitz().open(f)
    for pg in doc:
        pg.set_rotation((pg.rotation + 90) % 360)
    dst = out_path(f, ".pdf", "مدور")
    doc.save(dst, garbage=3, deflate=True)
    return dst


@action("pdf_merge", "دمج الملفات في PDF واحد", "فصل ودمج", {"pdf", "img", "office"}, multi_only=True, each=False)
def pdf_merge(files, progress):
    fz = _fitz()
    out = fz.open()
    for i, f in enumerate(files):
        progress(i / len(files), "جاري الدمج")
        if kind_of(f) == "pdf":
            out.insert_pdf(fz.open(f))
        elif kind_of(f) == "office":
            tmpd = Path(tempfile.mkdtemp(prefix="sigha_"))
            try:
                out.insert_pdf(fz.open(office_pdf(f, tmpd / "x.pdf")))
            finally:
                shutil.rmtree(tmpd, ignore_errors=True)
        else:
            tmp = _save_image(f, ".pdf", "tmp")
            try:
                out.insert_pdf(fz.open(tmp))
            finally:
                tmp.unlink(missing_ok=True)
    dst = unique(files[0].with_name(files[0].stem + "_مدموج.pdf"))
    out.save(dst, garbage=3, deflate=True)
    return dst


@action("pdf_compress", "ضغط PDF (حجم أقل)", "الجودة والحجم", {"pdf"})
def pdf_compress(f, progress):
    doc = _fitz().open(f)
    progress(0.2, "جاري ضغط الصور داخل الملف")
    try:
        doc.rewrite_images(dpi_threshold=160, dpi_target=120, quality=65, lossy=True, lossless=True, bitonal=True,
                           color=True, gray=True, set_to_gray=False)
    except Exception:
        pass
    progress(0.7, "جاري الحفظ")
    dst = out_path(f, ".pdf", "مضغوط")
    doc.save(dst, garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, clean=True)
    if dst.stat().st_size >= f.stat().st_size:
        dst.unlink()
        raise RuntimeError("الملف مضغوط مسبقًا، ولا يمكن تصغيره أكثر")
    return dst


# ---------------------------------------------------------------- الفيديو
def _vid(f, progress, args, ext, tag, label, dur=None):
    dur = dur if dur is not None else media_duration(f)
    dst = out_path(f, ext, tag)
    run_ffmpeg(["-i", str(f), *args, str(dst)], dur, progress, label)
    return dst


H264 = ["-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
AAC = ["-c:a", "aac", "-b:a", "128k"]

action("vid_to_mp4", "إلى MP4", "تحويل الصيغة", {"vid"}, same_ext=(".mp4",))(
    lambda f, p: _vid(f, p, [*H264, "-crf", "20", *AAC], ".mp4", "" if f.suffix.lower() != ".mp4" else "محول",
                      "جاري التحويل إلى MP4"))
action("vid_to_mp3", "استخراج الصوت MP3", "تحويل الصيغة", {"vid"})(
    lambda f, p: _vid(f, p, ["-vn", "-c:a", "libmp3lame", "-q:a", "2"], ".mp3", "", "جاري استخراج الصوت"))


@action("vid_gif_range", "GIF من جزء تختاره…", "تحويل الصيغة", {"vid"}, pick="range")
def vid_gif_range(f, progress, answer):
    s_, e_ = (answer or "0-5").split("-", 1)
    start, end = float(s_), float(e_)
    vf = "fps=12,scale=480:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse=dither=bayer"
    dst = out_path(f, ".gif")
    run_ffmpeg(["-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", str(f), "-filter_complex", vf,
                "-loop", "0", str(dst)], end - start, progress, "جاري صنع GIF")
    return dst


@action("vid_to_gif", "إلى GIF (أول ١٥ ثانية)", "تحويل الصيغة", {"vid"})
def vid_to_gif(f, progress):
    vf = "fps=12,scale=480:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse=dither=bayer"
    return _vid(f, progress, ["-t", "15", "-filter_complex", vf, "-loop", "0"], ".gif", "", "جاري صنع GIF",
                dur=min(media_duration(f), 15))


action("vid_compress", "ضغط الفيديو (حجم أقل)", "الجودة والحجم", {"vid"})(
    lambda f, p: _vid(f, p, [*H264, "-crf", "28", "-vf", "scale='min(1920,iw)':-2", "-c:a", "aac", "-b:a", "96k"],
                      ".mp4", "مضغوط", "جاري الضغط"))
action("vid_720", "خفض الجودة إلى 720p", "الجودة والحجم", {"vid"})(
    lambda f, p: _vid(f, p, [*H264, "-crf", "24", "-vf", "scale=-2:'min(720,ih)'", *AAC], ".mp4", "720p",
                      "جاري التحويل إلى 720p"))
action("vid_480", "خفض الجودة إلى 480p", "الجودة والحجم", {"vid"})(
    lambda f, p: _vid(f, p, [*H264, "-crf", "26", "-vf", "scale=-2:'min(480,ih)'", "-c:a", "aac", "-b:a", "96k"],
                      ".mp4", "480p", "جاري التحويل إلى 480p"))
action("vid_mute", "حذف الصوت من الفيديو", "الجودة والحجم", {"vid"})(
    lambda f, p: _vid(f, p, ["-an", "-c:v", "copy"], f.suffix.lower(), "بدون_صوت", "جاري حذف الصوت"))


@action("vid_pick", "اختيار لقطات من الفيديو…", "لقطات", {"vid"}, pick="frames")
def vid_pick(f, progress, answer):
    times = [float(x) for x in (answer or "").split(",") if x.strip()]
    if not times:
        raise RuntimeError("لم تختر أي لقطة")
    outs = []
    for i, t in enumerate(times):
        progress(i / len(times), "جاري حفظ اللقطات")
        dst = out_path(f, ".png", f"لقطة_{int(t) // 60:02d}-{int(t) % 60:02d}")
        run_ffmpeg(["-ss", f"{t:.3f}", "-i", str(f), "-frames:v", "1", str(dst)], 0, progress, "")
        if dst.exists():
            outs.append(dst)
    if not outs:
        raise RuntimeError("تعذّر حفظ اللقطات")
    return outs


def video_thumb(f: Path, t: float, dst: Path, width=480) -> Path:
    """لقطة صغيرة سريعة لعرضها في نافذة الاختيار."""
    subprocess.run([ffmpeg_exe(), "-hide_banner", "-y", "-ss", f"{t:.3f}", "-i", str(f), "-frames:v", "1",
                    "-vf", f"scale={width}:-2", "-q:v", "4", str(dst)], capture_output=True, creationflags=_NO_WINDOW)
    return dst


@action("vid_frames", "١٢ لقطة موزعة على الفيديو", "لقطات", {"vid"})
def vid_frames(f, progress):
    d = media_duration(f)
    folder = unique(f.with_name(f.stem + "_لقطات"))
    folder.mkdir()
    for i in range(12):
        progress(i / 12, "جاري أخذ اللقطات")
        t = d * (i + 0.5) / 12
        run_ffmpeg(["-ss", f"{t:.2f}", "-i", str(f), "-frames:v", "1", str(folder / f"لقطة_{i + 1:02d}.jpg")],
                   0, progress, "")
    return folder


# ---------------------------------------------------------------- الصوت
action("aud_to_mp3", "إلى MP3", "تحويل الصيغة", {"aud"}, same_ext=(".mp3",))(
    lambda f, p: _vid(f, p, ["-vn", "-c:a", "libmp3lame", "-q:a", "2"], ".mp3",
                      "محول" if f.suffix.lower() == ".mp3" else "", "جاري التحويل"))
action("aud_to_wav", "إلى WAV", "تحويل الصيغة", {"aud"}, same_ext=(".wav",))(
    lambda f, p: _vid(f, p, ["-vn", "-c:a", "pcm_s16le"], ".wav", "", "جاري التحويل"))
action("aud_to_m4a", "إلى M4A", "تحويل الصيغة", {"aud"}, same_ext=(".m4a",))(
    lambda f, p: _vid(f, p, ["-vn", "-c:a", "aac", "-b:a", "192k"], ".m4a", "", "جاري التحويل"))
action("aud_compress", "ضغط الصوت (حجم أقل)", "الجودة والحجم", {"aud"})(
    lambda f, p: _vid(f, p, ["-vn", "-c:a", "libmp3lame", "-b:a", "96k", "-ac", "1"], ".mp3", "مضغوط",
                      "جاري الضغط"))


# ---------------------------------------------------------------- أوفيس
def _find_soffice():
    for c in (shutil.which("soffice"), shutil.which("libreoffice"),
              r"C:\Program Files\LibreOffice\program\soffice.exe",
              r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
              "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if c and os.path.exists(c):
            return c
    return None


def _office_com(f: Path, dst: Path):
    import pythoncom
    import win32com.client as w
    pythoncom.CoInitialize()
    e = f.suffix.lower()
    try:
        if e in (".doc", ".docx", ".odt", ".rtf"):
            app = w.DispatchEx("Word.Application")
            app.Visible = False
            d = app.Documents.Open(str(f), ReadOnly=True)
            d.SaveAs2(str(dst), FileFormat=17)
            d.Close(False)
        elif e in (".xls", ".xlsx", ".ods"):
            app = w.DispatchEx("Excel.Application")
            app.Visible = False
            app.DisplayAlerts = False
            d = app.Workbooks.Open(str(f), ReadOnly=True)
            d.ExportAsFixedFormat(0, str(dst))
            d.Close(False)
        else:
            app = w.DispatchEx("PowerPoint.Application")
            d = app.Presentations.Open(str(f), ReadOnly=True, WithWindow=False)
            d.SaveAs(str(dst), 32)
            d.Close()
        app.Quit()
    finally:
        pythoncom.CoUninitialize()


_PPT_EXT = {".ppt", ".pptx", ".pps", ".ppsx", ".pptm", ".odp"}


def _powerpoint_mac(f: Path, dst: Path) -> bool:
    """على الماك: يصدّر العرض بـ PowerPoint نفسه إن وُجد، فتبقى الخطوط والتنسيق كما صممها صاحبها.
    يعمل داخل مجلد PowerPoint الخاص (لأنه تطبيق محمي) ولا يلمس أي عرض مفتوح غير نسخته."""
    app = Path("/Applications/Microsoft PowerPoint.app")
    if sys.platform != "darwin" or f.suffix.lower() not in _PPT_EXT or not app.exists():
        return False
    import uuid
    box = Path.home() / "Library/Containers/com.microsoft.Powerpoint/Data/tmp" / f"sigha_{uuid.uuid4().hex[:8]}"
    try:
        box.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    src, out = box / f"sigha_{uuid.uuid4().hex[:6]}{f.suffix.lower()}", box / "out.pdf"
    try:
        shutil.copy(f, src)
        esc = lambda x: str(x).replace("\\", "\\\\").replace('"', '\\"')
        script = f'''
set wasRunning to application "Microsoft PowerPoint" is running
with timeout of 900 seconds
  tell application "Microsoft PowerPoint"
    open POSIX file "{esc(src)}"
    set p to active presentation
    if name of p is not "{src.name}" then error "wrong presentation"
    save p in POSIX file "{esc(out)}" as save as PDF
    close p saving no
    if not wasRunning and (count of presentations) is 0 then quit
  end tell
end timeout'''
        subprocess.run(["osascript", "-e", script], capture_output=True, timeout=960)
        if out.exists() and out.stat().st_size > 0:
            shutil.move(str(out), dst)
            return True
        return False
    except Exception:
        return False
    finally:
        shutil.rmtree(box, ignore_errors=True)


def office_pdf(f: Path, dst: Path) -> Path:
    """يحول ملف أوفيس إلى PDF: بأوفيس نفسه (ويندوز، وPowerPoint على الماك)، وإلا LibreOffice."""
    if _powerpoint_mac(f, dst):
        return dst
    if sys.platform == "win32":
        try:
            _office_com(f.resolve(), dst.resolve())
            if dst.exists():
                return dst
        except Exception:
            pass
    so = _find_soffice()
    if not so:
        raise RuntimeError("يتطلب تحويل ملفات أوفيس وجود Microsoft Office أو LibreOffice على الجهاز")
    tmpdir = Path(tempfile.mkdtemp(prefix="sigha_"))
    try:
        subprocess.run([so, "--headless", "--convert-to", "pdf", "--outdir", str(tmpdir), str(f)],
                       capture_output=True, timeout=600, creationflags=_NO_WINDOW)
        made = next(tmpdir.glob("*.pdf"), None)
        if not made:
            raise RuntimeError("تعذّر تحويل الملف")
        shutil.move(str(made), dst)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return dst


@action("office_to_pdf", "إلى PDF", "تحويل الصيغة", {"office"})
def office_to_pdf(f, progress):
    progress(0.2, "جاري التحويل إلى PDF")
    return office_pdf(f, out_path(f, ".pdf"))


_PDF_CACHE = Path(tempfile.gettempdir()) / "sigha_cache"


def cached_pdf(f: Path) -> Path:
    """نسخة PDF من ملف الأوفيس، محفوظة مؤقتًا عشان نافذة الاختيار والتنفيذ ما يحولونه مرتين."""
    import hashlib
    st = f.stat()
    key = hashlib.md5(f"{f.resolve()}|{st.st_mtime}|{st.st_size}".encode()).hexdigest()
    _PDF_CACHE.mkdir(exist_ok=True)
    dst = _PDF_CACHE / f"{key}.pdf"
    if not dst.exists():
        tmp = _PDF_CACHE / f"{key}.part.pdf"
        office_pdf(f, tmp)
        tmp.replace(dst)
    return dst


def via_pdf(fn):
    """يشغّل أداة PDF على ملف أوفيس: يحوله لـ PDF مؤقت ثم ينقل النتائج جنب الملف الأصلي."""
    def wrapped(f, progress, *ans):
        tmp = Path(tempfile.mkdtemp(prefix="sigha_"))
        try:
            progress(0.05, "جاري قراءة الملف")
            pdf = tmp / (f.stem + ".pdf")
            shutil.copy(cached_pdf(f), pdf)
            r = fn(pdf, lambda v, m: progress(0.4 + 0.6 * v, m), *ans)
            outs = []
            for o in (r if isinstance(r, list) else [r]):
                o = Path(o)
                dst = unique(f.parent / o.name)
                shutil.move(str(o), dst)
                outs.append(dst)
            return outs
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return wrapped


# ---------------------------------------------------------------- الضغط
@action("zip", "ضغط في ملف ZIP", "ضغط وفك", {"any"}, each=False)
def make_zip(files, progress):
    base = files[0]
    dst = unique(base.with_name((base.stem if len(files) == 1 else base.parent.name or "ملفات") + ".zip"))
    all_items = []
    for f in files:
        if f.is_dir():
            all_items += [(p, p.relative_to(f.parent)) for p in f.rglob("*") if p.is_file()]
        else:
            all_items.append((f, Path(f.name)))
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for i, (p, arc) in enumerate(all_items):
            progress(i / max(len(all_items), 1), "جاري الضغط")
            z.write(p, arc.as_posix())
    return dst


@action("unzip", "فك الضغط", "ضغط وفك", {"zip"})
def unzip(f, progress):
    folder = unique(f.with_suffix(""))
    with zipfile.ZipFile(f) as z:
        names = z.infolist()
        for i, info in enumerate(names):
            progress(i / max(len(names), 1), "جاري فك الضغط")
            name = info.filename
            if not (info.flag_bits & 0x800):  # أسماء عربية من ويندوز بترميز قديم
                try:
                    name = name.encode("cp437").decode("cp1256" if sys.platform == "win32" else "utf-8")
                except Exception:
                    pass
            target = (folder / name).resolve()
            if not str(target).startswith(str(folder.resolve())):
                continue  # حماية من المسارات الخبيثة
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    return folder


# ---------------------------------------------------------------- إضافات
# ملفات أوفيس: كل أدوات PDF عن طريق نسخة PDF مؤقتة
action("office_png", "إلى صور PNG (كل صفحة أو شريحة)", "تحويل الصيغة", {"office"})(
    via_pdf(lambda f, p: _pdf_to_images(f, p, ".png")))
action("office_jpg", "إلى صور JPG (كل صفحة أو شريحة)", "تحويل الصيغة", {"office"})(
    via_pdf(lambda f, p: _pdf_to_images(f, p, ".jpg")))
action("office_txt", "استخراج النص", "تحويل الصيغة", {"office"})(via_pdf(lambda f, p: pdf_to_txt(f, p)))
action("office_shot", "لقطة للصفحة أو الشريحة الأولى", "لقطات", {"office"})(
    via_pdf(lambda f, p: _pdf_to_images(f, p, ".png", first_only=True, tag="لقطة")))
action("office_shot_n", "لقطات لصفحات أو شرائح تختارها…", "لقطات", {"office"},
       pick="pages")(lambda f, p, ans: via_pdf(_page_shot)(f, p, ans))
action("pdf_shot_n", "لقطات لصفحات تختارها…", "لقطات", {"pdf"}, pick="pages")(
    lambda f, p, ans: _page_shot(f, p, ans))
action("office_split", "فصل كل صفحة أو شريحة في PDF", "فصل ودمج", {"office"})(via_pdf(lambda f, p: pdf_split(f, p)))
action("office_extract", "اختيار صفحات أو شرائح وحفظها PDF…", "فصل ودمج", {"office"}, pick="pages")(via_pdf(lambda f, p, a: pdf_extract(f, p, a)))


def _page_shot(f, progress, answer):
    doc = _fitz().open(f)
    pages = parse_pages(answer or "1", doc.page_count)
    outs = []
    for i, n in enumerate(pages):
        progress(i / len(pages), "جاري حفظ اللقطات")
        pix = doc[n].get_pixmap(dpi=200, alpha=False)
        dst = out_path(f, ".png", f"صفحة_{n + 1}")
        pix.save(dst)
        outs.append(dst)
    return outs


OOXML = (".docx", ".pptx", ".xlsx")
MEDIA_DIRS = ("word/media/", "ppt/media/", "xl/media/")


@action("ooxml_compress", "ضغط الملف (تصغير الصور داخله)", "الجودة والحجم", {"office"}, only_ext=OOXML)
def ooxml_compress(f, progress):
    from PIL import Image
    import io
    dst = out_path(f, f.suffix.lower(), "مضغوط")
    with zipfile.ZipFile(f) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zout:
        items = zin.infolist()
        for i, it in enumerate(items):
            progress(i / len(items), "جاري تصغير الصور داخل الملف")
            data = zin.read(it.filename)
            ext = Path(it.filename).suffix.lower()
            if it.filename.startswith(MEDIA_DIRS) and ext in (".png", ".jpg", ".jpeg") and len(data) > 150_000:
                try:
                    im = Image.open(io.BytesIO(data))
                    im.load()
                    if max(im.size) > 1920:
                        im.thumbnail((1920, 1920), Image.LANCZOS)
                    buf = io.BytesIO()
                    if ext == ".png":
                        if im.mode in ("RGBA", "LA", "P"):
                            im.convert("RGBA").quantize(256, method=Image.Quantize.FASTOCTREE).save(buf, "PNG", optimize=True)
                        else:
                            im.convert("RGB").save(buf, "PNG", optimize=True)
                    else:
                        im.convert("RGB").save(buf, "JPEG", quality=75, optimize=True, progressive=True)
                    if buf.tell() < len(data):
                        data = buf.getvalue()
                except Exception:
                    pass
            zout.writestr(it, data, compress_type=zipfile.ZIP_DEFLATED)
    if dst.stat().st_size >= f.stat().st_size:
        dst.unlink()
        raise RuntimeError("الملف صغير أصلًا، ولا يمكن تصغيره أكثر")
    return dst


def _ooxml_images_to(f: Path, folder: Path, progress) -> list[Path]:
    outs = []
    with zipfile.ZipFile(f) as z:
        media = [n for n in z.namelist() if n.startswith(MEDIA_DIRS)
                 and Path(n).suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp")]
        for i, n in enumerate(media):
            progress(i / max(len(media), 1), "جاري استخراج الصور")
            folder.mkdir(parents=True, exist_ok=True)
            dst = folder / f"صورة_{i + 1:03d}{Path(n).suffix.lower()}"
            dst.write_bytes(z.read(n))
            outs.append(dst)
    return outs


def _pdf_images_to(f: Path, folder: Path, progress) -> list[Path]:
    doc = _fitz().open(f)
    seen, outs = set(), []
    for pi, pg in enumerate(doc):
        progress(pi / doc.page_count, "جاري استخراج الصور")
        for img in pg.get_images(full=True):
            if img[0] in seen:
                continue
            seen.add(img[0])
            try:
                info = doc.extract_image(img[0])
            except Exception:
                continue
            if not info or info.get("width", 0) < 40 or info.get("height", 0) < 40:
                continue
            folder.mkdir(parents=True, exist_ok=True)
            dst = folder / f"صورة_{len(outs) + 1:03d}.{info['ext']}"
            dst.write_bytes(info["image"])
            outs.append(dst)
    return outs


def images_inside(f: Path, folder: Path, progress=lambda v, m: None) -> list[Path]:
    """كل الصور داخل ملف PDF أو أوفيس، في مجلد مؤقت (لنافذة الاختيار)."""
    fn = _pdf_images_to if kind_of(f) == "pdf" else _ooxml_images_to
    return fn(f, folder, progress)


def _all_images(f, progress):
    folder = unique(f.with_name(f.stem + "_الصور"))
    if not images_inside(f, folder, progress):
        raise RuntimeError("لا توجد صور داخل الملف")
    return folder


action("ooxml_images", "استخراج كل الصور من الملف", "لقطات", {"office"}, only_ext=OOXML)(_all_images)
action("pdf_images", "استخراج كل الصور من الملف", "لقطات", {"pdf"})(_all_images)


@action("images_pick", "اختيار صور من داخل الملف…", "لقطات", {"pdf", "office"}, pick="images",
        only_ext=(".pdf",) + OOXML)
def images_pick(f, progress, answer):
    chosen = [Path(x) for x in (answer or "").split("|") if x]
    if not chosen:
        raise RuntimeError("لم تختر أي صورة")
    if len(chosen) == 1:
        dst = out_path(f, chosen[0].suffix, "صورة")
        shutil.copy(chosen[0], dst)
        return dst
    folder = unique(f.with_name(f.stem + "_الصور"))
    folder.mkdir()
    for i, c in enumerate(chosen):
        progress(i / len(chosen), "جاري حفظ الصور")
        shutil.copy(c, folder / f"صورة_{i + 1:03d}{c.suffix}")
    return folder


@action("pdf_rotate_pick", "تدوير صفحات تختارها…", "فصل ودمج", {"pdf"}, pick="pages")
def pdf_rotate_pick(f, progress, answer):
    doc = _fitz().open(f)
    for i in parse_pages(answer or "", doc.page_count):
        doc[i].set_rotation((doc[i].rotation + 90) % 360)
    dst = out_path(f, ".pdf", "مدور")
    doc.save(dst, garbage=3, deflate=True)
    return dst


@action("pdf_lock", "حماية بكلمة مرور…", "فصل ودمج", {"pdf"}, ask="اكتب كلمة المرور الجديدة للملف")
def pdf_lock(f, progress, answer):
    fz = _fitz()
    doc = fz.open(f)
    dst = out_path(f, ".pdf", "محمي")
    doc.save(dst, encryption=fz.PDF_ENCRYPT_AES_256, user_pw=answer, owner_pw=answer,
             permissions=fz.PDF_PERM_PRINT | fz.PDF_PERM_COPY | fz.PDF_PERM_ACCESSIBILITY)
    return dst


@action("pdf_unlock", "إزالة كلمة المرور…", "فصل ودمج", {"pdf"}, ask="اكتب كلمة المرور الحالية للملف")
def pdf_unlock(f, progress, answer):
    doc = _fitz().open(f)
    if doc.needs_pass and not doc.authenticate(answer or ""):
        raise RuntimeError("كلمة المرور غير صحيحة")
    dst = out_path(f, ".pdf", "بدون_حماية")
    doc.save(dst, garbage=3, deflate=True)
    return dst


def _parse_time(t: str) -> float:
    t = t.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")).strip()
    parts = [float(x) for x in t.split(":")]
    return sum(v * 60 ** i for i, v in enumerate(reversed(parts)))


def _trim(f, progress, answer, audio=False):
    a = (answer or "").replace("–", "-").replace("إلى", "-").replace(" ", "")
    if "-" not in a:
        raise RuntimeError("اكتب البداية والنهاية مثل: 0:10-0:25")
    s_, e_ = a.split("-", 1)
    start = _parse_time(s_) if s_ else 0.0
    end = _parse_time(e_) if e_ else media_duration(f)
    if end <= start:
        raise RuntimeError("النهاية لازم تكون بعد البداية")
    if audio:
        args = ["-vn", "-c:a", "libmp3lame", "-q:a", "2"]
        ext = ".mp3"
    else:
        args = [*H264, "-crf", "20", *AAC]
        ext = ".mp4"
    dst = out_path(f, ext, "مقطع")
    run_ffmpeg(["-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", str(f), *args, str(dst)], end - start,
               progress, "جاري القص")
    return dst


# ملاحظة: -to بعد -ss قبل -i يحسب من بداية الملف في ffmpeg الحديث
action("vid_trim", "قص جزء من الفيديو…", "فصل ودمج", {"vid"}, pick="range")(lambda f, p, a: _trim(f, p, a))
action("aud_trim", "قص جزء من الصوت…", "فصل ودمج", {"aud"},
       ask="من أي ثانية إلى أي ثانية؟\nمثال: 0:10-0:25")(lambda f, p, a: _trim(f, p, a, audio=True))
action("vid_rotate", "تدوير الفيديو ٩٠°", "الجودة والحجم", {"vid"})(
    lambda f, p: _vid(f, p, [*H264, "-crf", "20", "-vf", "transpose=1", *AAC], ".mp4", "مدور", "جاري التدوير"))


@action("img_rotate", "تدوير الصورة ٩٠°", "الجودة والحجم", {"img"})
def img_rotate(f, progress):
    from PIL import Image
    im = _open_image(f).transpose(Image.Transpose.ROTATE_270)
    ext = f.suffix.lower() if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else ".png"
    dst = out_path(f, ".jpg" if ext == ".jpeg" else ext, "مدور")
    if dst.suffix == ".jpg":
        im = im.convert("RGB")
        im.save(dst, quality=95)
    else:
        im.save(dst)
    return dst


@action("img_width", "تغيير العرض إلى رقم محدد…", "الجودة والحجم", {"img"}, ask="كم العرض المطلوب بالبكسل؟\nمثال: 1080")
def img_width(f, progress, answer):
    from PIL import Image
    w = int((answer or "").translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")).strip())
    if not 8 <= w <= 20000:
        raise RuntimeError("اكتب رقمًا بين 8 و20000")
    im = _open_image(f)
    im = im.resize((w, max(1, round(im.height * w / im.width))), Image.LANCZOS)
    ext = f.suffix.lower() if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") else ".png"
    dst = out_path(f, ".jpg" if ext == ".jpeg" else ext, f"{w}px")
    if dst.suffix == ".jpg":
        im.convert("RGB").save(dst, quality=92)
    else:
        im.save(dst)
    return dst


SLIDES = (".ppt", ".pptx", ".odp")


def label_for(a: Action, files: list[Path]) -> str:
    return adapt(a.label, files)


def adapt(t: str, files: list[Path]) -> str:
    """يكتب «شريحة» لعروض البوربوينت و«صفحة» لغيرها."""
    if all(f.suffix.lower() in SLIDES for f in files):
        return t.replace("للصفحة أو الشريحة", "للشريحة").replace("صفحة أو شريحة", "شريحة").replace("صفحات أو شرائح", "شرائح").replace("الصفحة أو الشريحة", "الشريحة").replace("الصفحات أو الشرائح", "الشرائح")
    return t.replace("للصفحة أو الشريحة", "للصفحة").replace("صفحة أو شريحة", "صفحة").replace("صفحات أو شرائح", "صفحات").replace("الصفحة أو الشريحة", "الصفحة").replace("الصفحات أو الشرائح", "الصفحات")


GROUP_ORDER = ["تحويل الصيغة", "تعديل", "لقطات", "الجودة والحجم", "فصل ودمج", "ضغط وفك"]


# ---------------------------------------------------------------- التعديل
@action("img_edit", "تغبيش وكتابة وملصقات…", "تعديل", {"img"}, pick="edit")
def img_edit(f, progress, answer):
    from . import edit
    progress(0.3, "جاري حفظ التعديلات")
    ext = ".jpg" if f.suffix.lower() in (".jpg", ".jpeg", ".heic", ".heif") else ".png"
    return edit.apply_edits(f, answer, out_path(f, ext, "معدل"))


@action("img_nobg", "إزالة الخلفية", "تعديل", {"img"})
def img_nobg(f, progress):
    from . import edit
    progress(0.02, "جاري التجهيز")
    im = edit.remove_background(_open_image(f), progress)
    dst = out_path(f, ".png", "بدون_خلفية")
    im.save(dst, "PNG", optimize=True)
    return dst


@action("vid_blur", "تغبيش جزء من الفيديو…", "تعديل", {"vid"}, pick="vblur")
def vid_blur(f, progress, answer):
    import json
    from . import edit
    regions = json.loads(answer)
    graph, last = edit.vblur_filter(regions)
    dst = out_path(f, ".mp4", "مغبش")
    run_ffmpeg(["-i", str(f), "-filter_complex", graph, "-map", last, "-map", "0:a?", *H264, "-crf", "19",
                *AAC, str(dst)], media_duration(f), progress, "جاري التغبيش")
    return dst
