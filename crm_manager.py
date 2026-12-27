# -*- coding: utf-8 -*-
"""
=============================================================================
CRM MANAGER · CONTROL Y ALTA AUTOMÁTICA DE CLIENTES POR BONO
Agente ANyD Nutricionistas · Román Illescas Quiroga (Col. MAD00274)
=============================================================================
Garantiza que ningún bono quede huérfano y que todo comprador sea dado de alta
o verificado automáticamente en la base de datos de pacientes (clients).
=============================================================================
"""

import re
import sqlite3
import unicodedata
from datetime import datetime
from typing import Optional, Tuple, Dict, Any

# Lista de nombres propios compuestos habituales en España (sin tildes para búsqueda normalizada)
COMPOUND_SPANISH_NAMES = [
    "juan carlos", "jose carlos", "jose joaquin", "jose antonio", "jose manuel", "jose luis",
    "jose maria", "juan antonio", "juan jose", "juan manuel", "juan luis", "miguel angel",
    "maria del carmen", "maria carmen", "maria del pilar", "maria pilar", "maria dolores",
    "maria teresa", "maria jose", "maria isabel", "maria luisa", "maria jesus", "maria angeles",
    "maria fe", "ana maria", "ana belen", "ana isabel", "francisco javier", "francisco jose",
    "francisco de paula", "victor manuel", "luis miguel", "carlos alberto", "angel luis",
    "pedro jose", "pedro antonio"
]

SPANISH_LOWER_PARTICLES = {"de", "del", "la", "las", "los", "y", "e", "da", "do", "dos", "das"}


def format_spanish_name(name: Optional[str]) -> str:
    """Normaliza nombres y apellidos a Title Case español (sin todo MAYÚSCULAS ni todo minúsculas)."""
    clean = re.sub(r"\s+", " ", (name or "").strip())
    if not clean:
        return ""
    words = clean.split(" ")
    formatted = []
    for idx, w in enumerate(words):
        parts = w.split("-")
        cap_parts = []
        for p_idx, part in enumerate(parts):
            low = part.lower()
            if idx > 0 and p_idx == 0 and low in SPANISH_LOWER_PARTICLES:
                cap_parts.append(low)
            elif low:
                cap_parts.append(low[0].upper() + low[1:])
        formatted.append("-".join(cap_parts))
    return " ".join(formatted)


def strip_accents(text: str) -> str:
    """Elimina tildes y diacríticos para comparaciones robustas."""
    if not text:
        return ""
    return "".join(
        c for c in unicodedata.normalize("NFD", text)
        if unicodedata.category(c) != "Mn"
    )

def normalize_phone(phone: Optional[str]) -> str:
    """Extrae los últimos 9 dígitos numéricos del teléfono para búsqueda uniforme."""
    if not phone:
        return ""
    digits = re.sub(r"[^0-9]", "", str(phone))
    return digits[-9:] if len(digits) >= 9 else digits

def split_spanish_fullname(fullname: str) -> Tuple[str, str]:
    """
    Separa de forma inteligente el nombre de pila y los apellidos en el contexto español.
    Respeta nombres compuestos como 'José Joaquín', 'María del Carmen', etc.
    """
    clean = re.sub(r"\s+", " ", (fullname or "").strip())
    # Eliminar posibles notas entre corchetes o tras guión largo
    clean = re.sub(r"\s*[-/].*$", "", clean).strip()

    if not clean:
        return ("", "")

    unaccented_lower = strip_accents(clean).lower()

    # Comprobar nombres compuestos
    for c_name in COMPOUND_SPANISH_NAMES:
        if unaccented_lower.startswith(c_name + " ") or unaccented_lower == c_name:
            fname = clean[:len(c_name)].strip()
            lname = clean[len(c_name):].strip()
            return (fname, lname)

    parts = clean.split(" ")
    if len(parts) == 1:
        return (parts[0], "")
    else:
        return (parts[0], " ".join(parts[1:]))

def _meaningful_tokens(text: str) -> list:
    norm = strip_accents(re.sub(r"\s+", " ", (text or "").strip())).lower()
    return [t for t in re.split(r"[\s\-]+", norm) if len(t) > 1 and t not in SPANISH_LOWER_PARTICLES]


def names_compatible(name_a: Optional[str], name_b: Optional[str]) -> bool:
    """Comprueba si dos nombres completos españoles corresponden razonablemente a la misma persona.
    Evita falsos positivos por nombres compuestos compartidos (ej. 'Miguel Angel Velasco' vs 'Miguel Angel Viñas')."""
    if not name_a or not name_b:
        return False
    na = re.sub(r"\s+", " ", strip_accents(name_a).lower()).strip()
    nb = re.sub(r"\s+", " ", strip_accents(name_b).lower()).strip()
    if not na or not nb:
        return False
    if na == nb:
        return True

    fn_a, ln_a = split_spanish_fullname(name_a)
    fn_b, ln_b = split_spanish_fullname(name_b)
    fn_a_toks = _meaningful_tokens(fn_a)
    fn_b_toks = _meaningful_tokens(fn_b)
    ln_a_toks = _meaningful_tokens(ln_a)
    ln_b_toks = _meaningful_tokens(ln_b)

    # Ambos deben tener nombre y al menos un apellido para hacer matching aproximado
    if not fn_a_toks or not fn_b_toks or not ln_a_toks or not ln_b_toks:
        return False

    # Nombre de pila compatible (exacto, o uno simple que coincide con la 1ª palabra del compuesto)
    if fn_a_toks != fn_b_toks:
        if not (fn_a_toks[0] == fn_b_toks[0] and (len(fn_a_toks) == 1 or len(fn_b_toks) == 1)):
            return False

    # Apellidos: debe haber coincidencia exacta de palabra y sin contradicción (uno subconjunto del otro)
    set_a, set_b = set(ln_a_toks), set(ln_b_toks)
    if not (set_a & set_b):
        return False
    return set_a.issubset(set_b) or set_b.issubset(set_a)


def _find_existing_client_row(cursor, client_name: str, email: Optional[str] = None, phone: Optional[str] = None):
    """Busca un cliente existente por email, nombre exacto, teléfono o nombre aproximado seguro. Retorna (row, match_reason)."""
    c_name_clean = re.sub(r"\s+", " ", (client_name or "").strip())
    email_clean = (email or "").strip().lower()
    phone_norm = normalize_phone((phone or "").strip())

    if email_clean:
        cursor.execute("SELECT id, firstname, lastname, fullname, email, phone FROM clients WHERE LOWER(email) = LOWER(?)", (email_clean,))
        row = cursor.fetchone()
        if row:
            return row, "email"

    if c_name_clean:
        cursor.execute("SELECT id, firstname, lastname, fullname, email, phone FROM clients WHERE LOWER(fullname) = LOWER(?)", (c_name_clean,))
        row = cursor.fetchone()
        if row:
            return row, "nombre exacto"

        c_name_norm = re.sub(r"\s+", " ", strip_accents(c_name_clean).lower()).strip()
        cursor.execute("SELECT id, firstname, lastname, fullname, email, phone FROM clients WHERE fullname IS NOT NULL AND fullname != ''")
        all_clients = cursor.fetchall()
        for r in all_clients:
            r_norm = re.sub(r"\s+", " ", strip_accents(r["fullname"] or "").lower()).strip()
            if r_norm and r_norm == c_name_norm:
                return r, "nombre exacto"
    else:
        all_clients = None

    if phone_norm and len(phone_norm) == 9:
        cursor.execute("SELECT id, firstname, lastname, fullname, email, phone FROM clients WHERE phone IS NOT NULL AND phone != ''")
        for r in cursor.fetchall():
            if normalize_phone(r["phone"]) == phone_norm:
                return r, "teléfono"

    if c_name_clean:
        if all_clients is None:
            cursor.execute("SELECT id, firstname, lastname, fullname, email, phone FROM clients WHERE fullname IS NOT NULL AND fullname != ''")
            all_clients = cursor.fetchall()
        for cand in all_clients:
            if not names_compatible(c_name_clean, cand["fullname"] or ""):
                continue
            cand_email = (cand["email"] or "").strip().lower()
            cand_phone = normalize_phone(cand["phone"])
            # No fusionar por nombre aproximado si ambos tienen email o teléfono distintos
            if email_clean and cand_email and email_clean != cand_email:
                continue
            if phone_norm and len(phone_norm) == 9 and cand_phone and len(cand_phone) == 9 and phone_norm != cand_phone:
                continue
            return cand, "nombre aproximado"

    return None, ""


def repair_mismatched_bono_clients(conn: sqlite3.Connection) -> list:
    """Repara de forma idempotente vínculos erróneos históricos entre bonos y clientes."""
    changes = []
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    # 1) Bono #26401 (Miguel Ángel Velasco Andrino) cruzado erróneamente con Miguel Ángel Viñas
    bono_velasco = cur.execute(
        "SELECT id, order_id, client_id, client_name, client_email, client_phone, purchase_date FROM bonos WHERE order_id = '26401'"
    ).fetchone()
    if bono_velasco:
        # Limpiar cualquier fila de 'Miguel Angel Viñas' contaminada con el email/teléfono de Velasco
        for row in cur.execute("SELECT id, fullname, email, phone FROM clients WHERE LOWER(fullname) LIKE '%miguel%'").fetchall():
            fn_norm = strip_accents(row["fullname"] or "").lower()
            if "vinas" in fn_norm and "velasco" not in fn_norm:
                upd_cols, upd_vals = [], []
                if (row["email"] or "").strip().lower() == "mavelascoa@gmail.com":
                    upd_cols.append("email = NULL")
                if normalize_phone(row["phone"]) == "660098246":
                    upd_cols.append("phone = ''")
                if upd_cols:
                    upd_vals.append(row["id"])
                    cur.execute(f"UPDATE clients SET {', '.join(upd_cols)} WHERE id = ?", upd_vals)
                    changes.append(f"Limpiado contacto erróneo en cliente #{row['id']} ({row['fullname']})")

        # Buscar o crear ficha real de Miguel Ángel Velasco Andrino
        velasco_row = cur.execute(
            "SELECT id, fullname FROM clients WHERE LOWER(fullname) LIKE '%velasco%'"
        ).fetchone()
        if velasco_row:
            velasco_id = velasco_row["id"]
        else:
            cur.execute("""
                INSERT INTO clients (firstname, lastname, fullname, email, phone, address, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                "Miguel Ángel",
                "Velasco Andrino",
                "Miguel Ángel Velasco Andrino",
                "mavelascoa@gmail.com",
                "660098246",
                "",
                "Alta corregida automáticamente para bono #26401 (Deportiva 5)",
                (bono_velasco["purchase_date"] or "2026-12-16")[:10] + " 00:00:00",
            ))
            velasco_id = cur.lastrowid
            changes.append(f"Creado cliente #{velasco_id} (Miguel Ángel Velasco Andrino)")

        if bono_velasco["client_id"] != velasco_id:
            cur.execute(
                "UPDATE bonos SET client_id = ?, client_name = ? WHERE id = ?",
                (velasco_id, "Miguel Ángel Velasco Andrino", bono_velasco["id"]),
            )
            changes.append(f"Revinculado bono #26401 al cliente #{velasco_id}")

        cur.execute(
            "UPDATE appointments SET client_id = ? WHERE bono_id = ? AND (client_id IS NULL OR client_id != ?)",
            (velasco_id, bono_velasco["id"], velasco_id),
        )
        if cur.rowcount:
            changes.append(f"Revinculadas {cur.rowcount} cita(s) del bono #26401 al cliente #{velasco_id}")

    # 2) Bono #26135 (Sergio Torrado Rubio) vinculado erróneamente a 'Cliente Pedido #27822422'
    bono_sergio = cur.execute(
        "SELECT id, client_id, client_name FROM bonos WHERE order_id = '26135'"
    ).fetchone()
    if bono_sergio and bono_sergio["client_id"]:
        linked_cl = cur.execute("SELECT id, fullname FROM clients WHERE id = ?", (bono_sergio["client_id"],)).fetchone()
        if linked_cl and (linked_cl["fullname"] or "").lower().startswith("cliente pedido"):
            sergio_cl = cur.execute(
                "SELECT id FROM clients WHERE LOWER(fullname) = LOWER('Sergio Torrado Rubio')"
            ).fetchone()
            if sergio_cl:
                cur.execute("UPDATE bonos SET client_id = ? WHERE id = ?", (sergio_cl["id"], bono_sergio["id"]))
                cur.execute(
                    "UPDATE appointments SET client_id = ? WHERE bono_id = ? AND client_id = ?",
                    (sergio_cl["id"], bono_sergio["id"], linked_cl["id"]),
                )
                changes.append(f"Revinculado bono #26135 a Sergio Torrado Rubio (#{sergio_cl['id']})")

    if changes:
        conn.commit()
    return changes


def find_existing_client_preview(conn: sqlite3.Connection, client_name: str, email: Optional[str] = None, phone: Optional[str] = None) -> Dict[str, Any]:
    """Comprueba sin modificar la BD si el comprador/paciente ya existe en clients."""
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    row, reason = _find_existing_client_row(cursor, client_name, email, phone)
    if row:
        return {
            "client_exists": True,
            "existing_client_id": row["id"],
            "existing_client_name": row["fullname"] or "",
            "match_reason": reason,
        }
    return {
        "client_exists": False,
        "existing_client_id": None,
        "existing_client_name": "",
        "match_reason": "",
    }


def find_or_create_client_for_bono(
    conn: sqlite3.Connection,
    client_name: str,
    email: Optional[str] = None,
    phone: Optional[str] = None,
    address: Optional[str] = None,
    order_id: Optional[str] = None,
    tipo_bono: Optional[str] = None
) -> Tuple[int, bool, str]:
    """
    Comprueba si el cliente ya está dado de alta en la tabla 'clients'.
    Si no está dado de alta, lo registra automáticamente con los datos del bono.
    
    Retorna: (client_id, was_created, mensaje)
    """
    cursor = conn.cursor()
    c_name_clean = format_spanish_name(client_name)
    email_clean = (email or "").strip().lower()
    phone_clean = (phone or "").strip()

    existing_client, _ = _find_existing_client_row(cursor, c_name_clean, email_clean, phone_clean)

    # --- SI EL CLIENTE YA EXISTE ---
    if existing_client:
        c_id = existing_client["id"]
        # Enriquecer datos que estuvieran vacíos
        needs_update = False
        updates = []
        params = []

        if not existing_client["email"] and email_clean:
            updates.append("email = ?")
            params.append(email_clean)
            needs_update = True

        if not existing_client["phone"] and phone_clean:
            updates.append("phone = ?")
            params.append(phone_clean)
            needs_update = True

        if needs_update:
            params.append(c_id)
            cursor.execute(f"UPDATE clients SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()

        return (c_id, False, f"Cliente existente verificado (ID: {c_id})")

    # --- SI EL CLIENTE NO EXISTE: DAR DE ALTA AUTOMÁTICAMENTE ---
    fname, lname = split_spanish_fullname(c_name_clean)
    today_note = f"Alta automática al registrar bono #{order_id or 'S/N'}"
    if tipo_bono:
        today_note += f" ({tipo_bono})"
    today_note += f" el {datetime.now().strftime('%d/%m/%Y %H:%M')}"

    cursor.execute("""
        INSERT INTO clients (firstname, lastname, fullname, email, phone, address, note)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        fname,
        lname,
        c_name_clean,
        email_clean if email_clean else None,
        phone_clean if phone_clean else None,
        address if address else None,
        today_note
    ))
    new_client_id = cursor.lastrowid
    conn.commit()

    return (new_client_id, True, f"Nuevo cliente dado de alta automáticamente (ID: {new_client_id})")

def auto_link_bono_to_pending_appointment(
    conn: sqlite3.Connection,
    client_id: int,
    bono_id: int,
    order_id: str,
    client_name: str
) -> Optional[Dict[str, Any]]:
    """
    Si el deportista tenía alguna consulta en estado 'Pendiente de Bono',
    vincula automáticamente este nuevo bono a esa consulta, la marca como 'Completada'
    y descuenta la primera sesión en el bono (used_sessions = 1).
    """
    cursor = conn.cursor()

    # Buscar la cita más reciente o próxima pendiente de bono para este cliente
    cursor.execute("""
        SELECT id, appointment_date, appointment_time, modality, service 
        FROM appointments 
        WHERE (client_id = ? OR LOWER(client_name) = LOWER(?))
          AND status = 'Pendiente de Bono'
        ORDER BY appointment_date DESC
        LIMIT 1
    """, (client_id, client_name.strip()))
    pending_appt = cursor.fetchone()

    if not pending_appt:
        return None

    appt_id = pending_appt["id"]

    # 1. Asociar el bono a la cita y completarla
    cursor.execute("""
        UPDATE appointments 
        SET bono_id = ?, status = 'Completada' 
        WHERE id = ?
    """, (bono_id, appt_id))

    # 2. Imputar 1 sesión al bono recién creado
    cursor.execute("SELECT total_sessions, used_sessions FROM bonos WHERE id = ?", (bono_id,))
    bono_row = cursor.fetchone()
    if bono_row:
        new_used = bono_row["used_sessions"] + 1
        new_status = "Completado" if new_used >= bono_row["total_sessions"] else "Activo"
        cursor.execute("UPDATE bonos SET used_sessions = ?, status = ? WHERE id = ?", (new_used, new_status, bono_id))

    conn.commit()

    return {
        "appointment_id": appt_id,
        "date": pending_appt["appointment_date"],
        "time": pending_appt["appointment_time"],
        "message": f"Consulta del {pending_appt['appointment_date']} regularizada automáticamente con el bono #{order_id}."
    }


def next_bono_order_code(cursor: sqlite3.Cursor) -> str:
    """Devuelve el siguiente código numérico libre para un bono (fallback 25784)."""
    cursor.execute("SELECT MAX(CAST(order_id AS INTEGER)) FROM bonos WHERE order_id GLOB '[0-9]*'")
    row = cursor.fetchone()
    max_id = row[0] if (row and row[0]) else 25783
    return str(int(max_id) + 1)


def _fetch_client_bono_rows(cursor: sqlite3.Cursor, client_id: int) -> List[Dict[str, Any]]:
    """Devuelve todos los bonos asociados a un cliente (propios y compartidos), más reciente primero."""
    try:
        cursor.execute("""
            SELECT DISTINCT b.*
            FROM bonos b
            LEFT JOIN bono_beneficiaries bb ON bb.bono_id = b.id
            WHERE b.client_id = ? OR bb.client_id = ?
            ORDER BY COALESCE(NULLIF(b.purchase_date, ''), '1970-01-01') DESC, b.id DESC
        """, (client_id, client_id))
    except sqlite3.OperationalError:
        cursor.execute("""
            SELECT * FROM bonos
            WHERE client_id = ?
            ORDER BY COALESCE(NULLIF(purchase_date, ''), '1970-01-01') DESC, id DESC
        """, (client_id,))
    return [dict(r) for r in cursor.fetchall()]


def _pick_current_bono_id(rows: List[Dict[str, Any]]) -> Optional[int]:
    """Prioriza el último bono activo con sesiones disponibles; si no hay, el más reciente."""
    if not rows:
        return None
    for r in rows:
        status = str(r.get("status") or "").strip().lower()
        tot = int(r.get("total_sessions") or 0)
        used = int(r.get("used_sessions") or 0)
        if status == "activo" and used < tot:
            return r.get("id")
    return rows[0].get("id")


def sync_client_active_bono(conn: sqlite3.Connection, client_id: Optional[int]) -> Optional[int]:
    """Actualiza clients.active_bono_id al último bono vigente del cliente sin borrar los anteriores."""
    if not client_id:
        return None
    cursor = conn.cursor()
    rows = _fetch_client_bono_rows(cursor, int(client_id))
    target_bono_id = _pick_current_bono_id(rows)
    try:
        cursor.execute("UPDATE clients SET active_bono_id = ? WHERE id = ?", (target_bono_id, int(client_id)))
    except sqlite3.OperationalError:
        pass
    return target_bono_id


def sync_all_clients_active_bonos(conn: sqlite3.Connection) -> int:
    """Sincroniza clients.active_bono_id para todos los deportistas con bonos propios o compartidos."""
    cursor = conn.cursor()
    client_ids = set()
    try:
        for r in cursor.execute("SELECT DISTINCT client_id FROM bonos WHERE client_id IS NOT NULL").fetchall():
            client_ids.add(int(r[0]))
    except sqlite3.OperationalError:
        return 0
    try:
        for r in cursor.execute("SELECT DISTINCT client_id FROM bono_beneficiaries WHERE client_id IS NOT NULL").fetchall():
            client_ids.add(int(r[0]))
    except sqlite3.OperationalError:
        pass
    for cid in client_ids:
        sync_client_active_bono(conn, cid)
    return len(client_ids)


def get_client_bonos_history(conn: sqlite3.Connection, client_id: int) -> Dict[str, Any]:
    """Devuelve el bono vigente y el histórico completo de bonos de un deportista."""
    cursor = conn.cursor()
    rows = _fetch_client_bono_rows(cursor, int(client_id))
    active_bono_id = None
    try:
        r_cid = cursor.execute("SELECT active_bono_id FROM clients WHERE id = ?", (int(client_id),)).fetchone()
        if r_cid and r_cid[0]:
            active_bono_id = r_cid[0]
    except sqlite3.OperationalError:
        pass
    picked_id = _pick_current_bono_id(rows)
    if picked_id is not None and (active_bono_id is None or all(r.get("id") != active_bono_id for r in rows)):
        active_bono_id = picked_id

    bonos_out: List[Dict[str, Any]] = []
    active_bono = None
    for r in rows:
        item = dict(r)
        item["is_current"] = (item.get("id") == active_bono_id)
        item["is_shared"] = (item.get("client_id") != int(client_id))
        item["remaining_sessions"] = max(0, int(item.get("total_sessions") or 0) - int(item.get("used_sessions") or 0))
        if item["is_current"]:
            active_bono = item
        bonos_out.append(item)

    return {
        "client_id": int(client_id),
        "active_bono_id": active_bono_id,
        "active_bono": active_bono,
        "bonos": bonos_out,
        "total_count": len(bonos_out),
    }
