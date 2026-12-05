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

ANSWERS = {"pdf_extract": "1-2, 4", "pdf_delete": "2", "vid_pick": "1.5,5", "office_extract": "1-2",
           "office_shot_n": "1,2", "pdf_shot_n": "1,3", "pdf_lock": "1234", "vid_trim": "2-6.5", "vid_gif_range": "1-3", "pdf_rotate_pick": "1,3",
           "aud_trim": "1-4", "img_width": "800",
           "img_edit": '[{"t":"blur","r":[300,300,800,500]},{"t":"text","x":1500,"y":1700,"s":160,"c":"#FFFFFF","txt":"تجربة الكتابة"},'
                       '{"t":"sticker","x":2500,"y":500,"s":300,"e":"🔥"}]',
           "vid_blur": '[{"r":[0.1,0.1,0.4,0.4],"s":2,"e":5},{"r":[0.6,0.6,0.3,0.3],"s":0,"e":12}]'}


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
    # الكتابة على الصور تحتاج تطبيق Qt مثل ما يكون داخل الأداة
    from PySide6.QtWidgets import QApplication
    from . import app as A
    qa = QApplication.instance() or QApplication(sys.argv[:1])
    A.load_fonts(qa)
    out.mkdir(parents=True, exist_ok=True)
    S = out / "samples"
    shutil.rmtree(S, ignore_errors=True)
    S.mkdir()
    log = open(out / "progress.txt", "w", encoding="utf-8")

    class _Lines(list):
        def append(self, x):
            super().append(x)
            log.write(x + "\n")
            log.flush()
    lines, fails = _Lines(), 0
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
            ans = ANSWERS.get(a.id)
            if a.id == "images_pick":
                imgs = cv.images_inside(f, out / "tmp_imgs" / f.stem)
                if not imgs:
                    lines.append(f"SKIP {f.name:22} {a.id:16} no images")
                    continue
                ans = "|".join(str(x) for x in imgs[:2])
            t = time.time()
            try:
                outs = cv.run_action(a, [f], lambda v, m: None, ans)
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
    # اختبار: السحب أكثر من مرة متتالية (كان يتوقف بعد أول مرة)
    from PySide6.QtCore import QCoreApplication, QEvent
    ui = []
    for k in range(3):
        b.open_files([S / "صورة.jpg"])
        qa.processEvents()
        ok = b.panel is not None and b.panel.isVisible()
        ui.append(f"drop {k + 1}: {'OK' if ok else 'FAIL'}")
        b.panel.close()
        b.show_toast("تم ✓", S / "صورة.jpg", detail="x")
        b.toast.close()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        qa.processEvents()
    (out / "ui.txt").write_text("\n".join(ui), encoding="utf-8")
    from . import pickers
    pp = pickers.PagePicker(S / "ملف.pdf", "اختيار صفحات وحفظها في ملف", "حفظ المحدد")
    pp.show()
    for _ in range(20):
        qa.processEvents()
    pp.grid.item(0).setSelected(True)
    pp.grid.item(2).setSelected(True)
    qa.processEvents()
    pp.grab().save(str(out / "6_pages.png"))
    pp.close()
    fp = pickers.FramePicker(S / "فيديو.mov", "اختيار لقطات من الفيديو")
    fp.show()
    import time as _t
    end = _t.time() + 25
    while _t.time() < end and fp.grid.item(fp.N - 1).icon().pixmap(10, 10).toImage().pixelColor(5, 5).name() == "#f1f5f9":
        qa.processEvents()
        _t.sleep(0.05)
    fp.slider.setValue(52)
    for _ in range(40):
        qa.processEvents()
        _t.sleep(0.05)
    fp.add_current()
    fp.grid.item(5).setSelected(True)
    qa.processEvents()
    fp.grab().save(str(out / "7_frames.png"))
    fp.done(0)
    rp = pickers.FramePicker(S / "فيديو.mov", "قص جزء من الفيديو", mode="range")
    rp.show()
    rp.slider.setValue(20)
    rp.set_edge("start")
    rp.slider.setValue(75)
    rp.set_edge("end")
    for _ in range(40):
        qa.processEvents()
        _t.sleep(0.05)
    rp.grab().save(str(out / "8_range.png"))
    rp.done(0)
    imgs = cv.images_inside(S / "عرض تجريبي.pptx", out / "tmp_shot_imgs") if (S / "عرض تجريبي.pptx").exists() else []
    if imgs:
        ip = pickers.ImagePicker(imgs, "اختيار صور من داخل الملف")
        ip.show()
        ip.grid.item(0).setSelected(True)
        qa.processEvents()
        ip.grab().save(str(out / "9_images.png"))
        ip.close()
    t = A.Toast("تم ✓", "فيديو_مضغوط.mp4\n45.2 م.ب ← 8.1 م.ب  (توفير 82٪)", S / "صورة.jpg")
    t.show()
    qa.processEvents()
    t.grab().save(str(out / "3_toast.png"))
    u = A.UpdateCard({"version": "1.2.0", "notes": "• تحويل الصور أسرع\n• إصلاح مشكلة في ضغط الفيديو",
                      "setup_url": "x"}, lambda i: None)
    u.show()
    qa.processEvents()
    u.grab().save(str(out / "5_update.png"))
    ed = pickers.ImageEditor(S / "صورة.jpg", "تغبيش وكتابة وملصقات")
    ed.show()
    for op in __import__("json").loads(ANSWERS["img_edit"]):
        ed.add(op)
    ed.set_mode("sticker")
    qa.processEvents()
    ed.grab().save(str(out / "11_editor.png"))
    ed.close()
    vb = pickers.VideoBlurPicker(S / "فيديو.mov", "تغبيش جزء من الفيديو")
    vb.show()
    vb.slider.setValue(30)
    for _ in range(40):
        qa.processEvents()
        _t.sleep(0.05)
    vb.prev.cur = (0.1, 0.15, 0.35, 0.4)
    vb.set_edge("start")
    vb.add_region()
    vb.prev.cur = (0.55, 0.55, 0.3, 0.3)
    vb.changed()
    qa.processEvents()
    vb.grab().save(str(out / "12_vblur.png"))
    vb.done(0)
    ab = A.AboutDialog()
    ab.show()
    qa.processEvents()
    ab.grab().save(str(out / "10_about.png"))
    w = A.WelcomeDialog(st)
    w.show()
    qa.processEvents()
    w.grab().save(str(out / "4_welcome.png"))
    return 0 if all("OK" in x for x in ui) else 1
