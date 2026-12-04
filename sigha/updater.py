"""فحص التحديثات: يقرأ رقم آخر إصدار من GitHub (بدون إرسال أي بيانات عن المستخدم)،
ويحمّل النسخة الجديدة ويثبّتها ثم يعيد فتح الأداة: على ويندوز بالمثبّت الصامت، وعلى الماك باستبدال التطبيق."""
from __future__ import annotations

import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from . import __version__  # noqa: يُستبدل في --netcheck

API = "https://api.github.com/repos/amjad6489/sigha/releases/latest"
PAGE = "https://amjad6489.github.io/sigha/"
SETUP_NAME = "Sigha-Setup.exe"
MAC_NAME = "Sigha-mac.zip"
UA = {"User-Agent": "Sigha-updater", "Accept": "application/vnd.github+json"}


def _ctx():
    """شهادات الأمان: نسخة الماك المجمّعة ما تلقى شهادات النظام، فنستخدم حزمة certifi."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _open(req, timeout):
    return urllib.request.urlopen(req, timeout=timeout, context=_ctx())


def vtuple(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def latest() -> dict | None:
    """يرجع {'version','notes','setup_url'} إذا فيه إصدار أحدث من الحالي، وإلا None."""
    req = urllib.request.Request(API, headers=UA)
    data = json.load(_open(req, 10))
    ver = data.get("tag_name", "").lstrip("v")
    if vtuple(ver) <= vtuple(__version__):
        return None
    want = MAC_NAME if sys.platform == "darwin" else SETUP_NAME
    setup = next((a["browser_download_url"] for a in data.get("assets", []) if a["name"] == want), None)
    return {"version": ver, "notes": clean_notes(data.get("body") or ""), "setup_url": setup}


def clean_notes(md: str) -> str:
    lines = []
    for ln in md.splitlines():
        ln = re.sub(r"[*_`#>]", "", ln).strip()
        if ln:
            lines.append("• " + ln.lstrip("-• ").strip() if ln.startswith(("-", "•")) else ln)
    return "\n".join(lines[:8])


def mac_app() -> Path | None:
    """مسار Sigha.app الذي يعمل الآن (في النسخة المجمّعة على الماك)."""
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    for p in Path(sys.executable).resolve().parents:
        if p.suffix == ".app":
            return p
    return None


def can_self_install() -> bool:
    if sys.platform == "win32":
        return getattr(sys, "frozen", False)
    return mac_app() is not None


def download(url: str, progress) -> Path:
    """يحمّل التحديث. على الماك يفك الملف أيضًا ويرجع مسار التطبيق الجديد، عشان أي خطأ يظهر قبل إغلاق الأداة."""
    dst = Path(tempfile.gettempdir()) / (MAC_NAME if sys.platform == "darwin" else SETUP_NAME)
    req = urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"]})
    with _open(req, 30) as r, open(dst, "wb") as out:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while chunk := r.read(1 << 16):
            out.write(chunk)
            got += len(chunk)
            if total:
                progress(got / total, "جاري تحميل التحديث")
    if total and got < total:
        raise RuntimeError("انقطع تحميل التحديث، حاول مرة أخرى")
    if sys.platform == "darwin":
        progress(1.0, "جاري تجهيز التحديث")
        box = Path(tempfile.mkdtemp(prefix="sigha_update_"))
        subprocess.run(["ditto", "-x", "-k", str(dst), str(box)], check=True, capture_output=True)
        new = box / "Sigha.app"
        if not (new / "Contents/MacOS/Sigha").exists():
            raise RuntimeError("ملف التحديث غير سليم، حاول مرة أخرى")
        dst.unlink(missing_ok=True)
        return new
    return dst


def mac_target(app: Path) -> Path:
    """وين نركّب النسخة الجديدة: مكان القديمة، إلا إذا كانت تعمل من مكان مؤقت أو غير قابل للكتابة."""
    if "AppTranslocation" in str(app) or not os.access(app.parent, os.W_OK):
        return Path("/Applications/Sigha.app")
    return app


def swap_mac(new: Path, target: Path, pid: int):
    """بعد ما تقفل الأداة: ينقل القديمة جانبًا، يركّب الجديدة، ويرجع القديمة إذا فشل، ثم يفتحها."""
    old = new.parent / "old.app"
    sh = f'''
while kill -0 {pid} 2>/dev/null; do sleep 0.3; done
if [ -e "{target}" ]; then mv "{target}" "{old}" || exit 1; fi
if ditto "{new}" "{target}"; then
  xattr -dr com.apple.quarantine "{target}" 2>/dev/null
  rm -rf "{old}"
else
  rm -rf "{target}"; [ -e "{old}" ] && mv "{old}" "{target}"
fi
open "{target}"
rm -rf "{new}"
'''
    subprocess.Popen(["/bin/sh", "-c", sh], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_installer(setup: Path):
    """يشغّل المثبّت بصمت بعد ثانيتين (لين تقفل الأداة)، والمثبّت يعيد فتحها. على الماك يستبدل التطبيق."""
    if sys.platform == "darwin":
        swap_mac(setup, mac_target(mac_app()), os.getpid())
        return
    cmd = f'ping -n 3 127.0.0.1 >nul & "{setup}" /SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS'
    subprocess.Popen(["cmd", "/c", cmd], creationflags=0x08000000 | 0x00000008)  # بدون نافذة + منفصل
