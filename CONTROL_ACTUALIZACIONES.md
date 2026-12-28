# Control de Actualizaciones y Backups — Agente ANyD

Registro oficial de despliegues a producción (`main` → `https://agente.anyd.es`) y copias de seguridad de la base de datos SQLite (`backups/`).

## Política de Control
1. Todo despliegue a `main` debe quedar registrado aquí con fecha, commit, resumen funcional y resultado de verificación.
2. Tras cada subida a producción, generar copia consistente de la base de datos (`/api/admin/db-backup`) en `backups/` y anotar su nombre y tamaño.
3. Los desarrollos en curso (actualmente mejoras de `/dietas` y patrones) se mantienen aislados en `staging` hasta su validación completa.

---

## Historial de Despliegues en Producción (`main`)

| Fecha | Commit | Área | Cambios principales | Estado / Verificación | Backup BD asociado |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-12-28 | *pendiente* | Bonos (Móvil) | Opción `Entrega de patrón` al marcar consulta usada (`main.py` + `#sd-modality`) y `z-index`/footer sticky en drawers móviles (`anyd-lovable.css`, `v=20261228-b2`) para que los botones no queden tapados por la barra inferior. | `verify_sign_drawer.py` OK (`390×844`, `hit: btn-submit-sign`) | `anyd_booking_local_20261228_183937.db` |
| 2026-12-28 | `c9c58ec` | Bonos (Móvil) | Acordeón compacto en `/bonos` móvil: tarjetas plegadas por defecto (iniciales, nombre, `#código`, `×N`, fecha último bono, flecha) y barra `Desplegar todos` / `Replegar todos`; cache-bust `v=20261228-b1`. | `verify_bonos_mob_accordion.py` OK + vivo en `agente.anyd.es` (`2026-12-28 17:36:17 GMT`) | `anyd_booking_local_20261228_183937.db` (prod: requiere sesión en `/api/admin/db-backup`) |
| 2026-12-27 | `53c6347` | Seguridad & RGPD | Bloqueo de endpoints internos y `/static/uploads/*`, consentimiento RGPD obligatorio en `/reservar`, endpoints ARSULIPO, `CSP` + `CSRF Origin`, token en `/calendar.ics`, firma HMAC WooCommerce, `X-Tanita-Key`, `SESSION_SECRET_KEY` seguro. | `verify_security_rgpd.py`, Playwright y live `agente.anyd.es` OK | — |
| 2026-12-27 | `7159817` | Bonos & UI | Paleta ANyD sobria, código obligatorio en bonos gestionados, asociación cliente-bono con histórico de compras y cookie HTTPS dinámica. | Verificado en producción | — |
| 2026-12-26 | `4bed99f` | UI, PWA & Ops | Rediseño WHOOP x ANyD 2026, soporte responsive + PWA, textos humanizados, plantilla de correos con horario y estructura de orquestador. | Verificado en producción | — |
| 2026-12-23 | `ee1d7aa` | UI Bonos | Rediseño Warm Editorial (tag `backup/pre-redisenio-20261226`) e isotipo oficial ANyD. | Rollback tag guardado | — |
| 2026-12-23 | `9ab848a` | CRM / Bonos | Prevención de cruces por nombre compuesto y reparación bonos `#26401` y `#26135`. | Verificado | — |
| 2026-12-23 | `33ec024` | CRM / DIETANYD | Enlace 1-clic a estación clínica DIETANYD (`127.0.0.1:8765`) desde bonos y agenda. | Verificado | — |
| 2026-12-22 | `c2b668a` | Consultas | Desglose de consultas por modalidad y tipo de servicio en Agenda e Ingresos. | Verificado | — |
| 2026-12-22 | `d59c81b` | IMAP / Sync | Corrección `row_factory` en `dry_run` y priorización de correo WooCommerce completo por pedido. | Verificado | — |
| 2026-12-21 | `7230b04` | Agenda Móvil | Agenda móvil nativa estilo Reservio, bottom nav con FAB `+` y horario personalizado. | Verificado | — |

---

## Registro de Backups de Base de Datos

| Fecha y hora | Entorno | Archivo | Tamaño | Motivo |
| :--- | :--- | :--- | :--- | :--- |
| 2026-12-28 18:39 | Local | `backups/anyd_booking_local_20261228_183937.db` | 2.35 MB | Post-deploy `c9c58ec` (`PRAGMA integrity_check: ok`) |
| 2026-12-16 23:05 | Local | `backups/anyd_booking_pre_audit_fix_20261216_230555.db` | 2.42 MB | Pre-auditoría bonos |
