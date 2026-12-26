# Subproyecto: Reservas y Agenda (Agente 2 — Agente ANyD)

Ver orquestador raíz: [`../AGENTS.md`](../AGENTS.md) y [`../.agents/orchestrator.json`](../.agents/orchestrator.json).

## Regla de ahorro de tokens (OBLIGATORIA)
Limitar lecturas y búsquedas **exclusivamente** a los archivos y rangos de este dominio. Usar `reservas_cli.py` antes de consultar `anyd_booking.db`.

## Propiedad y reglas operativas
- **Tablas SQLite (escritura exclusiva):** `appointments`, `holidays`, `booking_schedules`.
- **Duración estándar:** 30 min (modificable 15/30/45/60/90 min desde modal o drag & drop resize).
- **Franjas:** 10:00–13:30 y 16:00–20:00 con detección automática de colisiones y festivos.
- **Contrato hacia Bonos:** consumir sesiones únicamente vía `bono_sync_engine.consume_session_for_direct_booking()` / `reconcile_appointments_to_bonos()`. Nunca descontar antes de día+hora (`is_appointment_elapsed`), salvo estado `Completada`.
- **Contrato hacia Clínica:** alta/lookup de deportistas vía `/api/client-details`.
- **Entorno local:** `ENABLE_LIVE_EMAIL=false`, `SANDBOX_MODE=true`. Sin commit/push/deploy salvo orden explícita.

## Mapa exacto de archivos
- `gestion_reservas/reservas_cli.py` — CLI ligero (`status`, `today`).
- `gestion_reservas/smoke_test.py` — `py_compile` + probes `/reservar` y `/calendar.ics`.
- `../schedule_manager.py`, `../holidays_manager.py`, `../sync_reservio_feed.py`, `../email_service.py`, `../whatsapp_service.py`, `../scheduler.py`.
- `../templates/admin.html`, `../templates/reservar.html` (WHOOP × ANyD `?v=20261224-w3`).
- `../main.py` — bloques: `671–700`, `709–1527`, `1781–1943`, `2262–2332`, `2369–2724`, `3792–3818`, `4273–4463`.
