"""CLI ligero para verificación de plataforma, assets y orquestador."""

import json
import re
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def main() -> int:
    orch_path = ROOT_DIR / ".agents" / "orchestrator.json"
    orch = json.loads(orch_path.read_text(encoding="utf-8"))
    css_ver = orch["shared_truth"]["css_version"]
    assets = [
        ROOT_DIR / "static" / "anyd-lovable.css",
        ROOT_DIR / "templates" / "_lovable_nav.html",
        ROOT_DIR / "DESIGN_SYSTEM.md",
        ROOT_DIR / "AGENTS.md",
    ]
    missing = [str(p.name) for p in assets if not p.exists()]
    print(f"Orquestador v{orch['version']} | agentes: {len(orch['agents'])} | CSS esperado: {css_ver}")
    print(f"Assets faltantes: {missing if missing else 'ninguno'}")
    for html in sorted((ROOT_DIR / "templates").glob("*.html")):
        if html.name.startswith("_") or html.name in ("anamnesis.html", "informe_evolutivo.html"):
            continue
        m = re.search(r"anyd-lovable\.css\?v=([^\"]+)", html.read_text(encoding="utf-8"))
        tag = m.group(1) if m else "NO-LINK"
        print(f"  {html.name}: {tag}")
    return 1 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
