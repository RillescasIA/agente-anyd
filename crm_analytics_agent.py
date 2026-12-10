# -*- coding: utf-8 -*-
"""
Agente Operativo Total del CRM ANyD (SQLite-first).
Genera informes ejecutivos (ingresos, consultas mensuales, auditoría/retención, huecos)
y ejecuta operaciones seguras sobre bonos, agenda y sincronización IMAP.
"""

import os
import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "anyd_booking.db"))

MONTHS_ES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
    "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}
MONTH_NAMES = [
    "", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
    "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
]


def _get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _parse_period(text_l: str) -> Tuple[int, Optional[int], str, bool]:
    """Detecta año, mes opcional, etiqueta legible y si pide vista anual/evolución."""
    now = datetime.now()
    year = now.year
    month: Optional[int] = now.month
    is_annual = any(k in text_l for k in ("anual", "todo el año", "todo el ano", "evolucion", "evolución", "mensualidad", "ultimos meses", "últimos meses"))

    m_year = re.search(r"\b(202[4-9])\b", text_l)
    if m_year:
        year = int(m_year.group(1))

    found_month = None
    for name, num in MONTHS_ES.items():
        if re.search(rf"\b{name}\b", text_l):
            found_month = num
            break

    if found_month:
        month = found_month
        is_annual = False
    elif "mes pasado" in text_l or "mes anterior" in text_l:
        first = now.replace(day=1) - timedelta(days=1)
        year, month = first.year, first.month
        is_annual = False
    elif "año pasado" in text_l or "ano pasado" in text_l:
        year = now.year - 1
        month = None
        is_annual = True
    elif is_annual or (m_year and "mes" not in text_l and not found_month):
        month = None
        is_annual = True

    label = f"Año {year}" if month is None else f"{MONTH_NAMES[month]} {year}"
    return year, month, label, is_annual


def _prev_month(year: int, month: int) -> Tuple[int, int]:
    if month == 1:
        return year - 1, 12
    return year, month - 1


def handle_revenue_report(prompt: str) -> Dict[str, Any]:
    text_l = prompt.lower()
    year, month, label, is_annual = _parse_period(text_l)
    conn = _get_db()
    cur = conn.cursor()

    if is_annual or month is None:
        prefix = f"{year}-"
        rows = cur.execute(
            """
            SELECT COALESCE(centro, 'ANYD') as centro,
                   COALESCE(forma_pago, 'Online') as forma_pago,
                   COALESCE(tipo_bono, 'Otro') as tipo_bono,
                   COALESCE(price, 0) as price,
                   substr(purchase_date, 1, 7) as ym
            FROM bonos
            WHERE purchase_date LIKE ?
            """,
            (prefix + "%",),
        ).fetchall()
    else:
        prefix = f"{year:04d}-{month:02d}"
        rows = cur.execute(
            """
            SELECT COALESCE(centro, 'ANYD') as centro,
                   COALESCE(forma_pago, 'Online') as forma_pago,
                   COALESCE(tipo_bono, 'Otro') as tipo_bono,
                   COALESCE(price, 0) as price,
                   substr(purchase_date, 1, 7) as ym
            FROM bonos
            WHERE purchase_date LIKE ?
            """,
            (prefix + "%",),
        ).fetchall()

    total_eur = sum(float(r["price"] or 0) for r in rows)
    count_bonos = len(rows)
    avg_ticket = (total_eur / count_bonos) if count_bonos else 0.0

    # Comparativa periodo anterior
    comp_line = ""
    if month is not None:
        py, pm = _prev_month(year, month)
        prev_pref = f"{py:04d}-{pm:02d}%"
        prev_row = cur.execute(
            "SELECT COUNT(*) as cnt, COALESCE(SUM(price), 0) as tot FROM bonos WHERE purchase_date LIKE ?",
            (prev_pref,),
        ).fetchone()
        prev_eur = float(prev_row["tot"] or 0)
        if prev_eur > 0:
            diff_pct = ((total_eur - prev_eur) / prev_eur) * 100
            sign = "+" if diff_pct >= 0 else ""
            comp_line = f" (vs {MONTH_NAMES[pm]} {py}: **{prev_eur:,.2f} €**, {sign}{diff_pct:.1f}%)"
        else:
            comp_line = f" (en {MONTH_NAMES[pm]} {py}: {prev_eur:,.2f} €)"

    by_centro: Dict[str, List[float]] = {}
    by_pago: Dict[str, List[float]] = {}
    by_tipo: Dict[str, List[float]] = {}
    by_month: Dict[str, List[float]] = {}

    for r in rows:
        p = float(r["price"] or 0)
        c = (r["centro"] or "ANYD").strip() or "ANYD"
        fp = (r["forma_pago"] or "Online").strip() or "Online"
        tb = (r["tipo_bono"] or "Otro").strip() or "Otro"
        ym = r["ym"] or ""

        for bucket, key in ((by_centro, c), (by_pago, fp), (by_tipo, tb), (by_month, ym)):
            if key not in bucket:
                bucket[key] = [0, 0.0]
            bucket[key][0] += 1
            bucket[key][1] += p

    conn.close()

    lines = [
        f"### 💶 Informe de Ingresos · {label}",
        f"- **Facturación total:** **{total_eur:,.2f} €** ({count_bonos} bonos · ticket medio **{avg_ticket:,.2f} €**){comp_line}",
    ]

    if by_centro:
        lines.append("\n**Por Centro:**")
        for k, (cnt, eur) in sorted(by_centro.items(), key=lambda x: x[1][1], reverse=True):
            lines.append(f"- **{k}:** {eur:,.2f} € ({cnt} bonos)")

    if by_pago:
        lines.append("\n**Por Forma de Pago:**")
        for k, (cnt, eur) in sorted(by_pago.items(), key=lambda x: x[1][1], reverse=True):
            lines.append(f"- **{k}:** {eur:,.2f} € ({cnt} bonos)")

    if by_tipo:
        lines.append("\n**Por Tipo de Bono:**")
        for k, (cnt, eur) in sorted(by_tipo.items(), key=lambda x: x[1][1], reverse=True):
            lines.append(f"- **{k}:** {eur:,.2f} € ({cnt} uds)")

    csv_rows = [["Periodo", "Categoria", "Detalle", "Bonos", "Importe_EUR"]]
    for k, (cnt, eur) in by_centro.items():
        csv_rows.append([label, "Centro", k, str(cnt), f"{eur:.2f}"])
    for k, (cnt, eur) in by_pago.items():
        csv_rows.append([label, "FormaPago", k, str(cnt), f"{eur:.2f}"])
    for k, (cnt, eur) in by_tipo.items():
        csv_rows.append([label, "TipoBono", k, str(cnt), f"{eur:.2f}"])

    if (is_annual or month is None) and by_month:
        lines.append("\n**Evolución Mensual:**")
        for ym in sorted(by_month.keys()):
            cnt, eur = by_month[ym]
            m_num = int(ym.split("-")[1]) if "-" in ym and ym.split("-")[1].isdigit() else 0
            m_lbl = MONTH_NAMES[m_num] if 1 <= m_num <= 12 else ym
            lines.append(f"- **{m_lbl} ({ym}):** {eur:,.2f} € · {cnt} bonos")
            csv_rows.append([ym, "Mes", m_lbl, str(cnt), f"{eur:.2f}"])

    return {
        "success": True,
        "reply": "\n".join(lines),
        "type": "crm_report",
        "csv_rows": csv_rows,
        "csv_filename": f"informe_ingresos_{label.lower().replace(' ', '_')}.csv",
    }


def handle_consultations_report(prompt: str) -> Dict[str, Any]:
    text_l = prompt.lower()
    year, month, label, is_annual = _parse_period(text_l)
    today_str = datetime.now().strftime("%Y-%m-%d")
    conn = _get_db()
    cur = conn.cursor()

    like_pat = f"{year}-%" if (is_annual or month is None) else f"{year:04d}-{month:02d}%"
    rows = cur.execute(
        """
        SELECT appointment_date, modality, status, COALESCE(service, 'Nutrición') as service
        FROM appointments
        WHERE appointment_date LIKE ?
        """,
        (like_pat,),
    ).fetchall()

    total = len(rows)
    completed = 0
    upcoming = 0
    cancelled = 0
    pending_bono = 0
    presencial = 0
    online = 0
    by_service: Dict[str, int] = {}
    by_month: Dict[str, int] = {}

    for r in rows:
        st = (r["status"] or "").strip()
        st_l = st.lower()
        dt = (r["appointment_date"] or "")[:10]
        mod = (r["modality"] or "Presencial").lower()
        srv = (r["service"] or "Nutrición").strip()

        if st_l == "cancelada":
            cancelled += 1
            continue
        if st_l == "pendiente de bono":
            pending_bono += 1

        if st_l == "completada" or (dt and dt < today_str):
            completed += 1
        else:
            upcoming += 1

        if "online" in mod:
            online += 1
        else:
            presencial += 1

        by_service[srv] = by_service.get(srv, 0) + 1
        ym = dt[:7]
        if ym:
            by_month[ym] = by_month.get(ym, 0) + 1

    # Tendencia últimos 6 meses si pidió mensual o evolución
    trend_rows = cur.execute(
        """
        SELECT substr(appointment_date, 1, 7) as ym, COUNT(*) as cnt
        FROM appointments
        WHERE status != 'Cancelada' AND appointment_date != ''
        GROUP BY ym
        ORDER BY ym DESC
        LIMIT 6
        """
    ).fetchall()
    conn.close()

    valid_total = completed + upcoming
    lines = [
        f"### 📅 Informe de Consultas · {label}",
        f"- **Consultas activas (no canceladas):** **{valid_total}** (Realizadas/pasadas: **{completed}** · Agendadas futuras: **{upcoming}**)",
        f"- **Modalidad:** Presencial **{presencial}** · Online **{online}**",
        f"- **Incidencias:** Canceladas **{cancelled}** · Pendientes de bono **{pending_bono}**",
    ]

    if by_service:
        lines.append("\n**Por Servicio:**")
        for srv, cnt in sorted(by_service.items(), key=lambda x: x[1], reverse=True):
            lines.append(f"- **{srv}:** {cnt} consultas")

    if trend_rows:
        lines.append("\n**Últimos 6 meses (consultas válidas):**")
        for tr in reversed(trend_rows):
            lines.append(f"- **{tr['ym']}:** {tr['cnt']} consultas")

    csv_rows = [
        ["Periodo", "Metrica", "Valor"],
        [label, "Consultas_Validas", str(valid_total)],
        [label, "Realizadas", str(completed)],
        [label, "Agendadas_Futuras", str(upcoming)],
        [label, "Presencial", str(presencial)],
        [label, "Online", str(online)],
        [label, "Canceladas", str(cancelled)],
        [label, "Pendientes_Bono", str(pending_bono)],
    ]

    return {
        "success": True,
        "reply": "\n".join(lines),
        "type": "crm_report",
        "csv_rows": csv_rows,
        "csv_filename": f"informe_consultas_{label.lower().replace(' ', '_')}.csv",
    }


def handle_crm_audit(prompt: str) -> Dict[str, Any]:
    today_str = datetime.now().strftime("%Y-%m-%d")
    conn = _get_db()
    cur = conn.cursor()

    active_bonos = cur.execute(
        """
        SELECT id, order_id, client_id, client_name, client_phone, client_email,
               tipo_bono, used_sessions, total_sessions
        FROM bonos
        WHERE status = 'Activo' AND used_sessions < total_sessions
        ORDER BY (total_sessions - used_sessions) ASC, purchase_date DESC
        """
    ).fetchall()

    future_cids = {
        r[0] for r in cur.execute(
            "SELECT DISTINCT client_id FROM appointments WHERE client_id IS NOT NULL AND status != 'Cancelada' AND appointment_date >= ?",
            (today_str,),
        ).fetchall()
    }
    future_names = {
        (r[0] or "").strip().lower() for r in cur.execute(
            "SELECT DISTINCT client_name FROM appointments WHERE status != 'Cancelada' AND appointment_date >= ?",
            (today_str,),
        ).fetchall()
    }
    pending_appts = cur.execute(
        "SELECT COUNT(*) FROM appointments WHERE status = 'Pendiente de Bono'"
    ).fetchone()[0]
    conn.close()

    total_rem = sum((b["total_sessions"] - b["used_sessions"]) for b in active_bonos)
    last_session = [b for b in active_bonos if (b["total_sessions"] - b["used_sessions"]) == 1]
    no_future_appt = [
        b for b in active_bonos
        if (b["client_id"] not in future_cids)
        and ((b["client_name"] or "").strip().lower() not in future_names)
    ]

    text_l = prompt.lower()
    focus_no_appt = any(k in text_l for k in ("sin cita", "sin próxima", "inactivos", "reactiv", "fantasma"))

    lines = [
        "### 📊 Auditoría CRM y Retención ANyD",
        f"- **Bonos activos:** **{len(active_bonos)}** (**{total_rem}** sesiones disponibles)",
        f"- **Última sesión (renovar):** **{len(last_session)}** deportistas",
        f"- **Activos sin próxima cita agendada:** **{len(no_future_appt)}** deportistas",
        f"- **Citas pendientes de bono:** **{pending_appts}**",
    ]

    if last_session and not focus_no_appt:
        lines.append("\n**⚠️ Prioridad de Renovación (1 sesión restante):**")
        for b in last_session[:12]:
            tel = b["client_phone"] or b["client_email"] or "sin contacto"
            lines.append(f"- **#{b['order_id']} {b['client_name']}** ({b['tipo_bono']}) · {tel}")

    if no_future_appt:
        lines.append("\n**👻 Con saldo activo pero sin cita próxima:**")
        for b in no_future_appt[:12]:
            rem = b["total_sessions"] - b["used_sessions"]
            lines.append(f"- **#{b['order_id']} {b['client_name']}** · quedan **{rem}/{b['total_sessions']}**")

    csv_rows = [["Pedido", "Paciente", "Tipo", "Usadas", "Totales", "Restantes", "Telefono", "Email", "TieneCitaFutura"]]
    for b in active_bonos:
        rem = b["total_sessions"] - b["used_sessions"]
        has_fut = "No" if b in no_future_appt else "Si"
        csv_rows.append([
            str(b["order_id"]), b["client_name"] or "", b["tipo_bono"] or "",
            str(b["used_sessions"]), str(b["total_sessions"]), str(rem),
            b["client_phone"] or "", b["client_email"] or "", has_fut,
        ])

    return {
        "success": True,
        "reply": "\n".join(lines),
        "type": "crm_report",
        "csv_rows": csv_rows,
        "csv_filename": f"auditoria_bonos_{today_str}.csv",
    }


def handle_free_slots() -> Dict[str, Any]:
    conn = _get_db()
    cur = conn.cursor()
    today = datetime.now().date()
    blocked = {
        r[0]: (r[1] or "Día bloqueado")
        for r in cur.execute("SELECT date, name FROM holidays WHERE COALESCE(is_closed, 1) = 1").fetchall()
    }

    lines = ["### 🕳️ Huecos Disponibles (Próximos 5 días laborables)"]
    candidate_hours = ["09:30", "10:30", "11:30", "12:30", "16:30", "17:30", "18:30", "19:30"]
    days_checked = 0
    offset = 0

    while days_checked < 5 and offset < 14:
        d = today + timedelta(days=offset)
        offset += 1
        if d.weekday() >= 5:
            continue
        days_checked += 1
        d_iso = d.strftime("%Y-%m-%d")
        d_es = d.strftime("%d/%m/%Y")
        if d_iso in blocked:
            lines.append(f"- **{d_es}:** 🚫 Bloqueado ({blocked[d_iso]})")
            continue
        busy = {
            (r[0] or "")[:5] for r in cur.execute(
                "SELECT appointment_time FROM appointments WHERE appointment_date = ? AND status != 'Cancelada'",
                (d_iso,),
            ).fetchall()
        }
        free = [h for h in candidate_hours if h not in busy]
        lines.append(f"- **{d_es}:** {', '.join(free) if free else 'Agenda completa en franjas estándar'}")

    conn.close()
    return {"success": True, "reply": "\n".join(lines), "type": "agenda"}


def handle_crm_actions(prompt: str) -> Optional[Dict[str, Any]]:
    text_l = prompt.lower()

    # 1. Sincronizar IMAP + Reservio + Reconciliar
    if any(k in text_l for k in ("sincroniza", "actualiza bonos", "revisa correo", "revisar correo", "sincronizar")):
        import email_order_scanner
        import bono_sync_engine
        imap_res = email_order_scanner.scan_imap_orders(mark_as_read=False, max_messages=35, dry_run=False)
        usage_res = bono_sync_engine.reconcile_appointments_to_bonos(db_path=DB_PATH, sync_to_excel=False)
        new_cnt = imap_res.get("new_orders_count", 0)
        cons_cnt = len(usage_res.get("consumed_details", []))
        msg = (
            f"### 🔄 Sincronización CRM Ejecutada\n"
            f"- **Correo IMAP (`info@anyd.es`):** {new_cnt} bono(s) nuevo(s) importado(s).\n"
            f"- **Citas reconciliadas:** {cons_cnt} consulta(s) marcada(s) en bonos activos."
        )
        return {"success": True, "reply": msg, "type": "crm_action"}

    # 2. Firmar 1 consulta de un bono por #pedido o nombre
    if any(k in text_l for k in ("firma consulta", "firmar consulta", "descuenta consulta", "descontar consulta", "marca consulta")):
        m_oid = re.search(r"#?(\d{4,7})", prompt)
        conn = _get_db()
        cur = conn.cursor()
        row = None
        if m_oid:
            row = cur.execute("SELECT * FROM bonos WHERE order_id = ?", (m_oid.group(1),)).fetchone()
        else:
            cleaned = re.sub(r"(firma|firmar|descuenta|descontar|marca|marcar|consulta|bono|de|del|a|la|el)", " ", text_l)
            toks = [t for t in cleaned.split() if len(t) >= 3]
            if toks:
                row = cur.execute(
                    "SELECT * FROM bonos WHERE status = 'Activo' AND lower(client_name) LIKE ? ORDER BY id DESC LIMIT 1",
                    (f"%{toks[0]}%",),
                ).fetchone()
        if not row:
            conn.close()
            return {"success": True, "reply": "No localicé el bono. Indica el nº de pedido (ej: `firma consulta #26371`).", "type": "crm_action"}
        if row["used_sessions"] >= row["total_sessions"]:
            conn.close()
            return {"success": True, "reply": f"El bono **#{row['order_id']}** ({row['client_name']}) ya está completo ({row['used_sessions']}/{row['total_sessions']}).", "type": "crm_action"}

        new_used = int(row["used_sessions"]) + 1
        new_st = "Completado" if new_used >= int(row["total_sessions"]) else "Activo"
        cur.execute("UPDATE bonos SET used_sessions = ?, status = ? WHERE id = ?", (new_used, new_st, row["id"]))
        conn.commit()
        conn.close()
        rem = int(row["total_sessions"]) - new_used
        return {
            "success": True,
            "reply": f"✅ Consulta firmada en **#{row['order_id']} · {row['client_name']}**. Nuevo saldo: **{new_used}/{row['total_sessions']}** (quedan **{rem}** · estado: **{new_st}**).",
            "type": "crm_action",
        }

    return None


def route_crm_query(prompt: str) -> Optional[Dict[str, Any]]:
    """Enruta consultas analíticas y operativas del CRM ANyD."""
    text_l = prompt.lower()

    action_res = handle_crm_actions(prompt)
    if action_res:
        return action_res

    if any(k in text_l for k in ("ingreso", "facturaci", "dinero", "cobro", "ventas", "euro", "€", "ticket medio", "caja")):
        return handle_revenue_report(prompt)

    if any(k in text_l for k in ("cuantas consultas", "cuántas consultas", "consultas mensuales", "informe de consultas", "citas del mes", "citas mensuales", "estadisticas de citas", "estadísticas de citas", "ocupacion", "ocupación")):
        return handle_consultations_report(prompt)

    if any(k in text_l for k in ("auditoria", "auditoría", "resumen ejecutivo", "retencion", "retención", "sin cita", "por renovar", "renovar bonos", "informe completo", "kpi")):
        return handle_crm_audit(prompt)

    if any(k in text_l for k in ("hueco", "disponibilidad", "cuando tengo libre", "cuándo tengo libre", "agenda libre")):
        return handle_free_slots()

    return None
