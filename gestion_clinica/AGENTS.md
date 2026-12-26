# Subproyecto: Clínica 360° (Agente 3 — Agente ANyD)

Ver orquestador raíz: [`../AGENTS.md`](../AGENTS.md) y [`../.agents/orchestrator.json`](../.agents/orchestrator.json).

## Regla de ahorro de tokens (OBLIGATORIA)
Leer **únicamente** los archivos y rangos listados abajo. Usar `clinica_cli.py` para búsquedas rápidas de deportistas.

## Propiedad y protección
- **Tablas SQLite (escritura exclusiva):** `clients`, `athlete_profiles`, `clinical_notes`, `lab_tests`, `rgpd_consents`.
- **Lectura permitida:** `tanita_measurements` (propiedad de `gestion_tanita`), `appointments` (vía API/resumen).
- **Plantillas protegidas (NO modificar UI):** `templates/anamnesis.html`, `templates/informe_evolutivo.html`.
- **Terminología:** usar siempre **deportistas** (nunca "clientes").

## Mapa exacto de archivos
- `gestion_clinica/clinica_cli.py` — CLI ligero (`status`, `search <texto>`).
- `gestion_clinica/smoke_test.py` — `py_compile` + probe `/consulta`.
- `../clinical_manager.py`, `../consultation_manager.py`, `../crm_manager.py`, `../drive_manager.py`.
- `../templates/consulta.html`, `../templates/nuevo_paciente.html`, `../templates/evolutivo.html` (WHOOP × ANyD `?v=20261224-w3`).
- `../main.py` — bloques: `1528–1780`, `3819–3899`, `4114–4134`, `4464–4737`, `5255–5361`.
