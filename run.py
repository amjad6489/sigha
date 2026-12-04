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
    from sigha.app import main
    sys.exit(main())
