# Subproyecto: UI, Design System y Plataforma (Agente 7 — Agente ANyD)

Ver orquestador raíz: [`../AGENTS.md`](../AGENTS.md) y [`../.agents/orchestrator.json`](../.agents/orchestrator.json).

## Regla de ahorro de tokens (OBLIGATORIA)
Leer **únicamente** los archivos y rangos listados abajo.

## Propiedad
- **Sistema visual WHOOP × ANyD 2026:** dueño exclusivo de `static/anyd-lovable.css`, `templates/_lovable_nav.html`, `DESIGN_SYSTEM.md`.
- **Seguridad y acceso:** `auth_manager.py`, `security_shield.py`, `templates/login.html` (incluye favicon SVG para evitar 404 en `/favicon.ico`).
- **Staging local:** `run_staging.py`, `setup_staging_data.py`.
- **Regresión UI:** Playwright desktop `1440×900` (claro/oscuro) + móvil `390×844`, `scrollWidth <= clientWidth`, 0 errores JS/HTTP.

## Mapa exacto de archivos
- `gestion_plataforma/plat_cli.py` — CLI ligero (`status`: verifica assets, versión CSS y `orchestrator.json`).
- `gestion_plataforma/smoke_test.py` — `py_compile`, valida JSON y probes `/login` y CSS.
- `../auth_manager.py`, `../security_shield.py`, `../run_staging.py`, `../setup_staging_data.py`.
- `../templates/login.html`, `../templates/_lovable_nav.html`, `../static/anyd-lovable.css`, `../DESIGN_SYSTEM.md`.
- `../main.py` — bloques: `530–670`, `3613–3674`.
