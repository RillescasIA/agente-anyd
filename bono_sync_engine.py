# -*- coding: utf-8 -*-
"""
=============================================================================
MOTOR DE SINCRONIZACIÓN DE CONSULTAS UTILIZADAS EN BONOS · AGENTE ANYD
Román Illescas Quiroga (Col. MAD00274)
=============================================================================
Vincula y descuenta automáticamente como consultas utilizadas en cada bono
todas las citas procedentes de:
  1. Reservio (sync_reservio_feed.py)
  2. Gestor de citas del Agente (/api/manual-booking, /api/book-appointment)

Garantiza idempotencia total:
- Nunca descuenta dos veces la misma cita ni la misma fecha ya anotada en Excel.
- Ignora citas canceladas y sesiones informativas gratuitas.
- Respeta la coherencia temporal (purchase_date <= appointment_date + 10d).
- Actualiza SQLite (appointments.bono_id, bonos.used_sessions, bonos.status)
  y firma automáticamente la fecha en Excel ('Bonos activos' -> 'Bonos agotados').
=============================================================================
"""

import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta
import openpyxl

import excel_manager

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "anyd_booking.db"))


def get_db_path():
    return os.environ.get("DB_PATH", DB_PATH)


def normalize_person_name(name: str) -> str:
    """Normaliza nombres quitando acentos, sufijos '/comprador' y puntuación."""
    if not name:
        return ""
    s = re.sub(r"\s*[/\-].*$", "", str(name)).strip().lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def names_match(name_a: str, name_b: str) -> bool:
    """Empareja dos nombres de deportista de forma fiable sin falsos positivos."""
    na = normalize_person_name(name_a)
    nb = normalize_person_name(name_b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta = [t for t in na.split() if len(t) >= 2]
    tb = [t for t in nb.split() if len(t) >= 2]
    if len(ta) >= 2 and len(tb) >= 2:
        # Coincidencia de nombre + primer apellido (o todos los tokens del más corto incluidos en el más largo)
        shorter, longer = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
        if shorter[0] == longer[0] and all(t in longer for t in shorter):
            return True
    return False


def iso_to_ddmmyyyy(date_str: str) -> str:
    s = str(date_str or "").strip()[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%d/%m/%Y")
    except Exception:
        return s


def parse_iso_date(date_str: str):
    s = str(date_str or "").strip()[:10]
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except Exception:
        return None


def _load_excel_existing_dates_by_order(excel_path=None):
    """
    Lee del Excel las fechas (DD/MM/YYYY) ya anotadas en Consulta 1..6 por cada Nº Pedido
    y por nombre normalizado, para evitar contar dos veces sesiones ya firmadas en Excel.
    """
    target = excel_path or os.environ.get("EXCEL_PATH", excel_manager.EXCEL_PATH)
    dates_by_order = {}
    dates_by_name = {}
    if not target or not os.path.exists(target):
        return dates_by_order, dates_by_name

    wb = None
    try:
        wb = openpyxl.load_workbook(target, data_only=True, read_only=True)
        for sh_name in ("Bonos activos", "Bonos agotados"):
            if sh_name not in wb.sheetnames:
                continue
            sh = wb[sh_name]
            for row in sh.iter_rows(min_row=2, max_col=16, values_only=True):
                if not row or len(row) < 10:
                    continue
                nombre = str(row[1] or "").strip()
                oid = excel_manager.normalize_order_id(row[4])
                found_dates = set()
                for c_idx in range(9, min(15, len(row))):
                    val = str(row[c_idx] or "").strip()
                    if not val:
                        continue
                    m = re.search(r"(\d{1,2}/\d{1,2}/\d{2,4})", val)
                    if m:
                        parts = m.group(1).split("/")
                        d_norm = f"{int(parts[0]):02d}/{int(parts[1]):02d}/{parts[2] if len(parts[2]) == 4 else '20' + parts[2]}"
                        found_dates.add(d_norm)
                if found_dates:
                    if oid and oid != "--":
                        dates_by_order.setdefault(oid, set()).update(found_dates)
                    n_norm = normalize_person_name(nombre)
                    if n_norm:
                        dates_by_name.setdefault(n_norm, set()).update(found_dates)
    except Exception as e:
        print(f"[BONO SYNC] Aviso leyendo fechas de Excel: {e}")
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass
    return dates_by_order, dates_by_name


def is_appointment_elapsed(appointment_date: str, appointment_time: str = None, status: str = None, now_dt: datetime = None) -> bool:
    """Regla ANyD: una sesión no se considera usada hasta que pasa el día y la hora de la consulta (o se marca Completada)."""
    if str(status or "").strip().lower() == "completada":
        return True
    d = parse_iso_date(appointment_date)
    if not d:
        return False
    now = now_dt or datetime.now()
    hh, mm = 23, 59
    t_str = str(appointment_time or "").strip()
    m = re.match(r'^(\d{1,2}):(\d{2})', t_str)
    if m:
        try:
            cand_h, cand_m = int(m.group(1)), int(m.group(2))
            if 0 <= cand_h <= 23 and 0 <= cand_m <= 59:
                hh, mm = cand_h, cand_m
        except Exception:
            pass
    appt_dt = datetime(d.year, d.month, d.day, hh, mm)
    return now >= appt_dt


def is_billable_appointment(service: str, status: str, notes: str) -> bool:
    """Determina si una cita debe descontar consulta de un bono."""
    st = (status or "").strip().lower()
    if st in ("cancelada", "cancelled", "no asistió", "no asistio"):
        return False
    srv = (service or "").strip().lower()
    if (
        "informativa" in srv
        or "bloqueo" in srv
        or "congreso" in srv
        or "entrega de patrón" in srv
        or "entrega de patron" in srv
    ):
        return False
    nts = (notes or "").strip().lower()
    if "no consume bono" in nts or "sesión informativa" in nts or "sesion informativa" in nts:
        return False
    return True


def reconcile_appointments_to_bonos(db_path=None, sync_to_excel=False):
    """
    Cruza TODAS las citas válidas (Reservio + Gestor de citas del agente) sin bono asignado
    con los bonos activos de cada deportista y las marca automáticamente como consultas
    utilizadas en SQLite y en Excel.

    Retorna un resumen detallado con las sesiones recién descontadas.
    """
    conn = sqlite3.connect(db_path or get_db_path())
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()

    # Cargar fechas ya existentes en Excel para evitar doble conteo
    xl_dates_by_order, xl_dates_by_name = _load_excel_existing_dates_by_order()

    # Cargar todos los bonos (priorizando los más antiguos primero - FIFO)
    cursor.execute("""
        SELECT b.id, b.order_id, b.client_id, b.client_name,
               COALESCE(NULLIF(b.client_email, ''), c.email, '') as client_email,
               b.tipo_bono, b.total_sessions, b.used_sessions, b.purchase_date,
               b.status, b.nutri
        FROM bonos b
        LEFT JOIN clients c ON b.client_id = c.id
        ORDER BY COALESCE(NULLIF(b.purchase_date, ''), '2000-01-01') ASC, b.id ASC
    """)
    bonos = [dict(r) for r in cursor.fetchall()]

    # Cargar beneficiarios de bonos compartidos
    beneficiaries_by_bono = {}
    try:
        cursor.execute("""
            SELECT bb.bono_id, bb.client_id, bb.client_name,
                   COALESCE(NULLIF(bb.client_email, ''), c.email, '') as client_email
            FROM bono_beneficiaries bb
            LEFT JOIN clients c ON bb.client_id = c.id
        """)
        for br in cursor.fetchall():
            beneficiaries_by_bono.setdefault(br["bono_id"], []).append({
                "client_id": br["client_id"],
                "raw_name": br["client_name"] or "",
                "norm_name": normalize_person_name(br["client_name"]),
                "email": (br["client_email"] or "").strip().lower(),
            })
    except sqlite3.OperationalError:
        pass

    # Cargar fechas ya vinculadas a cada bono desde appointments
    cursor.execute("""
        SELECT id, bono_id, client_id, client_name, client_email,
               appointment_date, appointment_time, service, status, notes
        FROM appointments
        WHERE status != 'Cancelada'
        ORDER BY appointment_date ASC, appointment_time ASC, id ASC
    """)
    all_appts = [dict(r) for r in cursor.fetchall()]

    linked_dates_by_bono = {}
    for a in all_appts:
        if a["bono_id"]:
            d_ddmm = iso_to_ddmmyyyy(a["appointment_date"])
            linked_dates_by_bono.setdefault(a["bono_id"], set()).add(d_ddmm)

    # Preparar tracking en memoria de cada bono
    for b in bonos:
        oid = excel_manager.normalize_order_id(b["order_id"])
        b["_oid"] = oid
        b["_norm_name"] = normalize_person_name(b["client_name"])
        b["_email"] = (b["client_email"] or "").strip().lower()
        b["_pdate"] = parse_iso_date(b["purchase_date"])
        b["_tot"] = int(b["total_sessions"] or 3)
        b["_used"] = int(b["used_sessions"] or 0)
        b["_beneficiaries"] = beneficiaries_by_bono.get(b["id"], [])
        b["_known_dates"] = set(linked_dates_by_bono.get(b["id"], set()))
        if oid in xl_dates_by_order:
            b["_known_dates"].update(xl_dates_by_order[oid])
        elif b["_norm_name"] in xl_dates_by_name and len(b["_known_dates"]) == 0:
            # Solo como respaldo si no hay order_id en Excel
            pass

    newly_linked = []
    excel_batch_records = []
    excel_signed_count = 0
    bonos_exhausted_count = 0

    now_dt = datetime.now()
    for a in all_appts:
        if a["bono_id"] is not None:
            continue
        if not is_billable_appointment(a.get("service"), a.get("status"), a.get("notes")):
            continue

        appt_date = parse_iso_date(a.get("appointment_date"))
        if not appt_date:
            continue
        # Regla ANyD: no imputar consulta hasta que pase el día y la hora (o si se marca completada manualmente)
        if not is_appointment_elapsed(a.get("appointment_date"), a.get("appointment_time"), a.get("status"), now_dt=now_dt):
            continue

        a_cid = a.get("client_id")
        a_email = (a.get("client_email") or "").strip().lower()
        a_name = a.get("client_name") or ""
        appt_ddmm = iso_to_ddmmyyyy(a["appointment_date"])

        # Buscar el bono más antiguo compatible que aún tenga sesiones libres (o cuya fecha ya figure en Excel)
        matched_bono = None
        for b in bonos:
            # Coincidencia de deportista (titular o beneficiario compartido)
            person_ok = False
            if a_cid and b["client_id"] and a_cid == b["client_id"]:
                person_ok = True
            elif a_email and b["_email"] and a_email == b["_email"]:
                person_ok = True
            elif names_match(a_name, b["client_name"]):
                person_ok = True
            else:
                for ben in b.get("_beneficiaries", []):
                    if a_cid and ben["client_id"] and a_cid == ben["client_id"]:
                        person_ok = True
                        break
                    if a_email and ben["email"] and a_email == ben["email"]:
                        person_ok = True
                        break
                    if ben["raw_name"] and names_match(a_name, ben["raw_name"]):
                        person_ok = True
                        break

            if not person_ok:
                continue

            # Coherencia temporal: la cita no puede ser más de 10 días anterior a la compra del bono
            if b["_pdate"] and appt_date < (b["_pdate"] - timedelta(days=10)):
                continue

            # Si la fecha ya figuraba en el Excel de este bono, vincular sin incrementar de más
            already_in_excel_or_bono = appt_ddmm in b["_known_dates"]
            if already_in_excel_or_bono:
                matched_bono = b
                break

            # Si tiene saldo disponible y está activo
            if b["status"] == "Activo" and b["_used"] < b["_tot"]:
                matched_bono = b
                break

        if not matched_bono:
            continue

        already_counted = appt_ddmm in matched_bono["_known_dates"]

        # 1. Vincular la cita al bono
        cursor.execute("UPDATE appointments SET bono_id = ? WHERE id = ?", (matched_bono["id"], a["id"]))
        matched_bono["_known_dates"].add(appt_ddmm)

        # 2. Si era una consulta nueva (no contabilizada aún en el bono/Excel), marcarla como utilizada
        incremented = False
        if not already_counted and matched_bono["_used"] < matched_bono["_tot"]:
            matched_bono["_used"] += 1
            incremented = True
            new_status = "Completado" if matched_bono["_used"] >= matched_bono["_tot"] else "Activo"
            matched_bono["status"] = new_status
            if new_status == "Completado":
                bonos_exhausted_count += 1

            cursor.execute("""
                UPDATE bonos
                SET used_sessions = ?, status = ?
                WHERE id = ?
            """, (matched_bono["_used"], new_status, matched_bono["id"]))

        # 3. Encolar para firma en lote en Excel (1 sola apertura/guardado)
        if sync_to_excel and incremented:
            excel_batch_records.append({
                "n_pedido": matched_bono["order_id"],
                "nombre": matched_bono["client_name"],
                "date_str": appt_ddmm,
                "nutri": matched_bono.get("nutri") or "Román"
            })

        source_label = "Reservio" if "reservio" in (a.get("notes") or "").lower() else "Agenda"
        newly_linked.append({
            "appointment_id": a["id"],
            "bono_id": matched_bono["id"],
            "order_id": matched_bono["order_id"],
            "client_name": matched_bono["client_name"],
            "appointment_date": a["appointment_date"],
            "appointment_time": a.get("appointment_time") or "",
            "used_sessions": matched_bono["_used"],
            "total_sessions": matched_bono["_tot"],
            "remaining_sessions": max(0, matched_bono["_tot"] - matched_bono["_used"]),
            "status": matched_bono["status"],
            "incremented": incremented,
            "excel_signed": bool(sync_to_excel and incremented),
            "source": source_label
        })

    conn.commit()
    conn.close()

    if sync_to_excel and excel_batch_records:
        try:
            excel_signed_count = excel_manager.record_consultations_batch_in_excel(excel_batch_records)
        except Exception as e:
            print(f"[BONO SYNC EXCEL BATCH AVISO] {e}")

    consumed_list = [x for x in newly_linked if x["incremented"]]
    return {
        "linked_count": len(newly_linked),
        "consumed_count": len(consumed_list),
        "excel_signed_count": excel_signed_count,
        "bonos_exhausted_count": bonos_exhausted_count,
        "details": newly_linked,
        "consumed_details": consumed_list,
    }


def consume_session_for_direct_booking(conn, bono_id: int, appointment_date: str, nutri: str = "Román", sync_to_excel: bool = False, appointment_time: str = None):
    """
    Descuenta inmediatamente 1 consulta del bono al agendar una cita desde el gestor de citas
    del agente (/api/manual-booking) o desde el portal (/api/book-appointment), y firma la fecha en Excel.
    """
    if not bono_id:
        return None
    cursor = conn.cursor()
    cursor.execute("SELECT id, order_id, client_name, total_sessions, used_sessions, status, nutri FROM bonos WHERE id = ?", (bono_id,))
    bono = cursor.fetchone()
    if not bono:
        return None

    tot = int(bono["total_sessions"] or 3)
    curr_used = int(bono["used_sessions"] or 0)
    if not is_appointment_elapsed(appointment_date, appointment_time):
        # Regla ANyD: cita futura reservada no consume/completa el bono hasta pasar su fecha y hora
        return {
            "bono_id": bono_id,
            "order_id": bono["order_id"],
            "used_sessions": curr_used,
            "total_sessions": tot,
            "remaining_sessions": max(0, tot - curr_used),
            "status": bono["status"],
            "excel_signed": False,
            "deferred_until_date": appointment_date,
        }

    new_used = min(tot, curr_used + 1)
    new_status = "Completado" if new_used >= tot else "Activo"

    cursor.execute("UPDATE bonos SET used_sessions = ?, status = ? WHERE id = ?", (new_used, new_status, bono_id))

    excel_ok = False
    if sync_to_excel:
        try:
            date_ddmm = iso_to_ddmmyyyy(appointment_date)
            excel_ok, _ = excel_manager.record_consultation_in_excel(
                n_pedido=bono["order_id"],
                nombre=bono["client_name"],
                date_str=date_ddmm,
                nutri=bono["nutri"] or nutri or "Román"
            )
        except Exception as e:
            print(f"[BONO BOOKING EXCEL AVISO] {e}")

    return {
        "bono_id": bono_id,
        "order_id": bono["order_id"],
        "used_sessions": new_used,
        "total_sessions": tot,
        "remaining_sessions": max(0, tot - new_used),
        "status": new_status,
        "excel_signed": excel_ok
    }
