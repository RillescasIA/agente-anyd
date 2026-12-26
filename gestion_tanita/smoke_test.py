"""Smoke test rápido para el subproyecto Tanita MC-580."""

import py_compile
import urllib.error
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TARGET_FILES = [
    Path(__file__).resolve().parent / "tanita_cli.py",
    ROOT_DIR / "tanita_receiver.py",
    ROOT_DIR / "tanita_bridge.py",
]


def probe(path: str) -> str:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:8000{path}", timeout=3) as resp:
            return f"{path} -> HTTP {resp.status}"
    except urllib.error.HTTPError as err:
        return f"{path} -> HTTP {err.code}" + (" (auth OK)" if err.code in (303, 401) else "")
    except Exception as exc:
        return f"{path} -> local no reachable (opcional): {exc}"


def main() -> int:
    for path in TARGET_FILES:
        py_compile.compile(str(path), doraise=True)
    print(f"py_compile OK ({len(TARGET_FILES)} archivos)")
    print(probe("/tanita"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
