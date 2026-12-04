import sys
from pathlib import Path

if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] in ("--selftest", "--shots"):
        from sigha import selftest
        out = Path(sys.argv[2])
        office = Path(sys.argv[3]) if len(sys.argv) > 3 else None
        if sys.argv[1] == "--selftest":
            sys.exit(selftest.run(out, office))
        sys.exit(selftest.shots(out))
    if len(sys.argv) >= 3 and sys.argv[1] == "--netcheck":
        # يتأكد إن فحص التحديث يتصل بـ GitHub حتى لو ما فيه شهادات بالنظام
        from sigha import updater
        updater.__version__ = "0.0.1"
        try:
            info = updater.latest()
            msg = f"OK latest={info and info['version']}"
        except Exception as e:
            import urllib.error
            # رد من الخادم (مثل تجاوز حد الطلبات على أجهزة البناء) يعني الاتصال الآمن نجح
            msg = f"OK reached server ({e.code})" if isinstance(e, urllib.error.HTTPError) else f"FAIL {e!r}"
        Path(sys.argv[2]).write_text(msg, encoding="utf-8")
        print(msg)
        sys.exit(0 if msg.startswith("OK") else 1)
    from sigha.app import main
    sys.exit(main())
