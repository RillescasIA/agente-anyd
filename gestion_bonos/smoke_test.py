"""Smoke test rápido para el subproyecto Gestión de Bonos."""

import py_compile
import sys
import urllib.error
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
    ROOT_DIR / "email_order_scanner.py",
    ROOT_DIR / "main.py",
]


def probe(path: str) -> str:
    for base in ("http://127.0.0.1:8000", "http://127.0.0.1:8080"):
        try:
            with urllib.request.urlopen(f"{base}{path}", timeout=3) as resp:
                return f"{base}{path} -> HTTP {resp.status}"
        except urllib.error.HTTPError as err:
            if err.code in (303, 401):
                return f"{base}{path} -> HTTP {err.code} (auth OK)"
            return f"{base}{path} -> HTTP {err.code}"
        except Exception:
            continue
    return f"{path} -> local no reachable (opcional)"


def main() -> int:
    for path in TARGET_FILES:
        py_compile.compile(str(path), doraise=True)
    print(f"py_compile OK ({len(TARGET_FILES)} archivos)")

    import excel_manager

    assert excel_manager.EXCEL_READ_ONLY is True, "Se esperaba EXCEL_READ_ONLY=True"
    print("EXCEL_READ_ONLY=True OK")
    print(probe("/api/bonos/activos-recientes"))
    print(probe("/bonos"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
