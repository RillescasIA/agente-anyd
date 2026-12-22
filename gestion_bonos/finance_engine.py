"""Motor de control económico de bonos y liquidación de consultas a nutricionistas."""
from datetime import date, datetime
import math
import sqlite3
from typing import Any, Dict, List, Optional

import bono_sync_engine


DEFAULT_RATE_EUR = 30.0


def ensure_finance_schema(conn: sqlite3.Connection) -> None:
    """Asegura las tablas nutri_rates y finance_movements en SQLite."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS nutri_rates (
            nutri TEXT PRIMARY KEY,
            rate_per_consultation REAL NOT NULL DEFAULT 30.0,
            updated_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS finance_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            movement_type TEXT NOT NULL CHECK(movement_type IN ('ingreso', 'gasto')),
            movement_date TEXT NOT NULL,
            concept TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'General',
            amount REAL NOT NULL DEFAULT 0.0,
            payment_method TEXT DEFAULT 'Transferencia',
            centro TEXT DEFAULT 'ANYD',
            notes TEXT DEFAULT '',
            created_at TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS room_rental_settings (
            centro TEXT PRIMARY KEY,
            per_consultation_eur REAL NOT NULL DEFAULT 5.0,
            round_multiple_eur REAL NOT NULL DEFAULT 10.0,
            updated_at TEXT
        )
    """)
    conn.execute("""
        INSERT OR IGNORE INTO room_rental_settings (centro, per_consultation_eur, round_multiple_eur, updated_at)
        VALUES ('Tracius', 5.0, 10.0, ?)
    """, (datetime.now().isoformat(timespec="seconds"),))
    conn.execute("""
        INSERT OR IGNORE INTO nutri_rates (nutri, rate_per_consultation, updated_at)
        VALUES ('Román', ?, ?)
    """, (DEFAULT_RATE_EUR, datetime.now().isoformat(timespec="seconds")))
    conn.commit()


def get_nutri_rates(conn: sqlite3.Connection) -> Dict[str, float]:
    """Devuelve mapa {nutri: tarifa_eur}."""
    ensure_finance_schema(conn)
    rows = conn.execute("SELECT nutri, rate_per_consultation FROM nutri_rates ORDER BY nutri ASC").fetchall()
    rates = {r[0]: float(r[1] or 0.0) for r in rows}
    # Asegurar cualquier nutricionista presente en bonos
    for r in conn.execute("SELECT DISTINCT COALESCE(NULLIF(TRIM(nutri), ''), 'Román') FROM bonos").fetchall():
        if r[0] not in rates:
            rates[r[0]] = DEFAULT_RATE_EUR
    return rates


def set_nutri_rate(db_path: str, nutri: str, rate: float) -> Dict[str, Any]:
    """Guarda o actualiza la tarifa por consulta (€) de un nutricionista."""
    nutri_clean = (nutri or "").strip() or "Román"
    rate_val = max(0.0, round(float(rate), 2))
    conn = sqlite3.connect(db_path)
    ensure_finance_schema(conn)
    conn.execute("""
        INSERT INTO nutri_rates (nutri, rate_per_consultation, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(nutri) DO UPDATE SET
            rate_per_consultation = excluded.rate_per_consultation,
            updated_at = excluded.updated_at
    """, (nutri_clean, rate_val, datetime.now().isoformat(timespec="seconds")))
    conn.commit()
    conn.close()
    return {"success": True, "nutri": nutri_clean, "rate_per_consultation": rate_val}


def add_finance_movement(
    db_path: str,
    movement_type: str,
    movement_date: str,
    concept: str,
    amount: float,
    category: str = "General",
    payment_method: str = "Transferencia",
    centro: str = "ANYD",
    notes: str = "",
) -> Dict[str, Any]:
    """Registra un gasto o un ingreso ajeno a bonos en finance_movements."""
    m_type = (movement_type or "").strip().lower()
    if m_type not in ("ingreso", "gasto"):
        return {"success": False, "message": "Tipo inválido (usa 'ingreso' o 'gasto')."}
    m_concept = (concept or "").strip()
    if not m_concept:
        return {"success": False, "message": "El concepto es obligatorio."}
    m_amount = round(float(amount or 0.0), 2)
    if m_amount <= 0:
        return {"success": False, "message": "El importe debe ser mayor que 0."}
    m_date = (movement_date or date.today().isoformat()).strip()[:10]
    m_cat = (category or "General").strip() or "General"
    m_pay = (payment_method or "Transferencia").strip() or "Transferencia"
    m_centro = (centro or "ANYD").strip() or "ANYD"
    m_notes = (notes or "").strip()

    conn = sqlite3.connect(db_path)
    ensure_finance_schema(conn)
    cur = conn.execute(
        """
        INSERT INTO finance_movements (movement_type, movement_date, concept, category, amount, payment_method, centro, notes, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (m_type, m_date, m_concept, m_cat, m_amount, m_pay, m_centro, m_notes, datetime.now().isoformat(timespec="seconds")),
    )
    new_id = cur.lastrowid
    conn.commit()
    conn.close()
    return {"success": True, "id": new_id, "message": f"{'Ingreso' if m_type == 'ingreso' else 'Gasto'} registrado ({m_amount:.2f} €)."}


def delete_finance_movement(db_path: str, movement_id: int) -> Dict[str, Any]:
    """Elimina un movimiento contable manual por ID."""
    conn = sqlite3.connect(db_path)
    ensure_finance_schema(conn)
    cur = conn.execute("DELETE FROM finance_movements WHERE id = ?", (int(movement_id),))
    conn.commit()
    deleted = cur.rowcount > 0
    conn.close()
    if not deleted:
        return {"success": False, "message": "Movimiento no encontrado."}
    return {"success": True, "message": "Movimiento eliminado."}


def get_room_rental_settings(conn: sqlite3.Connection, centro: str = "Tracius") -> Dict[str, Any]:
    """Devuelve la configuración parametrizada de alquiler de sala por centro."""
    ensure_finance_schema(conn)
    c_clean = (centro or "Tracius").strip() or "Tracius"
    row = conn.execute(
        "SELECT centro, per_consultation_eur, round_multiple_eur FROM room_rental_settings WHERE LOWER(centro) = LOWER(?)",
        (c_clean,),
    ).fetchone()
    if row:
        return {
            "centro": row[0],
            "per_consultation_eur": float(row[1] or 0.0),
            "round_multiple_eur": float(row[2] or 0.0),
        }
    return {"centro": c_clean, "per_consultation_eur": 5.0, "round_multiple_eur": 10.0}


def set_room_rental_setting(
    db_path: str,
    centro: str = "Tracius",
    per_consultation_eur: float = 5.0,
    round_multiple_eur: float = 10.0,
) -> Dict[str, Any]:
    """Guarda los parámetros de coste por consulta y redondeo horario de sala."""
    c_clean = (centro or "Tracius").strip() or "Tracius"
    per_c = max(0.0, round(float(per_consultation_eur or 0.0), 2))
    mult = max(0.0, round(float(round_multiple_eur or 0.0), 2))
    conn = sqlite3.connect(db_path)
    ensure_finance_schema(conn)
    conn.execute(
        """
        INSERT INTO room_rental_settings (centro, per_consultation_eur, round_multiple_eur, updated_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(centro) DO UPDATE SET
            per_consultation_eur = excluded.per_consultation_eur,
            round_multiple_eur = excluded.round_multiple_eur,
            updated_at = excluded.updated_at
        """,
        (c_clean, per_c, mult, datetime.now().isoformat(timespec="seconds")),
    )
    conn.commit()
    conn.close()
    return {
        "success": True,
        "centro": c_clean,
        "per_consultation_eur": per_c,
        "round_multiple_eur": mult,
        "message": f"Tarifa de sala {c_clean} guardada ({per_c:.2f} €/consulta, redondeo {mult:.0f} €).",
    }


def compute_room_rental(consultations_count: int, per_consultation_eur: float, round_multiple_eur: float) -> Dict[str, float]:
    """Calcula el coste bruto y el coste redondeado al múltiplo superior (ej. 10 € la hora)."""
    cnt = max(0, int(consultations_count or 0))
    raw_total = round(cnt * float(per_consultation_eur or 0.0), 2)
    mult = float(round_multiple_eur or 0.0)
    if mult > 0 and raw_total > 0:
        final_total = round(math.ceil((raw_total - 1e-9) / mult) * mult, 2)
    else:
        final_total = raw_total
    return {"raw_total": raw_total, "final_total": final_total}


def _matches_period(iso_date: str, period: str, year: int, month: int) -> bool:
    d = (iso_date or "").strip()[:10]
    if len(d) < 4:
        return period == "all"
    if period == "all":
        return True
    if period == "year":
        return d.startswith(f"{year:04d}-")
    return d.startswith(f"{year:04d}-{month:02d}")


def classify_consultation(service: Optional[str], modality: Optional[str], notes: Optional[str] = "") -> Dict[str, str]:
    """Normaliza tipo de servicio y modalidad (Presencial / Online / Entrega de patrón)."""
    srv_raw = (service or "").strip()
    mod_raw = (modality or "").strip()
    srv_low = srv_raw.lower()
    mod_low = mod_raw.lower()
    nts_low = (notes or "").lower()

    is_patron = (
        "patrón" in srv_low
        or "patron" in srv_low
        or "patrón" in mod_low
        or "patron" in mod_low
    )
    is_info = "informativa" in srv_low
    is_online = ("online" in srv_low or "online" in mod_low) and not is_patron

    if is_patron:
        mod_label = "Entrega de patrón"
        mod_kind = "patron"
    elif is_online:
        mod_label = "Online"
        mod_kind = "online"
    else:
        mod_label = "Presencial"
        mod_kind = "presencial"

    if is_patron:
        srv_label = "Entrega de patrón"
    elif is_info:
        srv_label = "Sesión informativa"
    elif "tracius" in srv_low or "tracius" in nts_low:
        srv_label = "Tracius Nutrición Deportiva"
    elif "catedral" in srv_low:
        srv_label = "CF Catedral Nutrición"
    elif "clínica" in srv_low or "clinica" in srv_low:
        srv_label = "Anyd Nutrición Clínica"
    elif "online" in srv_low or ("online" in mod_low and "deportiva" not in srv_low):
        srv_label = "Anyd Consulta OnLine"
    elif srv_raw:
        srv_label = "Anyd Nutrición Deportiva" if "deportiva" in srv_low else srv_raw
    else:
        srv_label = "Anyd Nutrición Deportiva"

    return {
        "modality_label": mod_label,
        "modality_kind": mod_kind,
        "service_label": srv_label,
    }


def _pack_breakdown_buckets(buckets: Dict[str, Dict[str, Any]], total: int) -> List[Dict[str, Any]]:
    items = sorted(buckets.values(), key=lambda x: (-x["count"], x["label"]))
    for it in items:
        it["pct"] = round((it["count"] / total) * 100.0, 1) if total > 0 else 0.0
    return items


def build_appointments_breakdown(
    db_path: str,
    scope: str = "month",
    year: Optional[int] = None,
    month: Optional[int] = None,
) -> Dict[str, Any]:
    """Desglose de consultas (agenda / reservas) por modalidad, tipo de servicio y centro."""
    today = date.today()
    today_iso = today.isoformat()
    ref_year = int(year or today.year)
    ref_month = int(month or today.month)
    sc = (scope or "month").strip().lower()
    if sc not in ("month", "prev_month", "year", "past", "future", "all"):
        sc = "month"
    if sc == "prev_month":
        if ref_month == 1:
            ref_year -= 1
            ref_month = 12
        else:
            ref_month -= 1

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("""
        SELECT a.id, a.appointment_date, a.appointment_time, a.service, a.modality, a.status, a.notes,
               COALESCE(NULLIF(TRIM(b.centro), ''), 'ANYD') as centro
        FROM appointments a
        LEFT JOIN bonos b ON a.bono_id = b.id
        WHERE COALESCE(a.status, '') != 'Cancelada'
    """).fetchall()]
    conn.close()

    now_dt = datetime.now()
    mod_buckets: Dict[str, Dict[str, Any]] = {}
    srv_buckets: Dict[str, Dict[str, Any]] = {}
    centro_buckets: Dict[str, Dict[str, Any]] = {}
    total_count = 0
    billable_count = 0

    for a in rows:
        ad = str(a.get("appointment_date") or "")[:10]
        if sc in ("month", "prev_month"):
            if not ad.startswith(f"{ref_year:04d}-{ref_month:02d}"):
                continue
        elif sc == "year":
            if not ad.startswith(f"{ref_year:04d}-"):
                continue
        elif sc == "past":
            if not bono_sync_engine.is_appointment_elapsed(ad, a.get("appointment_time"), a.get("status"), now_dt=now_dt):
                continue
        elif sc == "future":
            if ad < today_iso or bono_sync_engine.is_appointment_elapsed(ad, a.get("appointment_time"), a.get("status"), now_dt=now_dt):
                continue

        cls = classify_consultation(a.get("service"), a.get("modality"), a.get("notes"))
        c_name = a.get("centro") or "ANYD"
        srv_low = (a.get("service") or "").lower()
        nts_low = (a.get("notes") or "").lower()
        if "tracius" in srv_low or "tracius" in nts_low:
            c_name = "Tracius"
        elif "catedral" in srv_low:
            c_name = "Catedral"

        total_count += 1
        if bono_sync_engine.is_billable_appointment(a.get("service"), a.get("status"), a.get("notes")):
            billable_count += 1

        mk = cls["modality_label"]
        mb = mod_buckets.setdefault(mk, {"label": mk, "kind": cls["modality_kind"], "count": 0})
        mb["count"] += 1

        sk = cls["service_label"]
        sb = srv_buckets.setdefault(sk, {"label": sk, "kind": cls["modality_kind"], "count": 0})
        sb["count"] += 1

        cb = centro_buckets.setdefault(c_name, {"label": c_name, "count": 0})
        cb["count"] += 1

    return {
        "success": True,
        "scope": sc,
        "year": ref_year,
        "month": ref_month,
        "total": total_count,
        "billable_total": billable_count,
        "non_billable_total": max(0, total_count - billable_count),
        "by_modality": _pack_breakdown_buckets(mod_buckets, total_count),
        "by_service": _pack_breakdown_buckets(srv_buckets, total_count),
        "by_centro": _pack_breakdown_buckets(centro_buckets, total_count),
    }


def build_finance_summary(
    db_path: str,
    period: str = "month",
    year: Optional[int] = None,
    month: Optional[int] = None,
    centro: str = "",
    nutri: str = "",
) -> Dict[str, Any]:
    """Calcula el control económico de bonos y liquidación de consultas para el periodo indicado."""
    today = date.today()
    ref_year = int(year or today.year)
    ref_month = int(month or today.month)
    p_norm = (period or "month").strip().lower()
    if p_norm not in ("month", "year", "all"):
        p_norm = "month"
    centro_f = (centro or "").strip().lower()
    nutri_f = (nutri or "").strip().lower()

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rates = get_nutri_rates(conn)

    # 1. Bonos vendidos (ingresos)
    bonos_rows = [dict(r) for r in conn.execute("""
        SELECT id, order_id, client_name, tipo_bono, total_sessions, used_sessions,
               purchase_date, COALESCE(price, 0) as price,
               COALESCE(NULLIF(TRIM(forma_pago), ''), 'Online') as forma_pago,
               COALESCE(NULLIF(TRIM(centro), ''), 'ANYD') as centro,
               COALESCE(NULLIF(TRIM(nutri), ''), 'Román') as nutri,
               status
        FROM bonos
        ORDER BY purchase_date DESC, id DESC
    """).fetchall()]

    years_set = {today.year}
    for b in bonos_rows:
        pd = str(b.get("purchase_date") or "")[:4]
        if pd.isdigit():
            years_set.add(int(pd))

    filtered_bonos = []
    monthly_revenue = {f"{m:02d}": {"month": m, "bonos": 0, "revenue": 0.0} for m in range(1, 13)}

    for b in bonos_rows:
        if centro_f and centro_f not in b["centro"].lower():
            continue
        if nutri_f and b["nutri"].lower() != nutri_f:
            continue
        pd = str(b.get("purchase_date") or "")[:10]
        if pd.startswith(f"{ref_year:04d}-") and len(pd) >= 7:
            mm = pd[5:7]
            if mm in monthly_revenue:
                monthly_revenue[mm]["bonos"] += 1
                monthly_revenue[mm]["revenue"] = round(monthly_revenue[mm]["revenue"] + float(b["price"] or 0), 2)
        if _matches_period(pd, p_norm, ref_year, ref_month):
            filtered_bonos.append(b)

    total_revenue = round(sum(float(b["price"] or 0) for b in filtered_bonos), 2)
    bonos_count = len(filtered_bonos)
    total_sessions_sold = sum(int(b["total_sessions"] or 0) for b in filtered_bonos)
    avg_ticket = round(total_revenue / bonos_count, 2) if bonos_count else 0.0

    def _group_bonos(key_name: str) -> List[Dict[str, Any]]:
        buckets: Dict[str, Dict[str, Any]] = {}
        for b in filtered_bonos:
            k = str(b.get(key_name) or "Otro")
            if k not in buckets:
                buckets[k] = {"label": k, "count": 0, "revenue": 0.0}
            buckets[k]["count"] += 1
            buckets[k]["revenue"] = round(buckets[k]["revenue"] + float(b["price"] or 0), 2)
        return sorted(buckets.values(), key=lambda x: (-x["revenue"], x["label"]))

    # 2. Consultas realizadas y pagos a nutricionistas
    appts_rows = [dict(r) for r in conn.execute("""
        SELECT a.id, a.bono_id, a.client_name, a.appointment_date, a.appointment_time,
               a.service, a.modality, a.status, a.notes,
               b.order_id, b.tipo_bono,
               COALESCE(NULLIF(TRIM(b.centro), ''), 'ANYD') as centro,
               COALESCE(NULLIF(TRIM(b.nutri), ''), 'Román') as nutri
        FROM appointments a
        LEFT JOIN bonos b ON a.bono_id = b.id
        WHERE a.appointment_date <= ?
        ORDER BY a.appointment_date DESC, a.appointment_time DESC, a.id DESC
    """, (today.isoformat(),)).fetchall()]

    for a in appts_rows:
        ad = str(a.get("appointment_date") or "")[:4]
        if ad.isdigit():
            years_set.add(int(ad))

    consultations_detail = []
    payout_map: Dict[str, Dict[str, Any]] = {
        n: {
            "nutri": n,
            "rate_per_consultation": float(r),
            "consultations_count": 0,
            "total_payout": 0.0,
        }
        for n, r in rates.items()
    }

    now_dt = datetime.now()
    tracius_presencial_count = 0
    consult_mod_buckets: Dict[str, Dict[str, Any]] = {}
    consult_srv_buckets: Dict[str, Dict[str, Any]] = {}
    consult_centro_buckets: Dict[str, Dict[str, Any]] = {}
    total_all_consultations = 0
    non_billable_consultations = 0

    for a in appts_rows:
        st_low = (a.get("status") or "").strip().lower()
        if st_low in ("cancelada", "anulada", "cancelled"):
            continue
        if not bono_sync_engine.is_appointment_elapsed(a.get("appointment_date"), a.get("appointment_time"), a.get("status"), now_dt=now_dt):
            continue
        ad = str(a.get("appointment_date") or "")[:10]
        if not _matches_period(ad, p_norm, ref_year, ref_month):
            continue
        n_name = a["nutri"] or "Román"
        c_name = a["centro"] or "ANYD"
        srv_low = (a.get("service") or "").lower()
        nts_low = (a.get("notes") or "").lower()
        if "tracius" in srv_low or "tracius" in nts_low:
            c_name = "Tracius"
        elif "catedral" in srv_low:
            c_name = "Catedral"

        cls = classify_consultation(a.get("service"), a.get("modality"), a.get("notes"))
        is_billable = bono_sync_engine.is_billable_appointment(a.get("service"), a.get("status"), a.get("notes"))

        if is_billable and "tracius" in c_name.lower() and cls["modality_kind"] == "presencial":
            tracius_presencial_count += 1

        if centro_f and centro_f not in c_name.lower():
            continue
        if nutri_f and n_name.lower() != nutri_f:
            continue

        # Desglose completo de consultas realizadas (incluyendo entregas de patrón/informativas)
        total_all_consultations += 1
        mk = cls["modality_label"]
        mb = consult_mod_buckets.setdefault(mk, {"label": mk, "kind": cls["modality_kind"], "count": 0})
        mb["count"] += 1
        sk = cls["service_label"]
        sb = consult_srv_buckets.setdefault(sk, {"label": sk, "kind": cls["modality_kind"], "count": 0})
        sb["count"] += 1
        cb = consult_centro_buckets.setdefault(c_name, {"label": c_name, "count": 0})
        cb["count"] += 1

        if not is_billable:
            non_billable_consultations += 1
            continue

        rate = float(rates.get(n_name, DEFAULT_RATE_EUR))
        if n_name not in payout_map:
            payout_map[n_name] = {
                "nutri": n_name,
                "rate_per_consultation": rate,
                "consultations_count": 0,
                "total_payout": 0.0,
            }
        payout_map[n_name]["consultations_count"] += 1
        payout_map[n_name]["total_payout"] = round(payout_map[n_name]["total_payout"] + rate, 2)

        consultations_detail.append({
            "id": a["id"],
            "date": ad,
            "time": a.get("appointment_time") or "",
            "client_name": a.get("client_name") or "",
            "order_id": a.get("order_id") or "Sin bono",
            "tipo_bono": a.get("tipo_bono") or cls["service_label"],
            "service_label": cls["service_label"],
            "centro": c_name,
            "modality": cls["modality_label"],
            "modality_kind": cls["modality_kind"],
            "nutri": n_name,
            "rate": rate,
        })

    nutri_payouts = sorted(payout_map.values(), key=lambda x: (-x["consultations_count"], x["nutri"]))
    total_payout_eur = round(sum(x["total_payout"] for x in nutri_payouts), 2)
    total_consultations = sum(x["consultations_count"] for x in nutri_payouts)

    # 3. Otros ingresos y gastos manuales (contabilidad completa)
    tracius_cfg = get_room_rental_settings(conn, "Tracius")
    tracius_calc = compute_room_rental(
        tracius_presencial_count,
        tracius_cfg["per_consultation_eur"],
        tracius_cfg["round_multiple_eur"],
    )
    mov_rows = [dict(r) for r in conn.execute("""
        SELECT id, movement_type, movement_date, concept, category,
               COALESCE(amount, 0) as amount,
               COALESCE(NULLIF(TRIM(payment_method), ''), 'Transferencia') as payment_method,
               COALESCE(NULLIF(TRIM(centro), ''), 'ANYD') as centro,
               COALESCE(notes, '') as notes
        FROM finance_movements
        ORDER BY movement_date DESC, id DESC
    """).fetchall()]
    conn.close()

    filtered_movements = []
    other_income_total = 0.0
    other_income_count = 0
    manual_expenses_total = 0.0
    manual_expenses_count = 0
    exp_cat_map: Dict[str, Dict[str, Any]] = {}
    inc_cat_map: Dict[str, Dict[str, Any]] = {}

    for m in mov_rows:
        md = (m.get("movement_date") or "")[:10]
        if len(md) >= 4 and md[:4].isdigit():
            years_set.add(int(md[:4]))
        if not _matches_period(md, p_norm, ref_year, ref_month):
            continue
        if centro_f and centro_f not in (m.get("centro") or "").lower():
            continue
        amt = round(float(m.get("amount") or 0.0), 2)
        cat = m.get("category") or "General"
        filtered_movements.append(m)
        if m["movement_type"] == "ingreso":
            other_income_total = round(other_income_total + amt, 2)
            other_income_count += 1
            b = inc_cat_map.setdefault(cat, {"label": cat, "count": 0, "revenue": 0.0})
            b["count"] += 1
            b["revenue"] = round(b["revenue"] + amt, 2)
        else:
            manual_expenses_total = round(manual_expenses_total + amt, 2)
            manual_expenses_count += 1
            b = exp_cat_map.setdefault(cat, {"label": cat, "count": 0, "revenue": 0.0})
            b["count"] += 1
            b["revenue"] = round(b["revenue"] + amt, 2)

    total_income = round(total_revenue + other_income_total, 2)
    total_expenses = round(manual_expenses_total + total_payout_eur, 2)
    net_profit = round(total_income - total_expenses, 2)

    tracius_recorded_amount = 0.0
    for m in filtered_movements:
        if m.get("movement_type") == "gasto" and (
            "tracius" in (m.get("centro") or "").lower()
            or "tracius" in (m.get("concept") or "").lower()
        ) and ("sala" in (m.get("concept") or "").lower() or "alquiler" in (m.get("category") or "").lower()):
            tracius_recorded_amount = round(tracius_recorded_amount + float(m.get("amount") or 0.0), 2)

    return {
        "success": True,
        "filters": {
            "period": p_norm,
            "year": ref_year,
            "month": ref_month,
            "centro": centro,
            "nutri": nutri,
            "available_years": sorted(years_set, reverse=True),
        },
        "room_rental": {
            "centro": "Tracius",
            "consultations_count": tracius_presencial_count,
            "per_consultation_eur": tracius_cfg["per_consultation_eur"],
            "round_multiple_eur": tracius_cfg["round_multiple_eur"],
            "raw_total": tracius_calc["raw_total"],
            "final_total": tracius_calc["final_total"],
            "already_recorded": tracius_recorded_amount > 0,
            "recorded_amount": tracius_recorded_amount,
        },
        "accounting": {
            "bonos_revenue": total_revenue,
            "other_income_total": other_income_total,
            "other_income_count": other_income_count,
            "total_income": total_income,
            "manual_expenses_total": manual_expenses_total,
            "manual_expenses_count": manual_expenses_count,
            "nutri_payout": total_payout_eur,
            "total_expenses": total_expenses,
            "net_profit": net_profit,
            "other_income_by_category": sorted(inc_cat_map.values(), key=lambda x: -x["revenue"]),
            "expenses_by_category": sorted(exp_cat_map.values(), key=lambda x: -x["revenue"]),
            "movements": filtered_movements[:200],
        },
        "bonos_summary": {
            "total_revenue": total_revenue,
            "bonos_count": bonos_count,
            "avg_ticket": avg_ticket,
            "total_sessions_sold": total_sessions_sold,
            "by_payment": _group_bonos("forma_pago"),
            "by_centro": _group_bonos("centro"),
            "by_tipo": _group_bonos("tipo_bono"),
            "monthly_evolution": list(monthly_revenue.values()),
            "items": filtered_bonos[:80],
        },
        "consultations_breakdown": {
            "total_all": total_all_consultations,
            "billable_total": total_consultations,
            "non_billable_total": non_billable_consultations,
            "by_modality": _pack_breakdown_buckets(consult_mod_buckets, total_all_consultations),
            "by_service": _pack_breakdown_buckets(consult_srv_buckets, total_all_consultations),
            "by_centro": _pack_breakdown_buckets(consult_centro_buckets, total_all_consultations),
        },
        "nutri_payouts": {
            "total_consultations": total_consultations,
            "total_payout": total_payout_eur,
            "rates": rates,
            "by_nutri": nutri_payouts,
            "consultations": consultations_detail[:250],
        },
    }
