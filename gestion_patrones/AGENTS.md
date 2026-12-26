# Subproyecto: Patrones Nutricionales y PDF (Agente 4 — Agente ANyD)

Ver orquestador raíz: [`../AGENTS.md`](../AGENTS.md) y [`../.agents/orchestrator.json`](../.agents/orchestrator.json).

## Regla de ahorro de tokens (OBLIGATORIA)
`templates/dietas.html` (~5.980 líneas) y `diet_manager.py` NO se leen completos: usar `Select-String` y rangos exactos.

## Propiedad y directrices clínicas obligatorias
- **Tablas SQLite (escritura exclusiva):** `diet_foods`, `diet_recipes`, `diet_plans`.
- **Contratos de entrada (solo lectura):** `/api/diet/latest-tanita/{client}` (`gestion_tanita`) y `/api/diet/athlete-auto-parameters` (`gestion_clinica`).
- **Criterios nutricionales ANyD:** Cunningham/Mifflin, periodización ACSM/IOC, proteínas ISSN, suplementación AIS Grupo A, ≥4 tomas semanales de legumbres, <7–8 % VCT grasas saturadas, 0 % ultraprocesados, cereales 100 % integrales (salvo peri-entreno).
- **PDF para deportista/paciente (INVIOLABLE):** cero desglose de `kcal`/macros/micronutrientes/porcentajes, cero fórmulas ni referencias internas; incluir siempre las 2 hojas iniciales ANyD (Pág. 2 *Guía Inicial* y Pág. 3 *Hidratación/Hábitos/Suplementación*) antes de Pág. 4–10 menús, Pág. 11 planning apaisado y Pág. 12 lista de la compra.

## Mapa exacto de archivos
- `gestion_patrones/patrones_cli.py` — CLI ligero (`status`).
- `gestion_patrones/smoke_test.py` — `py_compile` + probe `/patrones-nutricionales`.
- `../diet_manager.py`, `../dossier_pdf_generator.py`, `../dietowin_scanner.py`, `../training_parser.py`, `../auto_dietowin_crawler.py`.
- `../templates/dietas.html` (WHOOP × ANyD `?v=20261224-w3`).
- `../main.py` — bloque único: `4738–5254`.
