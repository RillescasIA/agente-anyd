# -*- coding: utf-8 -*-
"""
=============================================================================
ESCÁNER IMAP DE NUEVOS PEDIDOS (info@anyd.es) · AGENTE ANYD NUTRICIONISTAS
Román Illescas Quiroga (Col. MAD00274)
=============================================================================
Conecta vía IMAP con SSL (mail.anyd.es:993) a la cuenta info@anyd.es,
contrasta estrictamente contra SQLite (bonos + imap_processed_orders) y
todas las hojas del Excel (activos, agotados, caducados, CF La Catedral)
para NO volver a sacar bonos ya tenidos en cuenta previamente.
Integra únicamente los pedidos nuevos con todos sus datos (paciente, comprador,
email, teléfono, tipo de bono, producto, fecha, importe real con descuentos,
forma de pago y nota del pedido).
=============================================================================
"""

import imaplib
import email
from email.header import decode_header
from email.utils import parsedate_to_datetime
import re
import os
import json
import sqlite3
from datetime import datetime

import crm_manager
import excel_manager

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.environ.get("CONFIG_FILE", os.path.join(BASE_DIR, "config.json"))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "anyd_booking.db"))

SPANISH_MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
    "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12
}


def get_db_path():
    return os.environ.get("DB_PATH", DB_PATH)


def ensure_imap_schema(conn):
    """Asegura tabla de trazabilidad anti-duplicados y columnas extendidas en bonos."""
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS imap_processed_orders (
        order_id TEXT PRIMARY KEY,
        status TEXT NOT NULL DEFAULT 'imported',
        buyer_name TEXT,
        client_name TEXT,
        client_email TEXT,
        tipo_bono TEXT,
        price REAL,
        purchase_date TEXT,
        notes TEXT,
        processed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """)
    for col_name, col_type in [
        ("buyer_name", "TEXT"),
        ("client_phone", "TEXT"),
        ("product_raw", "TEXT"),
        ("order_note", "TEXT"),
        ("source", "TEXT DEFAULT 'manual'"),
    ]:
        try:
            cursor.execute(f"ALTER TABLE bonos ADD COLUMN {col_name} {col_type}")
        except Exception:
            pass
    conn.commit()


def record_processed_order(conn, order_id, status="imported", buyer_name="", client_name="", client_email="", tipo_bono="", price=0.0, purchase_date="", notes=""):
    """Registra un número de pedido en imap_processed_orders para no volver a sacarlo."""
    oid = excel_manager.normalize_order_id(order_id)
    if not oid:
        return
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO imap_processed_orders (order_id, status, buyer_name, client_name, client_email, tipo_bono, price, purchase_date, notes, processed_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
    ON CONFLICT(order_id) DO UPDATE SET
        status = excluded.status,
        buyer_name = CASE WHEN excluded.buyer_name != '' THEN excluded.buyer_name ELSE imap_processed_orders.buyer_name END,
        client_name = CASE WHEN excluded.client_name != '' THEN excluded.client_name ELSE imap_processed_orders.client_name END,
        notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE imap_processed_orders.notes END,
        processed_at = CURRENT_TIMESTAMP
    """, (oid, status, buyer_name or "", client_name or "", client_email or "", tipo_bono or "", float(price or 0.0), purchase_date or "", notes or ""))


def get_known_order_ids(conn=None):
    """
    Construye el conjunto maestro de TODOS los pedidos ya tenidos en cuenta previamente:
    1. Tabla 'bonos' en SQLite (activos y completados).
    2. Tabla 'imap_processed_orders' en SQLite (importados, descartados, borrados, cancelados).
    3. Todas las hojas de bonos del archivo Excel activo (activos, agotados, caducados, CF La Catedral).
    """
    own_conn = False
    if conn is None:
        conn = sqlite3.connect(get_db_path())
        own_conn = True

    ensure_imap_schema(conn)
    cursor = conn.cursor()

    known = set()
    for table in ("bonos", "imap_processed_orders"):
        try:
            for row in cursor.execute(f"SELECT order_id FROM {table} WHERE order_id IS NOT NULL"):
                oid = excel_manager.normalize_order_id(row[0])
                if oid and oid != "--":
                    known.add(oid)
        except Exception:
            pass

    if own_conn:
        conn.close()

    # Añadir todos los pedidos existentes en el Excel activo (activos, agotados, caducados, Catedral)
    excel_ids = excel_manager.get_all_excel_order_ids()
    known.update(excel_ids)
    return known


def load_imap_config():
    """Carga los parámetros IMAP desde config.json o variables de entorno."""
    cfg = {
        "imap_server": os.environ.get("IMAP_SERVER", "mail.anyd.es"),
        "imap_port": int(os.environ.get("IMAP_PORT", 993)),
        "imap_user": os.environ.get("IMAP_USER", "info@anyd.es"),
        "imap_password": os.environ.get("IMAP_PASSWORD", "Romano.20"),
        "enable_live_imap": True
    }
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                disk_cfg = json.load(f)
                if disk_cfg.get("imap_server"):
                    cfg["imap_server"] = disk_cfg["imap_server"]
                if disk_cfg.get("imap_port"):
                    cfg["imap_port"] = int(disk_cfg["imap_port"])
                if disk_cfg.get("imap_user"):
                    cfg["imap_user"] = disk_cfg["imap_user"]
                if disk_cfg.get("imap_password"):
                    cfg["imap_password"] = disk_cfg["imap_password"]
                if "enable_live_imap" in disk_cfg and disk_cfg.get("imap_password"):
                    cfg["enable_live_imap"] = bool(disk_cfg["enable_live_imap"])
        except Exception as e:
            print(f"[IMAP CONFIG ERROR] {e}")
    return cfg


def decode_mime_header(header_val):
    """Decodifica cabeceras MIME complejas (acentos, UTF-8, quoted-printable)."""
    if not header_val:
        return ""
    decoded_fragments = decode_header(header_val)
    parts = []
    for text, encoding in decoded_fragments:
        if isinstance(text, bytes):
            try:
                parts.append(text.decode(encoding or "utf-8", errors="replace"))
            except Exception:
                parts.append(text.decode("latin-1", errors="replace"))
        else:
            parts.append(str(text))
    return "".join(parts)


def extract_email_body(msg_obj):
    """Extrae el contenido HTML preferente o texto plano del correo."""
    html_part = ""
    plain_part = ""
    if msg_obj.is_multipart():
        for part in msg_obj.walk():
            content_type = part.get_content_type()
            content_disp = str(part.get("Content-Disposition") or "")
            if "attachment" in content_disp.lower():
                continue
            if content_type in ("text/plain", "text/html"):
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    try:
                        decoded = payload.decode(charset, errors="replace")
                    except Exception:
                        decoded = payload.decode("latin-1", errors="replace")
                    if content_type == "text/html":
                        html_part += decoded + "\n"
                    else:
                        plain_part += decoded + "\n"
    else:
        payload = msg_obj.get_payload(decode=True)
        if payload:
            charset = msg_obj.get_content_charset() or "utf-8"
            try:
                plain_part = payload.decode(charset, errors="replace")
            except Exception:
                plain_part = payload.decode("latin-1", errors="replace")
    return html_part if html_part.strip() else plain_part


def _html_to_clean_lines(body):
    clean = re.sub(r"<style[^>]*>.*?</style>", " ", body or "", flags=re.S | re.I)
    clean = re.sub(r"<script[^>]*>.*?</script>", " ", clean, flags=re.S | re.I)
    clean = re.sub(r"<[^>]+>", "\n", clean)
    clean = re.sub(r"&nbsp;|\xa0", " ", clean)
    clean = re.sub(r"&amp;", "&", clean)
    clean = re.sub(r"&euro;", "€", clean)
    clean = re.sub(r"&#8364;", "€", clean)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in clean.splitlines()]
    return [ln for ln in lines if ln]


def _parse_amount_from_str(s):
    if not s:
        return None
    m = re.search(r"([0-9]+(?:[.,][0-9]{1,2})?)", s)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", "."))
    except Exception:
        return None


def _parse_order_date_from_body(lines):
    """
    Extrae la fecha EXACTA de compra que figura dentro del cuerpo del correo de WooCommerce:
    Ej.: 'Pedido #26373 ( 3 de diciembre de 2026 )' o '3 de diciembre de 2026' o '03/12/2026'.
    Prioriza la fecha que aparece junto a 'Pedido #...' / 'Resumen del pedido'.
    """
    # 1. Buscar primero en la ventana inmediatamente posterior a 'Pedido #' o 'Resumen del pedido'
    anchor_idx = None
    for idx, ln in enumerate(lines):
        if re.search(r"pedido\s*#\s*\d{4,8}", ln, re.IGNORECASE) or "resumen del pedido" in ln.lower():
            anchor_idx = idx
            break

    search_slices = []
    if anchor_idx is not None:
        search_slices.append(lines[anchor_idx: anchor_idx + 8])
    search_slices.append(lines[:35])
    search_slices.append(lines)

    for sl in search_slices:
        joined = " ".join(sl)
        m = re.search(r"(\d{1,2})\s+de\s+([a-záéíóúñ]+)\s+de\s+(\d{4})", joined, re.IGNORECASE)
        if m:
            day = int(m.group(1))
            month = SPANISH_MONTHS.get(m.group(2).lower())
            year = int(m.group(3))
            if month and 1 <= day <= 31:
                return f"{year:04d}-{month:02d}-{day:02d}"
        m_num = re.search(r"\b(\d{1,2})[/\-](\d{1,2})[/\-](20\d{2})\b", joined)
        if m_num:
            day, month, year = int(m_num.group(1)), int(m_num.group(2)), int(m_num.group(3))
            if 1 <= month <= 12 and 1 <= day <= 31:
                return f"{year:04d}-{month:02d}-{day:02d}"
    return None


def classify_tipo_bono(product_text, full_text=""):
    """
    Clasifica de forma exacta el tipo de bono y su número de sesiones según el correo:
    - Sesión individual / Consulta individual -> 'Consulta Suelta' (1 consulta)
    - Competición / Competidores / Oposiciones / Opositores -> 'COMPETICIÓN' (4 consultas)
    - Bono Clínica 3 / 5 sesiones -> 'Bono Clínica 3' (3) / 'Bono Clínica 5' (5)
    - Bono Deportiva 3 / 5 sesiones -> 'Deportiva 3' (3) / 'Deportiva 5' (5)
    """
    target = (product_text or full_text or "").upper()

    # 1. Competición y Oposiciones (4 sesiones)
    if any(k in target for k in ("COMPETICIÓN", "COMPETICION", "COMPETIDOR", "OPOSITOR", "OPOSICION", "OPOSICIÓN")):
        return "COMPETICIÓN"

    # 2. Sesión individual / Consulta suelta (1 única consulta)
    if any(k in target for k in ("INDIVIDUAL", "SUELTA", "1ª CONSULTA", "1 CONSULTA", "1 SESION", "1 SESIÓN", "UNICA CONSULTA", "ÚNICA CONSULTA")):
        return "Consulta Suelta"

    is_clinica = ("CLÍNICA" in target or "CLINICA" in target)

    # 3. Detectar número explícito de sesiones en el texto del producto ('Bono de 5 sesiones', 'Bono de 3 sesiones', etc.)
    m_ses = re.search(r"(?:BONO\s+DE\s+|DE\s+)?(\d+)\s*(?:SESIONES|CONSULTAS)", target)
    if m_ses:
        n = int(m_ses.group(1))
        if n == 1:
            return "Consulta Suelta"
        if n == 4:
            return "COMPETICIÓN"
        if n == 5:
            return "Bono Clínica 5" if is_clinica else "Deportiva 5"
        if n == 3:
            return "Bono Clínica 3" if is_clinica else "Deportiva 3"

    # 4. Patrones nominales clásicos
    if any(k in target for k in ("DEPORTIVA 5", "CLÍNICA 5", "CLINICA 5", "BONO 5")):
        return "Bono Clínica 5" if is_clinica else "Deportiva 5"
    if any(k in target for k in ("DEPORTIVA 3", "CLÍNICA 3", "CLINICA 3", "BONO 3", "TRIMESTRAL")):
        return "Bono Clínica 3" if is_clinica else "Deportiva 3"

    return "Bono Clínica 3" if is_clinica else "Deportiva 3"


def is_woocommerce_new_order_email(subject, lines):
    """
    Valida que el correo sea realmente una notificación de NUEVO PEDIDO de WooCommerce
    y descarta respuestas (Re:/Fwd:), cancelados, fallidos, reembolsados o correos sueltos.
    """
    subj = (subject or "").strip()
    subj_l = subj.lower()
    if re.match(r"^(re|rv|fw|fwd)\s*:", subj_l):
        return False
    if any(w in subj_l for w in ("cancelado", "cancelled", "fallido", "failed", "reembolsado", "refunded")):
        return False

    joined_l = " ".join(lines[:40]).lower()
    if "pedido cancelado" in joined_l and "nuevo pedido" not in subj_l:
        return False

    has_woo_subject = ("nuevo pedido" in subj_l) or ("new order" in subj_l)
    has_woo_body = ("has recibido un nuevo pedido de" in joined_l) or ("resumen del pedido" in joined_l and "dirección de facturación" in joined_l)
    return has_woo_subject or has_woo_body


def parse_order_from_email_text(subject, body, date_str=None):
    """
    Parsea de forma determinista los correos de WooCommerce de anyd.es:
    '[ANYD]: Tienes un nuevo pedido: #26373'
    Extrae comprador, paciente, email, teléfono, producto exacto, tipo de bono,
    subtotal, descuento, importe REAL pagado (Total), método de pago, fecha y nota.
    """
    lines = _html_to_clean_lines(body)
    if not is_woocommerce_new_order_email(subject, lines):
        return None

    clean_body = "\n".join(lines)

    # 1. Order ID
    order_id = None
    m_order = re.search(r"#(\d{4,8})", subject or "")
    if not m_order:
        m_order = re.search(r"(?:pedido|orden|order)\s*(?:n\.º|nº|[:#])?\s*#?(\d{4,8})", clean_body, re.IGNORECASE)
    if m_order:
        order_id = excel_manager.normalize_order_id(m_order.group(1))
    if not order_id:
        return None

    # 2. Comprador (titular del pedido en WooCommerce)
    buyer_name = ""
    m_saludo = re.search(r"nuevo pedido de\s+([^:\n\r]{3,70}?)\s*:", clean_body, re.IGNORECASE)
    if m_saludo:
        buyer_name = re.sub(r"\s+", " ", m_saludo.group(1)).strip()

    # Extraer bloque de Dirección de facturación
    billing_lines = []
    for idx, ln in enumerate(lines):
        if "dirección de facturación" in ln.lower() or "billing address" in ln.lower():
            for bl in lines[idx + 1: idx + 12]:
                bl_l = bl.lower()
                if any(stop in bl_l for stop in ("enhorabuena por la venta", "procesa tus pedidos", "anyd nutricionistas", "nota para el cliente", "dirección de envío")):
                    break
                billing_lines.append(bl)
            break

    if not buyer_name and billing_lines:
        cand = billing_lines[0]
        if "@" not in cand and not re.match(r"^[+0-9\s\-]{7,}$", cand):
            buyer_name = cand

    # 3. Email y teléfono (priorizando Dirección de facturación)
    client_email = ""
    phone = ""
    search_pool = billing_lines if billing_lines else lines
    for ln in search_pool:
        if not client_email:
            m_em = re.search(r"([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)", ln)
            if m_em:
                cand_em = m_em.group(1).strip().lower()
                if "anyd.es" not in cand_em and "woocommerce" not in cand_em:
                    client_email = cand_em
        if not phone:
            m_ph = re.search(r"(?:\+34[\s\-]?)?([6789]\d{2}[\s\-]?\d{2,3}[\s\-]?\d{2,3})", ln)
            if m_ph and "@" not in ln:
                raw_ph = re.sub(r"[^0-9+]", "", ln)
                if 9 <= len(raw_ph.lstrip("+")) <= 13:
                    phone = raw_ph

    if not client_email:
        for m_em in re.finditer(r"([a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+)", clean_body):
            cand_em = m_em.group(1).strip().lower()
            if "anyd.es" not in cand_em and "woocommerce" not in cand_em:
                client_email = cand_em
                break

    if not phone:
        m_phone = re.search(r"href=[\"']tel:([+0-9\s\-]{9,15})[\"']", body or "", re.IGNORECASE)
        if m_phone:
            phone = re.sub(r"[^0-9+]", "", m_phone.group(1))

    # 4. Producto literal y cantidad (tabla Producto / Cantidad / Precio)
    product_raw = ""
    quantity = 1
    for idx, ln in enumerate(lines):
        if ln.lower() == "precio" and idx >= 2 and lines[idx - 1].lower() == "cantidad":
            prod_parts = []
            for pl in lines[idx + 1: idx + 8]:
                if re.match(r"^[×x]\s*\d+$", pl.lower()):
                    m_q = re.search(r"\d+", pl)
                    if m_q:
                        quantity = int(m_q.group(0))
                    break
                if pl.lower().startswith("subtotal"):
                    break
                if re.match(r"^\(#\d+\)$", pl):
                    continue
                prod_parts.append(pl)
            product_raw = " ".join(prod_parts).strip()
            break

    tipo_bono = classify_tipo_bono(product_raw, f"{subject or ''} {clean_body}")

    # 5. Subtotal, Descuento y Total REAL pagado (sin confundir con Precio ni Subtotal)
    subtotal = None
    discount = 0.0
    total_price = None

    for idx, ln in enumerate(lines):
        ln_l = ln.lower().strip()
        next_window = " ".join(lines[idx: idx + 4])
        if ln_l.startswith("subtotal:"):
            subtotal = _parse_amount_from_str(next_window)
        elif ln_l.startswith("descuento:"):
            val = _parse_amount_from_str(next_window)
            if val is not None:
                discount = val
        elif ln_l == "total:" or re.match(r"^total\s*:\s*[0-9]", ln_l):
            val = _parse_amount_from_str(next_window)
            if val is not None:
                total_price = val

    if total_price is None:
        m_tot = re.search(r"(?<!Sub)\bTotal\s*:\s*([0-9]+(?:[.,][0-9]{1,2})?)\s*€", clean_body, re.IGNORECASE)
        if m_tot:
            total_price = float(m_tot.group(1).replace(",", "."))

    if total_price is None:
        fallback_prices = {
            "COMPETICIÓN": 289.0,
            "Deportiva 5": 249.0,
            "Bono Clínica 5": 249.0,
            "Deportiva 3": 159.0,
            "Bono Clínica 3": 159.0,
            "Consulta Suelta": 60.0,
        }
        total_price = fallback_prices.get(tipo_bono, 159.0)

    # 6. Método de pago exacto
    forma_pago = "Online"
    payment_raw = ""
    for idx, ln in enumerate(lines):
        if ln.lower().startswith("método de pago") or ln.lower().startswith("metodo de pago"):
            payment_raw = " ".join(lines[idx: idx + 2]).lower()
            break
    if not payment_raw:
        payment_raw = clean_body.lower()

    if "efectivo" in payment_raw:
        forma_pago = "Efectivo"
    elif "transferencia" in payment_raw:
        forma_pago = "Transferencia"
    elif any(k in payment_raw for k in ("tarjeta", "redsys", "stripe", "tpv", "visa", "mastercard")):
        forma_pago = "Tarjeta"
    elif "bizum" in payment_raw:
        forma_pago = "Bizum"
    elif "paypal" in payment_raw:
        forma_pago = "PayPal"

    # 7. Nota del pedido (WooCommerce: 'Nota para el cliente' o 'Nota:')
    order_note = ""
    for idx, ln in enumerate(lines):
        if ln.lower() in ("nota para el cliente", "nota:", "nota del pedido", "notas del pedido"):
            note_parts = []
            for nl in lines[idx + 1: idx + 6]:
                if any(stop in nl.lower() for stop in ("dirección de facturación", "dirección de envío", "enhorabuena", "método de pago")):
                    break
                note_parts.append(nl)
            order_note = " ".join(note_parts).strip()
            break

    # Ignorar pedidos marcados explícitamente como prueba a cancelar en la nota
    note_l = order_note.lower()
    if "pedido de prueba" in note_l and "cancelar" in note_l:
        return None

    # 8. Paciente vs Comprador (por defecto el mismo; si la nota especifica paciente, se preserva comprador aparte)
    client_name = buyer_name or f"Cliente Pedido #{order_id}"
    if order_note:
        m_pat = re.search(r"(?:paciente|deportista|para mi hij[oa]|para)\s*[:\-]?\s*([A-ZÁÉÍÓÚÜÑ][a-záéíóúüñ]+(?:\s+[A-ZÁÉÍÓÚÜÑ][a-záéíóúüñ]+){1,3})", order_note)
        if m_pat:
            cand_pat = m_pat.group(1).strip()
            if len(cand_pat) >= 5 and cand_pat.lower() != buyer_name.lower():
                client_name = cand_pat

    # 9. Fecha EXACTA de compra que figura dentro del correo de compra (respaldo: Date del correo)
    fecha = _parse_order_date_from_body(lines) or date_str or datetime.now().strftime("%Y-%m-%d")

    return {
        "order_id": order_id,
        "client_name": client_name,
        "buyer_name": buyer_name or client_name,
        "email": client_email,
        "phone": phone,
        "product_raw": product_raw,
        "quantity": quantity,
        "tipo_bono": tipo_bono,
        "subtotal": subtotal if subtotal is not None else total_price,
        "discount": discount,
        "price": total_price,
        "forma_pago": forma_pago,
        "fecha": fecha,
        "order_note": order_note,
    }


def register_order_to_crm_and_excel(
    order_data,
    known_order_ids=None,
    create_bono: bool = True,
    create_or_link_client: bool = True,
):
    """
    Registra un pedido NUEVO parseado en SQLite (clients, bonos, imap_processed_orders)
    respetando la selección manual del nutricionista (ingresar bono sí/no, dar de alta cliente sí/no).
    """
    order_id = excel_manager.normalize_order_id(order_data["order_id"])
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row
    ensure_imap_schema(conn)
    cursor = conn.cursor()

    if known_order_ids is None:
        known_order_ids = get_known_order_ids(conn)

    if order_id in known_order_ids:
        # Asegurar que queda marcado en imap_processed_orders si solo venía del Excel
        record_processed_order(
            conn,
            order_id=order_id,
            status="existing",
            buyer_name=order_data.get("buyer_name", ""),
            client_name=order_data.get("client_name", ""),
            client_email=order_data.get("email", ""),
            tipo_bono=order_data.get("tipo_bono", ""),
            price=order_data.get("price", 0.0),
            purchase_date=order_data.get("fecha", ""),
            notes="Ya registrado previamente en BD o Excel"
        )
        conn.commit()
        conn.close()
        return {
            "already_existed": True,
            "order_id": order_id,
            "client_name": order_data.get("client_name", ""),
            "message": f"El pedido #{order_id} ya se había tenido en cuenta previamente."
        }

    client_name = crm_manager.format_spanish_name(order_data["client_name"])
    buyer_name = crm_manager.format_spanish_name(order_data.get("buyer_name") or client_name)
    email_clean = (order_data.get("email") or "").strip().lower()
    phone_clean = (order_data.get("phone") or "").strip()
    tipo_bono = order_data["tipo_bono"]
    product_raw = (order_data.get("product_raw") or "").strip()
    order_note = (order_data.get("order_note") or "").strip()
    num_sessions = excel_manager.determine_num_sessions(tipo_bono)
    price = float(order_data.get("price", 159.0))
    forma_pago = order_data.get("forma_pago", "Online")
    fecha = str(order_data.get("fecha") or datetime.now().strftime("%Y-%m-%d"))[:10]

    # 1. Alta o búsqueda del cliente en CRM (según selección)
    client_id = None
    was_created = False
    if create_or_link_client:
        client_id, was_created, crm_msg = crm_manager.find_or_create_client_for_bono(
            conn=conn,
            client_name=client_name,
            email=email_clean,
            phone=phone_clean,
            order_id=order_id,
            tipo_bono=tipo_bono
        )
        print(f"[CRM] {crm_msg} para el pedido #{order_id}")
    else:
        preview = crm_manager.find_existing_client_preview(conn, client_name, email_clean, phone_clean)
        client_id = preview.get("existing_client_id")

    if not create_bono:
        record_processed_order(
            conn,
            order_id=order_id,
            status="skipped_manual",
            buyer_name=buyer_name,
            client_name=client_name,
            client_email=email_clean,
            tipo_bono=tipo_bono,
            price=price,
            purchase_date=fecha,
            notes="Omitido manualmente del conteo ANyD"
        )
        conn.commit()
        conn.close()
        return {
            "already_existed": False,
            "skipped_manual": True,
            "bono_id": None,
            "order_id": order_id,
            "client_id": client_id,
            "client_name": client_name,
            "client_created": was_created,
            "message": f"Pedido #{order_id} omitido del conteo ANyD."
        }

    # 2. Insertar bono con todos los datos (paciente, comprador, teléfono, producto, nota, importe real)
    cursor.execute("""
    INSERT INTO bonos (
        order_id, client_id, client_name, client_email, client_phone,
        buyer_name, tipo_bono, product_raw, order_note, source,
        total_sessions, used_sessions, purchase_date, price, status, centro, forma_pago, nutri
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'email', ?, 0, ?, ?, 'Activo', 'ANYD', ?, 'Román')
    ON CONFLICT(order_id) DO NOTHING
    """, (
        order_id, client_id, client_name, email_clean, phone_clean,
        buyer_name, tipo_bono, product_raw, order_note,
        num_sessions, fecha, price, forma_pago
    ))

    cursor.execute("SELECT id FROM bonos WHERE order_id = ?", (order_id,))
    b_row = cursor.fetchone()
    bono_id = b_row["id"] if b_row else None

    # 2.1 Registrar en imap_processed_orders para que no vuelva a salir jamás
    record_processed_order(
        conn,
        order_id=order_id,
        status="imported",
        buyer_name=buyer_name,
        client_name=client_name,
        client_email=email_clean,
        tipo_bono=tipo_bono,
        price=price,
        purchase_date=fecha,
        notes=order_note
    )

    # 2.2 Notificación reactiva para el banner
    try:
        cursor.execute("""
        INSERT INTO order_notifications (order_id, client_name, client_email, client_phone, tipo_bono, price, source, is_read)
        VALUES (?, ?, ?, ?, ?, ?, 'email', 0)
        ON CONFLICT(order_id) DO NOTHING
        """, (order_id, client_name, email_clean, phone_clean, tipo_bono, price))
    except Exception as e:
        print(f"Error registrando notificación de pedido: {e}")

    # 2.3 Auto-vincular a cita pendiente de bono si existía
    try:
        if bono_id:
            crm_manager.auto_link_bono_to_pending_appointment(
                conn=conn,
                client_id=client_id,
                bono_id=bono_id,
                order_id=order_id,
                client_name=client_name
            )
    except Exception as e:
        print(f"Error auto-vinculando bono a cita pendiente: {e}")

    try:
        crm_manager.sync_client_active_bono(conn, client_id)
    except Exception as e:
        print(f"Error sincronizando bono activo del cliente #{client_id}: {e}")

    conn.commit()
    conn.close()

    # Excel en modo solo lectura: no se escriben nuevos pedidos en el .xlsx
    excel_created = False
    excel_error = None

    return {
        "already_existed": False,
        "bono_id": bono_id,
        "order_id": order_id,
        "client_id": client_id,
        "client_created": was_created,
        "client_name": client_name,
        "buyer_name": buyer_name,
        "email": email_clean,
        "phone": phone_clean,
        "tipo_bono": tipo_bono,
        "product_raw": product_raw,
        "total_sessions": num_sessions,
        "fecha": fecha,
        "price": price,
        "discount": order_data.get("discount", 0.0),
        "forma_pago": forma_pago,
        "order_note": order_note,
        "excel_created": excel_created,
        "excel_error": excel_error,
        "message": f"Pedido #{order_id} ({client_name}) integrado en Control de Bonos."
    }


def _collect_cancelled_order_ids(mail, limit=120):
    """Recoge todos los #order_id cancelados, fallidos o reembolsados en INBOX."""
    cancelled = set()
    for kw in ("cancelado", "fallido", "reembolsado", "cancelled", "refunded"):
        try:
            st, data = mail.search(None, f'(SUBJECT "{kw}")')
            if st != "OK" or not data or not data[0]:
                continue
            ids = data[0].split()[-limit:]
            for mid in ids:
                res, hdr = mail.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (SUBJECT)])")
                if res == "OK" and hdr and hdr[0] and isinstance(hdr[0], tuple):
                    subj = decode_mime_header(hdr[0][1].decode("utf-8", errors="replace"))
                    m_c = re.search(r"#(\d{4,8})", subj)
                    if m_c:
                        cancelled.add(excel_manager.normalize_order_id(m_c.group(1)))
        except Exception:
            continue
    return cancelled


def scan_imap_orders(mark_as_read=False, max_messages=35, dry_run=False):
    """
    Sondea info@anyd.es en mail.anyd.es:993 vía IMAP SSL.
    Contrasta estrictamente contra SQLite (bonos + imap_processed_orders),
    todas las hojas del Excel activo y los pedidos cancelados.
    SOLO integra y devuelve pedidos genuinamente NUEVOS (nunca repite anteriores).
    """
    cfg = load_imap_config()

    if not cfg.get("enable_live_imap") or not cfg.get("imap_password"):
        return {
            "status": "standby",
            "live_mode": False,
            "message": "IMAP en modo standby: credenciales pendientes de configurar en config.json.",
            "server": cfg.get("imap_server"),
            "user": cfg.get("imap_user"),
            "new_orders": [],
            "orders_processed": []
        }

    new_orders = []
    skipped_existing = 0
    skipped_cancelled = 0
    errors = []

    try:
        conn_known = sqlite3.connect(get_db_path())
        conn_known.row_factory = sqlite3.Row
        known_ids = get_known_order_ids(conn_known)

        mail = imaplib.IMAP4_SSL(cfg["imap_server"], cfg["imap_port"])
        mail.login(cfg["imap_user"], cfg["imap_password"])
        mail.select("INBOX", readonly=(dry_run or not mark_as_read))

        # 1. Identificar TODOS los pedidos cancelados/fallidos/reembolsados
        cancelled_ids = _collect_cancelled_order_ids(mail)
        if not dry_run and cancelled_ids:
            for cid in cancelled_ids:
                if cid not in known_ids:
                    record_processed_order(conn_known, cid, status="cancelled", notes="Pedido cancelado/fallido/reembolsado en correo")
            conn_known.commit()

        # 2. Buscar únicamente correos de nuevos pedidos
        status, messages = mail.search(None, '(SUBJECT "nuevo pedido")')
        if status != "OK" or not messages[0]:
            status, messages = mail.search(None, '(SUBJECT "pedido")')

        msg_ids = messages[0].split() if (status == "OK" and messages[0]) else []
        recent_ids = msg_ids[-max_messages:] if len(msg_ids) > max_messages else msg_ids

        def _parsed_quality(p):
            score = 0
            cname = (p.get("client_name") or "").strip()
            if cname and not cname.lower().startswith("cliente pedido #"):
                score += 10
            if (p.get("product_raw") or "").strip():
                score += 6
            if (p.get("email") or "").strip():
                score += 2
            if (p.get("phone") or "").strip():
                score += 2
            if p.get("discount"):
                score += 1
            return score

        # Primera pasada: parsear candidatos nuevos y elegir el correo más completo por order_id
        # (WooCommerce a veces genera 2 correos para el mismo pedido: uno resumido y el oficial completo)
        candidates_by_oid = {}
        candidate_order = []

        for msg_id in recent_ids:
            res_hdr, hdr_data = mail.fetch(msg_id, "(BODY.PEEK[HEADER.FIELDS (SUBJECT DATE)])")
            if res_hdr != "OK" or not hdr_data or not isinstance(hdr_data[0], tuple):
                continue

            hdr_msg = email.message_from_bytes(hdr_data[0][1])
            subject = decode_mime_header(hdr_msg.get("Subject", ""))
            subj_l = subject.lower()

            if re.match(r"^(re|rv|fw|fwd)\s*:", subj_l):
                continue
            if any(w in subj_l for w in ("cancelado", "cancelled", "fallido", "failed", "reembolsado", "refunded")):
                continue

            m_quick_oid = re.search(r"#(\d{4,8})", subject)
            if m_quick_oid:
                quick_oid = excel_manager.normalize_order_id(m_quick_oid.group(1))
                if quick_oid in cancelled_ids:
                    skipped_cancelled += 1
                    continue
                if quick_oid in known_ids:
                    skipped_existing += 1
                    continue

            # Solo descargar el cuerpo completo si NO es un pedido ya conocido
            res, data = mail.fetch(msg_id, "(BODY.PEEK[])")
            if res != "OK" or not data or not isinstance(data[0], tuple):
                continue

            msg_obj = email.message_from_bytes(data[0][1])
            date_raw = msg_obj.get("Date", "")
            email_date_str = None
            if date_raw:
                try:
                    email_date_str = parsedate_to_datetime(date_raw).strftime("%Y-%m-%d")
                except Exception:
                    email_date_str = None

            body = extract_email_body(msg_obj)

            try:
                parsed = parse_order_from_email_text(subject, body, date_str=email_date_str)
                if not parsed or not parsed.get("order_id"):
                    continue

                oid = parsed["order_id"]
                if oid in cancelled_ids:
                    skipped_cancelled += 1
                    continue
                if oid in known_ids:
                    skipped_existing += 1
                    continue

                q_new = _parsed_quality(parsed)
                if oid not in candidates_by_oid:
                    candidates_by_oid[oid] = {
                        "parsed": parsed,
                        "quality": q_new,
                        "msg_ids": [msg_id],
                        "subject": subject,
                    }
                    candidate_order.append(oid)
                else:
                    candidates_by_oid[oid]["msg_ids"].append(msg_id)
                    if q_new > candidates_by_oid[oid]["quality"]:
                        candidates_by_oid[oid]["parsed"] = parsed
                        candidates_by_oid[oid]["quality"] = q_new
                        candidates_by_oid[oid]["subject"] = subject
            except Exception as e:
                errors.append({"error": str(e), "subject": subject})
                print(f"[IMAP] Error parseando correo '{subject}': {e}")

        # Segunda pasada: procesar cada pedido nuevo único con su correo más completo
        for oid in candidate_order:
            entry = candidates_by_oid[oid]
            parsed = entry["parsed"]
            subject = entry["subject"]
            try:
                if dry_run:
                    client_info = crm_manager.find_existing_client_preview(
                        conn_known,
                        parsed.get("client_name", ""),
                        parsed.get("email", ""),
                        parsed.get("phone", ""),
                    )
                    new_orders.append({
                        **parsed,
                        **client_info,
                        "total_sessions": excel_manager.determine_num_sessions(parsed["tipo_bono"]),
                        "already_existed": False,
                        "dry_run": True
                    })
                else:
                    reg_res = register_order_to_crm_and_excel(parsed, known_order_ids=known_ids)
                    if not reg_res.get("already_existed"):
                        new_orders.append(reg_res)
                        known_ids.add(oid)
                    else:
                        skipped_existing += 1
                    if mark_as_read:
                        for mid in entry["msg_ids"]:
                            mail.store(mid, "+FLAGS", "\\Seen")
            except Exception as e:
                errors.append({"error": str(e), "subject": subject})
                print(f"[IMAP] Error procesando correo '{subject}': {e}")

        conn_known.close()
        mail.close()
        mail.logout()

        # Devolver más recientes primero
        new_orders.reverse()

        if len(new_orders) == 0:
            summary_msg = f"info@anyd.es al día: 0 pedidos nuevos ({skipped_existing} anteriores ya registrados/tenidos en cuenta)."
        else:
            summary_msg = f"info@anyd.es sincronizado: {len(new_orders)} bono(s) nuevo(s) integrado(s) ({skipped_existing} anteriores omitidos)."

        return {
            "status": "success",
            "live_mode": True,
            "dry_run": dry_run,
            "scanned_count": len(recent_ids),
            "new_orders_count": len(new_orders),
            "skipped_existing_count": skipped_existing,
            "skipped_cancelled_count": skipped_cancelled,
            "new_orders": new_orders,
            "orders_processed": new_orders,
            "errors": errors,
            "message": summary_msg
        }
    except Exception as e:
        return {
            "status": "error",
            "live_mode": True,
            "message": f"Error conectando a {cfg['imap_server']}: {str(e)}",
            "new_orders_count": 0,
            "new_orders": [],
            "orders_processed": []
        }


def commit_reviewed_orders(decisions: list):
    """
    Aplica las decisiones seleccionadas por el nutricionista tras localizar pedidos nuevos:
    para cada item, decide si ingresa el bono al conteo ANyD y si da de alta/vincula la persona.
    """
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row
    ensure_imap_schema(conn)
    known_ids = get_known_order_ids(conn)
    conn.close()

    imported_bonos = []
    skipped_bonos = []
    created_clients = 0

    for item in decisions or []:
        include_bono = bool(item.get("include_bono", True))
        include_client = bool(item.get("include_client", True))
        res = register_order_to_crm_and_excel(
            item,
            known_order_ids=known_ids,
            create_bono=include_bono,
            create_or_link_client=include_client,
        )
        if res.get("client_created"):
            created_clients += 1
        if res.get("skipped_manual"):
            skipped_bonos.append(res)
        elif not res.get("already_existed"):
            imported_bonos.append(res)
        if item.get("order_id"):
            known_ids.add(excel_manager.normalize_order_id(item["order_id"]))

    return {
        "status": "success",
        "imported_count": len(imported_bonos),
        "skipped_count": len(skipped_bonos),
        "created_clients_count": created_clients,
        "imported_bonos": imported_bonos,
        "skipped_bonos": skipped_bonos,
        "message": (
            f"Confirmación completada: {len(imported_bonos)} bono(s) ingresado(s), "
            f"{created_clients} cliente(s) dado(s) de alta y {len(skipped_bonos)} pedido(s) omitido(s)."
        ),
    }
