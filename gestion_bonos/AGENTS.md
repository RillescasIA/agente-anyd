# Subproyecto: Gestión de Bonos (Agente 1 — Agente ANyD)

Ver orquestador raíz: [`../AGENTS.md`](../AGENTS.md) y [`../.agents/orchestrator.json`](../.agents/orchestrator.json).

## Regla de ahorro de tokens (OBLIGATORIA)
Limitar lecturas y búsquedas **exclusivamente** a los archivos listados abajo.
**NO leer ni explorar** módulos ajenos (`diet_manager.py`, `dossier_pdf_generator.py`, `tanita_*`, `dietowin_*`, `crm_*`, `clinical_*`, `templates/dietas.html`, etc.).

## Arquitectura y estado actual
- **Fuente de verdad:** SQLite `anyd_booking.db` (tablas propias: `bonos`, `bono_beneficiaries`, `imap_processed_orders`, `order_notifications`, `finance_movements`, `nutri_rates`, `room_rental_settings`).
- **Excel (`Bonos activos_claude.xlsx`):** solo lectura (`EXCEL_READ_ONLY=1` por defecto en `excel_manager.py`).
- **Regla de imputación de sesiones (OBLIGATORIA):** no descontar sesión de bono hasta que pasa **el día y la hora** de la consulta (`bono_sync_engine.is_appointment_elapsed`), salvo marcado manual `Completada`.
- **Servidor local:** `http://127.0.0.1:8000` (`/bonos`). Prohibido commit/push/deploy a Render salvo orden explícita del usuario.
- **Python:** `C:\Users\Roman\AppData\Local\Programs\Python\Python315-arm64\python.exe`

## Mapa exacto de archivos (leer solo rangos necesarios)
- `gestion_bonos/bono_cli.py` — CLI ligero (`status`, `list`, `reconcile`).
- `gestion_bonos/smoke_test.py` — Validación `py_compile`, `EXCEL_READ_ONLY` y API local.
- `../bono_sync_engine.py` — Conciliación (`reconcile_appointments_to_bonos`, `consume_session_for_direct_booking`).
- `../excel_manager.py` — Lectura Excel y guarda `EXCEL_READ_ONLY`.
- `../email_order_scanner.py` — Escaneo IMAP de pedidos hacia SQLite.
- `../templates/bonos.html` — Vista frontend (WHOOP × ANyD `?v=20261224-w3`). Usar `Select-String` antes de leer.
- `../main.py` — Leer **solo** los bloques de bonos:
  - `701–708`: `@app.get("/bonos")`
  - `1944–2261`: `bono-status`, `create-ficticio-bono`, `pending-bonos`, `resolve-pending-bono`, `DELETE /api/admin/bonos/{id}`
  - `2333–2368`: `/api/sync-excel`, `/api/upload-excel`
  - `2725–3612`: webhook WooCommerce, CRUD `/api/bonos/*`, finanzas, IMAP, `reconcile-appointments`, `sync-all`
  - `3675–3762`: `/api/orders/*` (notificaciones de pedidos)
