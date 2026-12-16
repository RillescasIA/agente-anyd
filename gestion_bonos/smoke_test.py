"""Smoke test rápido para el subproyecto Gestión de Bonos."""

import py_compile
import sys
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

TARGET_FILES = [
    ROOT_DIR / "gestion_bonos" / "__init__.py",
    ROOT_DIR / "gestion_bonos" / "bono_cli.py",
    ROOT_DIR / "bono_sync_engine.py",
    ROOT_DIR / "excel_manager.py",
    ROOT_DIR / "sync_reservio_feed.py",
    ROOT_DIR / "email_order_scanner.py",
    ROOT_DIR / "main.py",
]


def main() -> int:
    for path in TARGET_FILES:
        py_compile.compile(str(path), doraise=True)
    print(f"py_compile OK ({len(TARGET_FILES)} archivos)")

    import excel_manager

    assert excel_manager.EXCEL_READ_ONLY is True, "Se esperaba EXCEL_READ_ONLY=True"
    print("EXCEL_READ_ONLY=True OK")

    try:
        with urllib.request.urlopen("http://localhost:8080/api/bonos/activos-recientes", timeout=3) as resp:
            print(f"API /api/bonos/activos-recientes -> HTTP {resp.status}")
    except Exception as exc:
        print(f"API local no reachable (opcional): {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
