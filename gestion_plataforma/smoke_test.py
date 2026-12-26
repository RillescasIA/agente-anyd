"""Smoke test rápido para Plataforma, Auth y Orquestador."""

import json
import py_compile
import urllib.error
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
TARGET_FILES = [
    Path(__file__).resolve().parent / "plat_cli.py",
    ROOT_DIR / "auth_manager.py",
    ROOT_DIR / "security_shield.py",
    ROOT_DIR / "run_staging.py",
    ROOT_DIR / "setup_staging_data.py",
]


def probe(path: str) -> str:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:8000{path}", timeout=3) as resp:
            return f"{path} -> HTTP {resp.status}"
    except urllib.error.HTTPError as err:
        return f"{path} -> HTTP {err.code}"
    except Exception as exc:
        return f"{path} -> local no reachable (opcional): {exc}"


def main() -> int:
    for path in TARGET_FILES:
        py_compile.compile(str(path), doraise=True)
    print(f"py_compile OK ({len(TARGET_FILES)} archivos)")

    orch = json.loads((ROOT_DIR / ".agents" / "orchestrator.json").read_text(encoding="utf-8"))
    assert len(orch["agents"]) == 7, f"Esperados 7 agentes, encontrados {len(orch['agents'])}"
    print(f"orchestrator.json OK ({len(orch['agents'])} agentes)")
    print(probe("/login"))
    print(probe("/static/anyd-lovable.css"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
