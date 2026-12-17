"""Motor de control económico de bonos y liquidación de consultas a nutricionistas."""
from datetime import date, datetime
import sqlite3
from typing import Any, Dict, List, Optional

import bono_sync_engine


DEFAULT_RATE_EUR = 30.0


def ensure_finance_schema(conn: sqlite3.Connection) -> None:
    """Asegura la tabla nutri_rates en SQLite."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS nutri_rates (
            nutri TEXT PRIMARY KEY,
            rate_per_consultation REAL NOT NULL DEFAULT 30.0,
            updated_at TEXT
        )
    """)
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


def _matches_period(iso_date: str, period: str, year: int, month: int) -> bool:
    d = (iso_date or "").strip()[:10]
    if len(d) < 4:
        return period == "all"
    if period == "all":
        return True
    if period == "year":
        return d.startswith(f"{year:04d}-")
    return d.startswith(f"{year:04d}-{month:02d}")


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
    conn.close()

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
    for a in appts_rows:
        if not bono_sync_engine.is_billable_appointment(a.get("service"), a.get("status"), a.get("notes")):
            continue
        if not bono_sync_engine.is_appointment_elapsed(a.get("appointment_date"), a.get("appointment_time"), a.get("status"), now_dt=now_dt):
            continue
        ad = str(a.get("appointment_date") or "")[:10]
        if not _matches_period(ad, p_norm, ref_year, ref_month):
            continue
        n_name = a["nutri"] or "Román"
        c_name = a["centro"] or "ANYD"
        if centro_f and centro_f not in c_name.lower():
            continue
        if nutri_f and n_name.lower() != nutri_f:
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
            "tipo_bono": a.get("tipo_bono") or (a.get("service") or "Consulta"),
            "centro": c_name,
            "modality": a.get("modality") or "Presencial",
            "nutri": n_name,
            "rate": rate,
        })

    nutri_payouts = sorted(payout_map.values(), key=lambda x: (-x["consultations_count"], x["nutri"]))
    total_payout_eur = round(sum(x["total_payout"] for x in nutri_payouts), 2)
    total_consultations = sum(x["consultations_count"] for x in nutri_payouts)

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
        "nutri_payouts": {
            "total_consultations": total_consultations,
            "total_payout": total_payout_eur,
            "rates": rates,
            "by_nutri": nutri_payouts,
            "consultations": consultations_detail[:250],
        },
    }
