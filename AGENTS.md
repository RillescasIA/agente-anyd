# Orquestador Multi-Agente — Agente ANyD

Guia raiz de enrutamiento para **Agente ANyD** (`G:\Mi unidad\1.- IA\IA Gemini\Agente anyd`, SQLite `anyd_booking.db`, 20 tablas, 163 rutas en `main.py`). Registro legible por maquina: [`.agents/orchestrator.json`](.agents/orchestrator.json).

## Regla de ahorro extremo de tokens (OBLIGATORIA)
1. Clasificar cada peticion en **1 solo dominio** antes de abrir archivos.
2. Leer **unicamente** `gestion_<dominio>/AGENTS.md` y los archivos/rangos listados en ese dominio.
3. Usar `gestion_<dominio>/<cli>.py status` en lugar de explorar `main.py` o `anyd_booking.db` manualmente.
4. Prohibido cargar plantillas monoliticas completas (`admin.html`, `dietas.html`, `bonos.html`, `nuevo_paciente.html`): usar `Select-String` / rangos exactos.
5. Maximo **1 dominio por turno**. Cambios multi-dominio se ejecutan secuencialmente respetando contratos de frontera.

## Enrutamiento a los 7 Agentes de Dominio

| Dominio | Carpeta | Guia | CLI | Smoke | Tablas (escritura exclusiva) | Templates |
|---|---|---|---|---|---|---|
| **Bonos y Finanzas** | `gestion_bonos/` | `gestion_bonos/AGENTS.md` | `bono_cli.py` | `smoke_test.py` | `bonos`, `bono_beneficiaries`, `imap_processed_orders`, `order_notifications`, `finance_movements`, `nutri_rates`, `room_rental_settings` | `bonos.html` |
| **Reservas y Agenda** | `gestion_reservas/` | `gestion_reservas/AGENTS.md` | `reservas_cli.py` | `smoke_test.py` | `appointments`, `holidays`, `booking_schedules` | `admin.html`, `reservar.html` |
| **Clinica 360°** | `gestion_clinica/` | `gestion_clinica/AGENTS.md` | `clinica_cli.py` | `smoke_test.py` | `clients`, `athlete_profiles`, `clinical_notes`, `lab_tests`, `rgpd_consents` | `consulta.html`, `nuevo_paciente.html`, `evolutivo.html`, `anamnesis.html`*, `informe_evolutivo.html`* |
| **Patrones y PDF** | `gestion_patrones/` | `gestion_patrones/AGENTS.md` | `patrones_cli.py` | `smoke_test.py` | `diet_foods`, `diet_recipes`, `diet_plans` | `dietas.html` |
| **Tanita MC-580** | `gestion_tanita/` | `gestion_tanita/AGENTS.md` | `tanita_cli.py` | `smoke_test.py` | `tanita_measurements` | `tanita.html` |
| **Copiloto y Analitica** | `gestion_copiloto/` | `gestion_copiloto/AGENTS.md` | `copiloto_cli.py` | `smoke_test.py` | *(Solo lectura)* | `index.html`, `agente.html` |
| **UI y Plataforma** | `gestion_plataforma/` | `gestion_plataforma/AGENTS.md` | `plat_cli.py` | `smoke_test.py` | *(Config, auth, CSS, backups)* | `login.html`, `_lovable_nav.html`, `anyd-lovable.css`, `DESIGN_SYSTEM.md` |

*\*`anamnesis.html` e `informe_evolutivo.html` son documentos clinicos imprimibles protegidos.*

## Contratos Inter-Agente (prohibido escribir tablas ajenas)
1. **Reservas -> Bonos:** solo `bono_sync_engine.consume_session_for_direct_booking()` / `reconcile_appointments_to_bonos()`. Nunca descontar antes de dia+hora (`is_appointment_elapsed`), salvo estado `Completada`.
2. **Reservas -> Clinica:** alta/busqueda de deportista mediante helper/API (`/api/client-details`), nunca SQL ad-hoc contra `clients`.
3. **Tanita -> Clinica / Patrones:** lectura de `tanita_measurements` o `/api/diet/latest-tanita/{client}`. FFM y BMR Cunningham (`500 + 22 * FFM`) se calculan en `tanita_receiver.py`.
4. **Clinica -> Patrones:** lectura via `/api/diet/athlete-auto-parameters` (alergias, disciplina, objetivo).
5. **Copiloto -> Todos:** solo lectura sobre vistas/APIs; cero mutaciones sin confirmacion explicita.

## Politica de Modelos
- **`flash_lite`:** `*_cli.py status`, consultas puntuales DB, `smoke_test.py`, `node --check`, capturas Playwright.
- **`flash`:** cambios de templates/CSS, endpoints CRUD, docs, arreglos dentro de 1 dominio.
- **`pro`:** contratos entre dominios, conciliacion/finanzas de bonos, reglas clinicas/PDF, extraccion de `routers/` desde `main.py`, seguridad/auth.

## Guardrails Locales y de Seguridad
- Entorno por defecto: **local sandbox** (`http://127.0.0.1:8000`, `SANDBOX_MODE=true`, `ENABLE_LIVE_EMAIL=false`).
- `EXCEL_READ_ONLY=1` por defecto (`Bonos activos_claude.xlsx` solo lectura).
- Prohibido `git commit`/`git push`/deploy a Render salvo orden explicita del usuario.
- Prohibido subir a Git: `*.db`, `config.json`, `*.xlsx`, `backups/`.
- Terminologia ANyD: usar **deportistas** (nunca "clientes").
- Cierre obligatorio de tarea: ejecutar `gestion_<dominio>/smoke_test.py` (+ `node --check` y Playwright si se modifican HTML/CSS).
- Python app: `C:\Users\Roman\AppData\Local\Programs\Python\Python315-arm64\python.exe`.
