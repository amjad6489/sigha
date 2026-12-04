"""فحص التحديثات: يقرأ رقم آخر إصدار من GitHub (بدون إرسال أي بيانات عن المستخدم)،
وعلى ويندوز يحمّل ملف التثبيت الجديد ويثبّته بصمت ثم يعيد فتح الأداة."""
from __future__ import annotations

import json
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
    setup = next((a["browser_download_url"] for a in data.get("assets", []) if a["name"] == SETUP_NAME), None)
    return {"version": ver, "notes": clean_notes(data.get("body") or ""), "setup_url": setup}


def clean_notes(md: str) -> str:
    lines = []
    for ln in md.splitlines():
        ln = re.sub(r"[*_`#>]", "", ln).strip()
        if ln:
            lines.append("• " + ln.lstrip("-• ").strip() if ln.startswith(("-", "•")) else ln)
    return "\n".join(lines[:8])


def can_self_install() -> bool:
    return sys.platform == "win32" and getattr(sys, "frozen", False)


def download(url: str, progress) -> Path:
    dst = Path(tempfile.gettempdir()) / SETUP_NAME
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
    return dst


def run_installer(setup: Path):
    """يشغّل المثبّت بصمت بعد ثانيتين (لين تقفل الأداة)، والمثبّت يعيد فتحها."""
    cmd = f'ping -n 3 127.0.0.1 >nul & "{setup}" /SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS'
    subprocess.Popen(["cmd", "/c", cmd], creationflags=0x08000000 | 0x00000008)  # بدون نافذة + منفصل
