# Subproyecto: Gestión de Bonos (Agente ANyD)

## Regla de ahorro de tokens (OBLIGATORIA)
Cuando el usuario trabaje en **gestión de bonos**, limitar lecturas y búsquedas **exclusivamente** a los archivos listados abajo.
**NO leer ni explorar** módulos ajenos (`diet_manager.py`, `dossier_pdf_generator.py`, `tanita_*`, `dietowin_*`, `crm_*`, `clinical_*`, `templates/dietas.html`, etc.).

## Arquitectura y estado actual
- **Fuente de verdad:** SQLite `G:\Mi unidad\1.- IA\IA Gemini\Agente anyd\anyd_booking.db` + Reservio.
- **Excel (`Bonos activos_claude.xlsx`):** Modo **solo lectura** (`EXCEL_READ_ONLY=1` por defecto en `excel_manager.py`). Solo se lee para recuperar pedidos/fechas existentes.
- **Regla de imputación de sesiones (OBLIGATORIA):** No se anota ni descuenta una sesión de bono como usada hasta que pasa **el día y la hora** de la consulta (`bono_sync_engine.is_appointment_elapsed`), salvo marcado manual como `Completada`.
- **Servidor local:** FastAPI/Uvicorn en `http://localhost:8080` (`/admin`, `/bonos`).
- **Despliegue a producción (OBLIGATORIO):** Toda actualización validada debe fijarse inmediatamente en producción: verificar con `smoke_test.py`, hacer commit en `staging`, merge `--ff-only` a `main` y `git push origin main` (Render: `https://agente-anyd.onrender.com`, disco persistente en `/var/data/anyd_booking.db`). Nunca subir `.db` ni `config.json` a Git.
- **Python:** `C:\Users\Roman\AppData\Local\Programs\Python\Python315-arm64\python.exe`

## Mapa exacto de archivos (leer solo rangos necesarios)
- `gestion_bonos/bono_cli.py` — CLI ligero para estado de DB, listado de bonos y conciliación rápida.
- `gestion_bonos/smoke_test.py` — Validación rápida de sintaxis, `EXCEL_READ_ONLY` y API local.
- `../bono_sync_engine.py` (385 líneas) — Motor de conciliación de citas con bonos (`reconcile_appointments_to_bonos`, `consume_session_for_direct_booking`, `_load_excel_existing_dates_by_order`).
- `../excel_manager.py` — Lectura de Excel y guardas `EXCEL_READ_ONLY` (líneas 8-10).
- `../sync_reservio_feed.py` — Sincronización de citas Reservio -> DB y llamada a `reconcile_appointments_to_bonos(sync_to_excel=False)`.
- `../email_order_scanner.py` — Escaneo de pedidos por correo hacia SQLite (sin escritura en Excel).
- `../templates/bonos.html` (1550 líneas) — Vista frontend de bonos (usar `Select-String` antes de leer).
- `../main.py` — Leer **solo** los bloques de bonos:
  - `594-620`: `@app.get("/bonos")`
  - `1625-1985`: consumo en reserva, `bono-status`, `create-ficticio-bono`, `pending-bonos`, `api_delete_bono`
  - `2140-2160`: consumo en cita manual
  - `2400-2800`: `/api/bonos/crear`, `consume-session`, `update`, `activos-recientes`, `reconcile-appointments`, `sync-all`
  - `3820-3865`: alta/consumo auxiliar en reservas
