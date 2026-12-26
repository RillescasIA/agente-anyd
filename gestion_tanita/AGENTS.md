# Subproyecto: Tanita MC-580 (Agente 5 — Agente ANyD)

Ver orquestador raíz: [`../AGENTS.md`](../AGENTS.md) y [`../.agents/orchestrator.json`](../.agents/orchestrator.json).

## Regla de ahorro de tokens (OBLIGATORIA)
Leer **únicamente** los archivos y rangos listados abajo.

## Propiedad y contratos
- **Tabla SQLite (escritura exclusiva):** `tanita_measurements`.
- **Hardware:** conexión serie COM USB (9600 baudios) o carga CSV de tarjeta SD; en local/pruebas usar `POST /api/tanita/simulate`.
- **Cálculo único:** FFM y BMR Cunningham (`500 + 22 * FFM`) se calculan en `tanita_receiver.py` y se consumen en solo lectura desde `gestion_clinica` y `gestion_patrones`.

## Mapa exacto de archivos
- `gestion_tanita/tanita_cli.py` — CLI ligero (`status`: total + últimas 5 mediciones).
- `gestion_tanita/smoke_test.py` — `py_compile` + probe `/tanita`.
- `../tanita_receiver.py`, `../tanita_bridge.py`.
- `../templates/tanita.html` (WHOOP × ANyD `?v=20261224-w3`).
- `../main.py` — bloque único: `3900–4113`.
