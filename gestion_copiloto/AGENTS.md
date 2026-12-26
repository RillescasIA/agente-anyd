# Subproyecto: Copiloto IA y Analítica (Agente 6 — Agente ANyD)

Ver orquestador raíz: [`../AGENTS.md`](../AGENTS.md) y [`../.agents/orchestrator.json`](../.agents/orchestrator.json).

## Regla de ahorro de tokens (OBLIGATORIA)
Leer **únicamente** los archivos y rangos listados abajo.

## Propiedad y contrato
- **Acceso SQLite:** **strictly read-only** sobre todas las tablas (cero mutaciones sin confirmación explícita).
- **Rol:** resumen ejecutivo diario (`/`), asistente conversacional (`/agente`) y analítica operativa.

## Mapa exacto de archivos
- `gestion_copiloto/copiloto_cli.py` — CLI ligero (`status`: citas hoy + bonos en alerta).
- `gestion_copiloto/smoke_test.py` — `py_compile` + probes `/` y `/agente`.
- `../ai_copilot.py`, `../sports_assistant.py`, `../clinical_skills.py`, `../crm_analytics_agent.py`, `../analytics_manager.py`.
- `../templates/index.html`, `../templates/agente.html` (WHOOP × ANyD `?v=20261224-w3`).
- `../main.py` — bloques: `489–529`, `3763–3791`, `4135–4272`.
