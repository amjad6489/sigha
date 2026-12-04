"""اختبار ذاتي: يجرّب كل عملية على ملفات تجريبية ويكتب تقريرًا، ويصوّر نوافذ الأداة.
يُستخدم في GitHub Actions لاختبار نسخة الويندوز بعد بنائها: Sigha.exe --selftest <مجلد>"""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

from . import converters as cv

ANSWERS = {"pdf_extract": "1-2, 4", "pdf_delete": "2", "vid_shot_at": "0:05", "office_extract": "1-2",
           "office_shot_n": "2", "pdf_shot_n": "3", "pdf_lock": "1234", "vid_trim": "0:02-0:06",
           "aud_trim": "1-4", "img_width": "800"}


def make_samples(S: Path, office_dir: Path | None):
    from PIL import Image, ImageDraw
    import pymupdf
    im = Image.new("RGBA", (3000, 2000), (0, 0, 0, 0))
    ImageDraw.Draw(im).rectangle((200, 200, 2800, 1800), fill=(30, 120, 200, 255))
    im.save(S / "شفاف.png")
    im.convert("RGB").save(S / "صورة.jpg", quality=98)
    doc = pymupdf.open()
    for i in range(5):
        pg = doc.new_page()
        pg.insert_text((72, 72), f"Page {i + 1}", fontsize=40)
        pg.insert_image(pymupdf.Rect(72, 120, 500, 500), filename=str(S / "صورة.jpg"))
    doc.save(S / "ملف.pdf")
    ff = cv.ffmpeg_exe()
    nw = cv._NO_WINDOW
    subprocess.run([ff, "-y", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=12", "-f", "lavfi",
                    "-i", "sine=frequency=440:duration=12", "-c:v", "libx264", "-crf", "16", "-c:a", "aac",
                    "-shortest", str(S / "فيديو.mov")], capture_output=True, creationflags=nw)
    subprocess.run([ff, "-y", "-f", "lavfi", "-i", "sine=frequency=300:duration=8", str(S / "صوت.wav")],
                   capture_output=True, creationflags=nw)
    if office_dir and office_dir.exists():
        for f in office_dir.iterdir():
            if f.suffix.lower() in cv.OFFICE:
                shutil.copy(f, S / f.name)


def run(out: Path, office_dir: Path | None = None) -> int:
    out.mkdir(parents=True, exist_ok=True)
    S = out / "samples"
    shutil.rmtree(S, ignore_errors=True)
    S.mkdir()
    lines, fails = [], 0
    try:
        make_samples(S, office_dir)
    except Exception:
        (out / "report.txt").write_text("samples failed\n" + traceback.format_exc(), encoding="utf-8")
        return 1
    have_office = bool(cv._find_soffice()) or sys.platform == "win32"
    base = sorted(p for p in S.iterdir() if p.is_file())
    for f in base:
        for a in cv.actions_for([f]):
            if a.id in ("unzip",):
                continue
            t = time.time()
            try:
                outs = cv.run_action(a, [f], lambda v, m: None, ANSWERS.get(a.id))
                ok = all(Path(o).exists() and (Path(o).is_dir() or Path(o).stat().st_size > 0) for o in outs)
                lines.append(f"{'OK ' if ok else 'BAD'} {f.name:22} {a.id:16} {time.time() - t:5.1f}s "
                             f"{[Path(o).name for o in outs]}")
                fails += not ok
            except Exception as e:
                expected = (a.id == "pdf_compress" and "مضغوط مسبقًا" in str(e)) or \
                           (f.suffix == ".xlsx" and a.id in ("office_shot_n", "ooxml_compress", "ooxml_images")) or \
                           (cv.kind_of(f) == "office" and not have_office)
                lines.append(f"{'SKIP' if expected else 'ERR'} {f.name:22} {a.id:16} {e}")
                fails += not expected
    # الدمج والضغط والفك على عدة ملفات
    for aid, names in (("pdf_merge", ["ملف.pdf", "صورة.jpg"]), ("zip", ["صورة.jpg", "ملف.pdf"])):
        a = next(x for x in cv.ACTIONS if x.id == aid)
        try:
            outs = cv.run_action(a, [S / n for n in names], lambda v, m: None)
            lines.append(f"OK  multi {aid:16} {[Path(o).name for o in outs]}")
            if aid == "zip":
                u = next(x for x in cv.ACTIONS if x.id == "unzip")
                o2 = cv.run_action(u, [Path(outs[0])], lambda v, m: None)
                lines.append(f"OK  multi unzip            {[Path(o).name for o in o2]}")
        except Exception as e:
            lines.append(f"ERR multi {aid:16} {e}")
            fails += 1
    lines.append(f"\nFAILS: {fails}")
    (out / "report.txt").write_text("\n".join(lines), encoding="utf-8")
    return 1 if fails else 0


def shots(out: Path) -> int:
    """يصوّر الأيقونة العائمة والقوائم والنوافذ كما تظهر على هذا النظام."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    from . import app as A
    qa = QApplication.instance() or QApplication(sys.argv[:1])
    A.load_fonts(qa)
    out.mkdir(parents=True, exist_ok=True)
    S = out / "samples"
    st = QSettings(str(out / "t.ini"), QSettings.IniFormat)
    b = A.Bubble(st)
    b.show()
    qa.processEvents()
    b.grab().save(str(out / "1_bubble.png"))
    for i, name in enumerate(["ملف.pdf", "فيديو.mov", "صورة.jpg", "عرض تجريبي.pptx"]):
        if (S / name).exists():
            p = A.ActionPanel(b, [S / name])
            p.show()
            qa.processEvents()
            p.grab().save(str(out / f"2_panel_{i}.png"))
            p.close()
    t = A.Toast("تم ✓", "فيديو_مضغوط.mp4\n45.2 م.ب ← 8.1 م.ب  (توفير 82٪)", S / "صورة.jpg")
    t.show()
    qa.processEvents()
    t.grab().save(str(out / "3_toast.png"))
    u = A.UpdateCard({"version": "1.2.0", "notes": "• تحويل الصور أسرع\n• إصلاح مشكلة في ضغط الفيديو",
                      "setup_url": "x"}, lambda i: None)
    u.show()
    qa.processEvents()
    u.grab().save(str(out / "5_update.png"))
    w = A.WelcomeDialog(st)
    w.show()
    qa.processEvents()
    w.grab().save(str(out / "4_welcome.png"))
    return 0
