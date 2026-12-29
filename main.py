import crm_manager
import whatsapp_service
import webauthn_manager
import os
import re

def load_excel_consultations_cache():
    """Lee las consultas registradas en Excel para cada bono activo (Consulta 1, 2, ...)."""
    excel_path = os.environ.get("EXCEL_PATH", r"G:\Mi unidad\1.- ANyD\Bonos activos_claude.xlsx")
    if not os.path.exists(excel_path):
        return {}
    consultations_map = {}
    try:
        import openpyxl
        wb = openpyxl.load_workbook(excel_path, data_only=True, read_only=True)
        if "Bonos activos" in wb.sheetnames:
            ws = wb["Bonos activos"]
            headers = []
            for r_idx, row in enumerate(ws.iter_rows(min_row=1, max_col=16, values_only=True), start=1):
                if r_idx == 1:
                    headers = [str(h or f"Consulta {idx-8}") for idx, h in enumerate(row)]
                    continue
                if not row or len(row) < 5:
                    continue
                nombre = str(row[1] or '').strip()
                pedido = str(row[4] or '').strip()
                if not nombre and not pedido:
                    continue
                c_list = []
                for col_idx in range(9, min(15, len(row))):
                    val = row[col_idx]
                    if val is not None and str(val).strip():
                        slot_name = headers[col_idx] if col_idx < len(headers) else f"Consulta {col_idx - 8}"
                        c_list.append({
                            "slot": slot_name,
                            "text": str(val).strip()
                        })
                if pedido and pedido != "--":
                    consultations_map[pedido] = c_list
                if nombre:
                    consultations_map[nombre.lower()] = c_list
        wb.close()
    except Exception as e:
        print("[EXCEL CONSULTATIONS ERROR]", e)
    return consultations_map

import sqlite3
import os
from datetime import datetime, timedelta
from fastapi import FastAPI, Request, HTTPException, Body, UploadFile, File, Form
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, Response, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from typing import Optional, Dict, Any, List

import excel_manager
import email_service
import scheduler
import tanita_receiver
import drive_manager
import ai_copilot
import holidays_manager
import sync_excel
import sync_reservio_feed
import diet_manager
import clinical_manager
from gestion_bonos import bono_rules, finance_engine
import dossier_pdf_generator
import auth_manager
import security_shield
import json
import email_order_scanner
import bono_sync_engine
import whatsapp_service
import analytics_manager
import schedule_manager
import training_parser
import dietowin_scanner

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE_DIR, "anyd_booking.db"))
if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")

app = FastAPI(title="ANyD Booking & Bono Manager")
templates = Jinja2Templates(directory=TEMPLATES_DIR)
templates.env.globals["is_staging"] = (
    os.environ.get("ENV", "").lower() == "staging"
    or os.environ.get("SANDBOX_MODE", "").lower() == "true"
)

# ==========================================
# MIDDLEWARE DE SEGURIDAD HTTPS Y CABECERAS HSTS
# ==========================================

PUBLIC_EXACT_PATHS = {
    "/login",
    "/logout",
    "/bloquear",
    "/reservar",
    "/calendar.ics",
    "/calendar/sync.ics",
    "/favicon.ico",
    "/manifest.json",
    "/sw.js",
}

# Solo lo imprescindible es público. Los endpoints marcados (*) validan su propia clave en el handler.
PUBLIC_PREFIXES = (
    "/static/",
    "/api/available-slots",
    "/api/book-appointment",
    "/api/check-client",
    "/api/webhook/woocommerce",   # (*) firma HMAC
    "/api/tanita/feed",           # (*) TANITA_BRIDGE_KEY
    "/api/tanita/pending-command",# (*) TANITA_BRIDGE_KEY
    "/api/auth/webauthn/login/"   # Login biométrico (challenge/verify firmado)
)

# Rutas estáticas que contienen datos personales: exigen sesión aunque estén bajo /static/
PROTECTED_STATIC_PREFIXES = ("/static/uploads/",)

def _require_service_key(request: Request, env_name: str, header_name: str):
    """Valida una clave de servicio (cabecera) en endpoints públicos máquina-a-máquina."""
    import hmac as _hmac
    expected = os.environ.get(env_name, "").strip()
    provided = (request.headers.get(header_name) or "").strip()
    if not expected or not provided or not _hmac.compare_digest(expected, provided):
        raise HTTPException(status_code=401, detail="Clave de servicio no válida.")

def _safe_next_url(next_url: Optional[str]) -> str:
    """Evita open redirect: solo rutas internas relativas."""
    n = (next_url or "/").strip()
    if not n.startswith("/") or n.startswith("//") or "\\" in n or "://" in n:
        return "/"
    return n

@app.middleware("http")
async def security_and_https_middleware(request: Request, call_next):
    client_ip = security_shield.get_client_ip(request)
    path = request.url.path

    # 1. Escudo Anti-Escaneo y Sondas Maliciosas (Path Traversal, .env, wp-login, etc.)
    if security_shield.is_malicious_path(path):
        security_shield.log_security_alert("PROBE_BLOCKED", client_ip, f"Path: {path}")
        return JSONResponse(
            status_code=403,
            content={"detail": "Acceso denegado por filtro de seguridad perimetral."}
        )

    # 2. Escudo Anti-DDoS / Rate Limiter Global (máximo 180 req/min por IP)
    if not security_shield.check_rate_limit(client_ip, is_login=False):
        security_shield.log_security_alert("RATE_LIMIT_EXCEEDED", client_ip, f"Path: {path}")
        return JSONResponse(
            status_code=429,
            content={"detail": "Demasiadas peticiones. Por favor, reduce la velocidad de navegación."}
        )

    # 3. Enforzar HTTPS si la conexión entrante viene por HTTP inseguro (proxy Render / Cloudflare)
    proto = request.headers.get("x-forwarded-proto", "").lower()
    host = request.headers.get("host", "").lower()
    if proto == "http" and "localhost" not in host and "127.0.0.1" not in host:
        https_url = str(request.url).replace("http://", "https://", 1)
        return RedirectResponse(url=https_url, status_code=301)

    response: Response = await call_next(request)

    # 4. Inyección de Cabeceras Estrictas de Seguridad, CSP y HSTS (RFC 6797 / OWASP)
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains; preload"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net https://unpkg.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.jsdelivr.net; "
        "font-src 'self' https://fonts.gstatic.com https://cdn.jsdelivr.net data:; "
        "img-src 'self' data: blob: https:; "
        "connect-src 'self' https://cdn.jsdelivr.net https://fonts.googleapis.com https://fonts.gstatic.com; "
        "frame-ancestors 'self'; base-uri 'self'; form-action 'self'; object-src 'none'"
    )

    return response

@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path

    # Rutas públicas sin autenticación (salvo estáticos con datos personales)
    is_protected_static = path.startswith(PROTECTED_STATIC_PREFIXES)
    if not is_protected_static and (path in PUBLIC_EXACT_PATHS or path.startswith(PUBLIC_PREFIXES)):
        return await call_next(request)

    if request.method == "OPTIONS":
        return await call_next(request)

    # Comprobar token en cookie o header Authorization
    cookie_token = request.cookies.get("anyd_session")
    used_bearer = False
    session_token = cookie_token
    if not session_token:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            session_token = auth_header[7:].strip()
            used_bearer = True

    user = auth_manager.verify_session_token(session_token)

    if not user:
        accept = request.headers.get("Accept", "")
        # Si es llamada a la API o espera JSON, devolver 401
        if path.startswith("/api/") or "application/json" in accept:
            return JSONResponse(
                status_code=401,
                content={"detail": "No autenticado. Por favor, inicia sesión en /login"}
            )
        # Si es una página web, redirigir a /login
        next_param = _safe_next_url(path if path not in ["/login", "/logout", "/bloquear"] else "/")
        return RedirectResponse(url=f"/login?next={next_param}", status_code=303)

    # Protección CSRF por verificación de Origin en mutaciones autenticadas por cookie
    if not used_bearer and request.method in ("POST", "PUT", "DELETE", "PATCH"):
        origin = (request.headers.get("origin") or "").strip()
        req_host = (request.headers.get("host") or "").strip().lower()
        if origin and req_host:
            from urllib.parse import urlparse as _urlparse
            origin_host = (_urlparse(origin).netloc or "").strip().lower()
            if origin_host and origin_host != req_host:
                security_shield.log_security_alert("CSRF_ORIGIN_MISMATCH", security_shield.get_client_ip(request), f"Origin={origin} Host={req_host}")
                return JSONResponse(status_code=403, content={"detail": "Petición cruzada bloqueada por protección CSRF."})

    request.state.user = user
    return await call_next(request)


def init_db():
    schedule_manager.init_schedule_table()
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS clients (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        firstname TEXT,
        lastname TEXT,
        fullname TEXT,
        email TEXT UNIQUE COLLATE NOCASE,
        phone TEXT,
        address TEXT,
        note TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""")
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS bonos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id TEXT UNIQUE,
        client_id INTEGER,
        client_name TEXT,
        client_email TEXT,
        tipo_bono TEXT,
        total_sessions INTEGER,
        used_sessions INTEGER DEFAULT 0,
        purchase_date TEXT,
        price REAL,
        status TEXT DEFAULT 'Activo',
        centro TEXT DEFAULT 'ANYD',
        forma_pago TEXT,
        nutri TEXT DEFAULT 'Román',
        FOREIGN KEY (client_id) REFERENCES clients (id)
    )""")
    try:
        cursor.execute("ALTER TABLE bonos ADD COLUMN expiry_grace_until TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE bonos ADD COLUMN photo_url TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE clients ADD COLUMN photo_url TEXT")
    except sqlite3.OperationalError:
        pass
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS bono_beneficiaries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        bono_id INTEGER NOT NULL,
        client_id INTEGER,
        client_name TEXT NOT NULL,
        client_email TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(bono_id, client_name),
        FOREIGN KEY (bono_id) REFERENCES bonos (id) ON DELETE CASCADE,
        FOREIGN KEY (client_id) REFERENCES clients (id)
    )""")
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS appointments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        bono_id INTEGER,
        client_id INTEGER,
        client_name TEXT,
        client_email TEXT,
        client_phone TEXT,
        appointment_date TEXT,
        appointment_time TEXT,
        duration_minutes INTEGER DEFAULT 30,
        service TEXT DEFAULT 'Anyd Nutrición Deportiva',
        modality TEXT DEFAULT 'Presencial',
        status TEXT DEFAULT 'Agendada',
        reminder_sent INTEGER DEFAULT 0,
        notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (bono_id) REFERENCES bonos (id),
        FOREIGN KEY (client_id) REFERENCES clients (id)
    )""")
    try:
        cursor.execute("ALTER TABLE bonos ADD COLUMN expiry_grace_until TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE bonos ADD COLUMN photo_url TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE clients ADD COLUMN photo_url TEXT")
    except sqlite3.OperationalError:
        pass
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS bono_beneficiaries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        bono_id INTEGER NOT NULL,
        client_id INTEGER,
        client_name TEXT NOT NULL,
        client_email TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(bono_id, client_name),
        FOREIGN KEY (bono_id) REFERENCES bonos (id) ON DELETE CASCADE,
        FOREIGN KEY (client_id) REFERENCES clients (id)
    )""")
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS order_notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id TEXT UNIQUE,
        client_name TEXT,
        client_email TEXT,
        client_phone TEXT,
        tipo_bono TEXT,
        price REAL,
        source TEXT DEFAULT 'email',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        is_read INTEGER DEFAULT 0
    )""")
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS tanita_measurements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client_id INTEGER,
        client_name TEXT,
        appointment_id INTEGER,
        measurement_date TEXT,
        weight REAL,
        bmi REAL,
        fat_percent REAL,
        fat_mass REAL,
        muscle_mass REAL,
        ffm REAL,
        water_percent REAL,
        bone_mass REAL,
        visceral_fat REAL,
        bmr_tanita REAL,
        bmr_cunningham REAL,
        metabolic_age INTEGER,
        physical_rating INTEGER,
        segmental_data TEXT,
        raw_data TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (client_id) REFERENCES clients (id)
    )""")
    try:
        cursor.execute("ALTER TABLE bonos ADD COLUMN expiry_grace_until TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE bonos ADD COLUMN photo_url TEXT")
    except sqlite3.OperationalError:
        pass
    try:
        cursor.execute("ALTER TABLE clients ADD COLUMN photo_url TEXT")
    except sqlite3.OperationalError:
        pass
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS bono_beneficiaries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        bono_id INTEGER NOT NULL,
        client_id INTEGER,
        client_name TEXT NOT NULL,
        client_email TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(bono_id, client_name),
        FOREIGN KEY (bono_id) REFERENCES bonos (id) ON DELETE CASCADE,
        FOREIGN KEY (client_id) REFERENCES clients (id)
    )""")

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
    )""")

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS rgpd_consents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client_id INTEGER,
        client_name TEXT,
        phone TEXT,
        channel TEXT,
        consent_type TEXT,
        status TEXT,
        patient_reply TEXT,
        timestamp TEXT,
        FOREIGN KEY (client_id) REFERENCES clients (id)
    )""")

    for col_def in [
        ("clients", "photo_url", "TEXT"),
        ("clients", "active_bono_id", "INTEGER"),
        ("clients", "rgpd_accepted", "INTEGER DEFAULT 0"),
        ("clients", "rgpd_date", "TEXT"),
        ("clients", "rgpd_channel", "TEXT"),
        ("clients", "rgpd_evidence", "TEXT"),
        ("bonos", "buyer_name", "TEXT"),
        ("bonos", "client_phone", "TEXT"),
        ("bonos", "product_raw", "TEXT"),
        ("bonos", "order_note", "TEXT"),
        ("bonos", "source", "TEXT DEFAULT 'manual'"),
        ("tanita_measurements", "skinfolds_json", "TEXT"),
        ("tanita_measurements", "perimeters_json", "TEXT"),
        ("tanita_measurements", "sum_skinfolds", "REAL"),
        ("tanita_measurements", "waist_cm", "REAL"),
        ("tanita_measurements", "hip_cm", "REAL"),
    ]:
        try:
            cursor.execute(f"ALTER TABLE {col_def[0]} ADD COLUMN {col_def[1]} {col_def[2]}")
        except Exception:
            pass

    uploads_dir = os.path.join(BASE_DIR, "static", "uploads", "patients")
    os.makedirs(uploads_dir, exist_ok=True)

    conn.commit()
    try:
        repaired = crm_manager.repair_mismatched_bono_clients(conn)
        if repaired:
            print("[INIT_DB] Reparaciones CRM aplicadas:", "; ".join(repaired))
    except Exception as _rep_err:
        print(f"[INIT_DB] Aviso en reparación CRM: {_rep_err}")
    try:
        crm_manager.sync_all_clients_active_bonos(conn)
        conn.commit()
    except Exception as _sync_err:
        print(f"[INIT_DB] Aviso sincronizando active_bono_id: {_sync_err}")
    conn.close()

init_db()

def auto_seed_if_empty():
    """
    Si el servidor arranca con la base de datos vacía (ej. en Render con disco efímero),
    descarga e importa automáticamente todas las citas desde Reservio y las recetas de Dietowin.
    """
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM appointments")
        count = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='diet_recipes'")
        has_diet_table = cursor.fetchone()[0]
        diet_count = 0
        if has_diet_table:
            cursor.execute("SELECT COUNT(*) FROM diet_recipes")
            diet_count = cursor.fetchone()[0]
        conn.close()

        if count == 0:
            print("[AUTO-SYNC] Base de datos vacía detectada al inicio. Sincronizando con Reservio...")
            sync_reservio_feed.run_reservio_sync()

        if diet_count == 0:
            print("[AUTO-SYNC] Importando recetas y alimentos de Dietowin...")
            import import_dietowin_data
            import_dietowin_data.import_dietowin_to_db()
    except Exception as e:
        print(f"[AUTO-SYNC ERROR] Error en auto-sincronización inicial: {e}")

auto_seed_if_empty()

# Inicializar tabla oficial de festivos Nacionales, Madrid y Alcorcón
holidays_manager.init_holidays_table()
clinical_manager.init_clinical_tables()

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

class BookingRequest(BaseModel):
    bono_id: Optional[int] = None
    client_id: Optional[int] = None
    client_name: Optional[str] = ""
    client_email: str
    date: str
    time: str
    duration_minutes: Optional[int] = 30
    modality: str = "Presencial"
    rgpd_consent: bool = False

def _fetch_clients_ordered_by_bono(cursor):
    """Lista clientes ordenados por fecha de compra de bono más reciente (y fecha de alta si no tienen bono)."""
    cursor.execute("""
        SELECT c.id, c.fullname, c.email, c.phone,
               COALESCE(c.photo_url, '') as photo_url,
               MAX(b.purchase_date) as last_bono_date,
               COALESCE(c.created_at, '') as created_at
        FROM clients c
        LEFT JOIN bonos b ON (
            b.client_id = c.id
            OR EXISTS (SELECT 1 FROM bono_beneficiaries bb WHERE bb.bono_id = b.id AND bb.client_id = c.id)
        )
        WHERE c.fullname IS NOT NULL AND c.fullname != ''
        GROUP BY c.id
        ORDER BY COALESCE(
            NULLIF(MAX(b.purchase_date), ''),
            NULLIF(substr(c.created_at, 1, 10), ''),
            '1970-01-01'
        ) DESC, COALESCE(MAX(b.id), 0) DESC, c.id DESC
    """)
    return cursor.fetchall()


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")

@app.get("/api/dashboard/stats")
def api_dashboard_stats():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM clients")
    total_clients = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM diet_recipes")
    total_recipes = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM diet_foods")
    total_foods = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM diet_plans")
    total_plans = c.fetchone()[0]

    today_str = datetime.now().strftime("%Y-%m-%d")
    c.execute("SELECT COUNT(*) FROM appointments WHERE appointment_date = ?", (today_str,))
    today_appointments = c.fetchone()[0]
    conn.close()

    tanita_status = {
        "connected": tanita_receiver.tanita_instance.is_listening,
        "active_port": tanita_receiver.tanita_instance.active_port,
        "latest_measurement": tanita_receiver.tanita_instance.latest_measurement
    }

    return {
        "clients_count": total_clients,
        "recipes_count": total_recipes,
        "foods_count": total_foods,
        "plans_count": total_plans,
        "today_appointments_count": today_appointments,
        "tanita": tanita_status
    }

# ==========================================
# RUTAS PWA (MANIFEST Y SERVICE WORKER)
# ==========================================

@app.get("/manifest.json", include_in_schema=False)
def pwa_manifest():
    return FileResponse(
        os.path.join(BASE_DIR, "static", "manifest.json"),
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )

@app.get("/sw.js", include_in_schema=False)
def pwa_service_worker():
    return FileResponse(
        os.path.join(BASE_DIR, "static", "sw.js"),
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
    )

# ==========================================
# RUTAS DE AUTENTICACIÓN Y ACCESO SEGURO
# ==========================================

@app.get("/login", response_class=HTMLResponse)
def page_login(request: Request, next: Optional[str] = "/", error: Optional[str] = None, locked: Optional[int] = 0):
    safe_next = _safe_next_url(next)
    # Si ya tiene sesión activa válida y no se solicitó bloqueo explícito, redirigir directamente
    session_token = request.cookies.get("anyd_session")
    if not locked and auth_manager.verify_session_token(session_token):
        return RedirectResponse(url=safe_next, status_code=303)

    logo_b64 = dossier_pdf_generator.get_logo_base64()
    info_msg = "Estación de trabajo bloqueada por seguridad. Introduce tu contraseña para reanudar la consulta." if locked else None

    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "next_url": safe_next,
            "error": error,
            "info_message": info_msg,
            "logo_base64": logo_b64,
            "default_username": ""
        }
    )

@app.post("/login")
async def handle_login(request: Request):
    client_ip = security_shield.get_client_ip(request)

    # 1. Comprobar si la IP está bloqueada por ataques de fuerza bruta
    is_locked, remaining_sec = security_shield.check_login_lockout(client_ip)
    if is_locked:
        minutes = max(1, remaining_sec // 60)
        logo_b64 = dossier_pdf_generator.get_logo_base64()
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "next_url": "/agente",
                "error": f"🚨 ACCESO BLOQUEADO POR SEGURIDAD: Se han detectado demasiados intentos fallidos desde tu IP ({client_ip}). Bloqueo temporal activo durante {minutes} minutos.",
                "logo_base64": logo_b64,
                "default_username": ""
            },
            status_code=429
        )

    # 2. Rate limiter específico para login (máximo 12 intentos/minuto)
    if not security_shield.check_rate_limit(client_ip, is_login=True):
        logo_b64 = dossier_pdf_generator.get_logo_base64()
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "next_url": "/agente",
                "error": "Demasiadas solicitudes en poco tiempo. Por favor, espera 60 segundos.",
                "logo_base64": logo_b64,
                "default_username": ""
            },
            status_code=429
        )

    form_data = await request.form()
    username = str(form_data.get("username", "")).strip()
    password = str(form_data.get("password", "")).strip()
    next_url = _safe_next_url(str(form_data.get("next", "/") or "/"))

    stored_user, stored_hash = auth_manager.get_stored_credentials()

    if username.lower() == stored_user.lower() and auth_manager.verify_password(password, stored_hash):
        # Éxito: restablecer intentos fallidos
        security_shield.reset_failed_login(client_ip)
        token = auth_manager.create_session_token(username, duration_hours=4)
        response = RedirectResponse(url=next_url, status_code=303)
        # Cookie de sesión estricta (sin max_age persistente): se destruye al cerrar el navegador.
        # Flag Secure activo siempre bajo HTTPS (directo o tras proxy Render), permitiendo pruebas HTTP en LAN.
        forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        is_https = (forwarded_proto == "https") or (request.url.scheme == "https")
        response.set_cookie(
            key="anyd_session",
            value=token,
            httponly=True,
            samesite="lax",
            secure=is_https
        )
        return response
    else:
        # Fallo: aplicar tarpitting de 1.2 segundos para neutralizar bots automatizados
        import time
        time.sleep(1.2)
        lock_seconds = security_shield.record_failed_login(client_ip, username)
        logo_b64 = dossier_pdf_generator.get_logo_base64()

        if lock_seconds > 0:
            error_msg = "🚨 HAS SUPERADO EL LÍMITE DE INTENTOS: Tu dirección IP ha sido bloqueada temporalmente durante 15 minutos por el escudo de seguridad."
            status_code = 429
        else:
            attempts_data = security_shield._failed_attempts.get(client_ip, {})
            current_fails = attempts_data.get("count", 1)
            remaining_tries = max(0, security_shield.MAX_FAILED_LOGIN_ATTEMPTS - current_fails)
            error_msg = f"Usuario o contraseña incorrectos. Intentos restantes antes del bloqueo: {remaining_tries}"
            status_code = 401

        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "next_url": next_url,
                "error": error_msg,
                "logo_base64": logo_b64,
                "default_username": username
            },
            status_code=status_code
        )

@app.get("/logout")
def handle_logout():
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie(key="anyd_session")
    return response

@app.get("/bloquear")
@app.get("/lock")
def handle_bloquear():
    """Bloquea inmediatamente la sesión clínica y redirige a la pantalla de login seguro."""
    response = RedirectResponse(url="/login?locked=1", status_code=303)
    response.delete_cookie(key="anyd_session")
    return response


def _webauthn_origin_and_rp(request: Request):
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    scheme = forwarded_proto or request.url.scheme or "http"
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc or "localhost").split(",")[0].strip()
    rp_id = host.split(":")[0].lower()
    origin = f"{scheme}://{host}"
    return origin, rp_id, (scheme == "https")


@app.get("/api/auth/webauthn/login/options")
def api_webauthn_login_options(request: Request):
    client_ip = security_shield.get_client_ip(request)
    if not security_shield.check_endpoint_rate_limit(client_ip, "webauthn_opts", limit_per_minute=30):
        raise HTTPException(status_code=429, detail="Demasiadas solicitudes.")
    cred_ids = webauthn_manager.list_credential_ids(DB_PATH)
    if not cred_ids:
        return {"available": False}
    origin, rp_id, _ = _webauthn_origin_and_rp(request)
    challenge = webauthn_manager.issue_challenge("login", rp_id, origin)
    return {
        "available": True,
        "challenge": challenge,
        "rpId": rp_id,
        "timeout": 60000,
        "userVerification": "preferred",
        "allowCredentials": [{"type": "public-key", "id": cid} for cid in cred_ids],
    }


@app.post("/api/auth/webauthn/login/verify")
async def api_webauthn_login_verify(request: Request):
    client_ip = security_shield.get_client_ip(request)
    is_locked, remaining_sec = security_shield.check_login_lockout(client_ip)
    if is_locked:
        raise HTTPException(status_code=429, detail=f"IP bloqueada temporalmente ({max(1, remaining_sec // 60)} min).")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="JSON inválido.")
    origin, rp_id, is_https = _webauthn_origin_and_rp(request)
    try:
        username = webauthn_manager.verify_assertion(
            db_path=DB_PATH,
            credential_id_b64=str(body.get("id") or ""),
            client_data_b64=str(body.get("clientDataJSON") or ""),
            authenticator_data_b64=str(body.get("authenticatorData") or ""),
            signature_b64=str(body.get("signature") or ""),
            expected_origin=origin,
            expected_rp_id=rp_id,
        )
    except ValueError as exc:
        security_shield.record_failed_login(client_ip, "webauthn")
        raise HTTPException(status_code=401, detail=str(exc))

    security_shield.reset_failed_login(client_ip)
    token = auth_manager.create_session_token(username, duration_hours=4)
    next_url = _safe_next_url(body.get("next"), "/bonos")
    res = JSONResponse({"success": True, "redirect": next_url})
    res.set_cookie(
        key="anyd_session",
        value=token,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return res


@app.post("/api/auth/webauthn/register/options")
def api_webauthn_register_options(request: Request):
    admin_user, _ = auth_manager.get_admin_credentials()
    origin, rp_id, _ = _webauthn_origin_and_rp(request)
    challenge = webauthn_manager.issue_challenge("register", rp_id, origin, admin_user)
    existing = webauthn_manager.list_credential_ids(DB_PATH, admin_user)
    return {
        "challenge": challenge,
        "rp": {"name": "ANyD Nutricionistas", "id": rp_id},
        "user": {
            "id": webauthn_manager.b64u_encode(admin_user.encode("utf-8")),
            "name": admin_user,
            "displayName": "Román · ANyD",
        },
        "pubKeyCredParams": [{"type": "public-key", "alg": -7}],
        "timeout": 60000,
        "attestation": "none",
        "authenticatorSelection": {
            "authenticatorAttachment": "platform",
            "userVerification": "required",
            "residentKey": "preferred",
        },
        "excludeCredentials": [{"type": "public-key", "id": cid} for cid in existing],
    }


@app.post("/api/auth/webauthn/register/verify")
async def api_webauthn_register_verify(request: Request):
    admin_user, _ = auth_manager.get_admin_credentials()
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="JSON inválido.")
    origin, rp_id, _ = _webauthn_origin_and_rp(request)
    try:
        cred_id = webauthn_manager.register_credential(
            db_path=DB_PATH,
            username=admin_user,
            client_data_b64=str(body.get("clientDataJSON") or ""),
            attestation_b64=str(body.get("attestationObject") or ""),
            expected_origin=origin,
            expected_rp_id=rp_id,
            device_label=str(body.get("deviceLabel") or request.headers.get("user-agent", "")[:60]),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"success": True, "credentialId": cred_id, "message": "Acceso por huella activado en este dispositivo."}

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str

@app.post("/api/auth/change-password")
def api_change_password(req: ChangePasswordRequest, request: Request):
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="No autenticado")
    stored_user, stored_hash = auth_manager.get_stored_credentials()
    if not auth_manager.verify_password(req.current_password, stored_hash):
        raise HTTPException(status_code=400, detail="La contraseña actual es incorrecta")
    if len(req.new_password) < 6:
        raise HTTPException(status_code=400, detail="La nueva contraseña debe tener al menos 6 caracteres")
    auth_manager.set_admin_credentials(stored_user, req.new_password)
    return {"success": True, "message": "Contraseña actualizada con éxito"}

@app.get("/reservar", response_class=HTMLResponse)
def page_reservar(request: Request):
    return templates.TemplateResponse(request=request, name="reservar.html")

class ManualBookingRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: str
    client_email: Optional[str] = ""
    client_phone: Optional[str] = ""
    date: str
    time: str
    duration_minutes: Optional[int] = 30
    service: Optional[str] = "Anyd Nutrición Deportiva"
    modality: str = "Presencial"
    notes: Optional[str] = ""
    bono_id: Optional[int] = None

class RescheduleRequest(BaseModel):
    id: int
    date: str
    time: str
    duration_minutes: Optional[int] = 30
    service: Optional[str] = None
    modality: Optional[str] = None
    notes: Optional[str] = None

class ActionAppointmentRequest(BaseModel):
    id: int
    notes: Optional[str] = None

@app.get("/bonos", response_class=HTMLResponse)
def page_bonos(
    request: Request,
    q: Optional[str] = None,
    page: int = 1
):
    return page_admin(request=request, tab="past", q=q, page=page, template_name="bonos.html")

@app.get("/admin", response_class=HTMLResponse)
def page_admin(
    request: Request,
    tab: str = "today",
    q: Optional[str] = None,
    page: int = 1,
    template_name: str = "admin.html"
):
    if tab in ["bonos", "finanzas"]:
        tab = "past"
    conn = get_db()
    cursor = conn.cursor()

    today_str = datetime.now().strftime("%Y-%m-%d")

    # Estadísticas para los contadores
    cursor.execute("SELECT COUNT(*) FROM clients")
    total_clients = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM bonos WHERE status = 'Activo' AND used_sessions < total_sessions")
    active_bonos_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM appointments WHERE appointment_date = ?", (today_str,))
    today_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM appointments WHERE appointment_date > ?", (today_str,))
    future_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM appointments WHERE appointment_date < ?", (today_str,))
    past_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM appointments")
    all_count = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM appointments WHERE status = 'Pendiente de Bono'")
    pending_bono_appts_count = cursor.fetchone()[0]

    # Construcción de la consulta según la pestaña seleccionada (pasado, presente, futuro)
    query_parts = ["SELECT id, bono_id, client_name, client_email, client_phone, appointment_date, appointment_time, modality, status, reminder_sent, notes FROM appointments WHERE 1=1"]
    params = []

    if tab == "today":
        query_parts.append("AND appointment_date = ?")
        params.append(today_str)
        order_clause = "ORDER BY appointment_time ASC"
        limit_clause = ""
    elif tab == "future":
        query_parts.append("AND appointment_date > ?")
        params.append(today_str)
        order_clause = "ORDER BY appointment_date ASC, appointment_time ASC"
        limit_clause = ""
    elif tab == "past":
        query_parts.append("AND appointment_date < ?")
        params.append(today_str)
        order_clause = "ORDER BY appointment_date DESC, appointment_time DESC"
        limit_clause = "LIMIT 100"
    else:  # all
        order_clause = "ORDER BY appointment_date DESC, appointment_time DESC"
        limit_clause = "LIMIT 150"

    if q and q.strip():
        search_term = f"%{q.strip().lower()}%"
        query_parts.append("AND (LOWER(client_name) LIKE ? OR LOWER(client_email) LIKE ? OR client_phone LIKE ?)")
        params.extend([search_term, search_term, search_term])

    full_query = f"{' '.join(query_parts)} {order_clause} {limit_clause}"
    cursor.execute(full_query, params)
    appointments = cursor.fetchall()

    # Obtener lista completa de bonos (Activos y Completados/Agotados) con todos sus metadatos
    cursor.execute("""
    SELECT b.id, b.order_id, b.client_id, b.client_name, COALESCE(NULLIF(b.client_email, ''), c.email, '') as client_email,
           COALESCE(NULLIF(b.client_phone, ''), c.phone, '') as client_phone,
           COALESCE(b.buyer_name, '') as buyer_name,
           COALESCE(b.product_raw, '') as product_raw,
           COALESCE(b.order_note, '') as order_note,
           COALESCE(b.source, 'manual') as source,
           b.tipo_bono, b.purchase_date, b.used_sessions,
           b.total_sessions, b.status, COALESCE(b.price, 0) as price,
           COALESCE(b.forma_pago, 'Online') as forma_pago, COALESCE(b.centro, 'ANYD') as centro,
           COALESCE(b.nutri, 'Román') as nutri,
           COALESCE(b.expiry_grace_until, '') as expiry_grace_until,
           COALESCE(NULLIF(b.photo_url, ''), c.photo_url, '') as photo_url,
           COALESCE(c.lastname, '') as lastname, COALESCE(c.firstname, '') as firstname
    FROM bonos b
    LEFT JOIN clients c ON b.client_id = c.id
    ORDER BY CASE WHEN b.status = 'Activo' THEN 0 ELSE 1 END ASC, b.purchase_date DESC, CAST(b.order_id AS INTEGER) DESC, b.id DESC
    """)
    bonos_raw = cursor.fetchall()

    cursor.execute("""
        SELECT bb.bono_id, bb.client_id, bb.client_name,
               COALESCE(NULLIF(bb.client_email, ''), c.email, '') as client_email
        FROM bono_beneficiaries bb
        LEFT JOIN clients c ON bb.client_id = c.id
        ORDER BY bb.id ASC
    """)
    beneficiaries_by_bono = {}
    for br in cursor.fetchall():
        beneficiaries_by_bono.setdefault(br["bono_id"], []).append({
            "client_id": br["client_id"],
            "client_name": br["client_name"],
            "client_email": br["client_email"] or ""
        })
    
    # Cargar consultas del Excel y citas de la base de datos
    excel_c_map = load_excel_consultations_cache()
    
    cursor.execute("""
        SELECT a.id, a.bono_id, a.client_id, a.client_name, a.appointment_date,
               a.appointment_time, a.modality, a.status, a.notes, a.service
        FROM appointments a
        WHERE (a.bono_id IS NOT NULL OR a.client_id IS NOT NULL)
          AND a.status != 'Cancelada'
        ORDER BY a.appointment_date ASC, a.appointment_time ASC
    """)
    all_appts = [dict(r) for r in cursor.fetchall()]

    appts_by_bono_id = {}
    appts_by_client_id = {}
    appts_by_client_name = {}
    for a in all_appts:
        if a.get("bono_id"):
            appts_by_bono_id.setdefault(a["bono_id"], []).append(a)
        if a.get("client_id"):
            appts_by_client_id.setdefault(a["client_id"], []).append(a)
        if a.get("client_name"):
            clean_name = re.sub(r'\s*[-/].*$', '', a["client_name"]).strip().lower()
            appts_by_client_name.setdefault(clean_name, []).append(a)

    bonos = []
    compound_first_names = [
        "jose joaquin", "juan carlos", "maria del mar", "eva maria", "francisco jose",
        "miguel angel", "jose antonio", "juan jose", "jose manuel", "ana maria", "maria carmen",
        "maria teresa", "maria pilar", "maria dolores", "maria jose", "pedro jose", "jesus maria"
    ]

    last_session_count = 0
    unstarted_count = 0
    ficticio_count = 0
    completed_bonos_count = 0
    por_caducar_count = 0
    caducados_count = 0
    total_available_sessions = 0
    real_active_bonos_count = 0

    for r in bonos_raw:
        item = dict(r)
        b_id = item.get("id")
        item["beneficiaries"] = beneficiaries_by_bono.get(b_id, [])
        item["beneficiary_names"] = [x["client_name"] for x in item["beneficiaries"]]
        c_name = (item.get("client_name") or "").strip()
        ln = (item.get("lastname") or "").strip()
        if not ln or ln.lower() == "none":
            clean = re.sub(r'\s*[-/].*$', '', c_name).strip()
            parts = clean.split()
            if len(parts) > 1:
                clean_l = clean.lower()
                matched = next((cfn for cfn in compound_first_names if clean_l.startswith(cfn + " ")), None)
                if matched:
                    c_len = len(matched.split())
                    ln = " ".join(parts[c_len:]) or parts[-1]
                else:
                    ln = " ".join(parts[1:])
            else:
                ln = clean
        item["lastname"] = ln
        
        # Desglose de consultas del bono (evitar heredar consultas de otro bono del mismo paciente)
        p_id = str(item.get("order_id") or "").strip()
        c_name_clean = re.sub(r'\s*[-/].*$', '', c_name).strip().lower()
        if p_id and not p_id.startswith("MANUAL_"):
            ex_consultas = excel_c_map.get(p_id) or []
        else:
            ex_consultas = excel_c_map.get(c_name.lower()) or excel_c_map.get(c_name_clean) or []
        
        b_id = item.get("id")
        cl_id = item.get("client_id")
        p_date = str(item.get("purchase_date") or "2020-01-01")[:10]
        
        b_appts = appts_by_bono_id.get(b_id, [])
        if not b_appts and cl_id:
            b_appts = [a for a in appts_by_client_id.get(cl_id, []) if str(a.get("appointment_date") or "") >= p_date]
        if not b_appts:
            b_appts = [a for a in appts_by_client_name.get(c_name_clean, []) if str(a.get("appointment_date") or "") >= p_date]
            for ben in item["beneficiaries"]:
                ben_cid = ben.get("client_id")
                ben_name_clean = re.sub(r'\s*[-/].*$', '', ben.get("client_name") or "").strip().lower()
                if ben_cid:
                    b_appts.extend([a for a in appts_by_client_id.get(ben_cid, []) if str(a.get("appointment_date") or "") >= p_date])
                elif ben_name_clean:
                    b_appts.extend([a for a in appts_by_client_name.get(ben_name_clean, []) if str(a.get("appointment_date") or "") >= p_date])
            
        tot = item.get("total_sessions") or 3
        used = item.get("used_sessions") or 0
        today_dt = datetime.now().date()

        def _extract_slot_date(txt):
            s = str(txt or "").strip()
            m_iso = re.search(r'(\d{4})-(\d{2})-(\d{2})', s)
            if m_iso:
                try:
                    return datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).date()
                except Exception:
                    return None
            m_es = re.search(r'(\d{1,2})[\/\-\.](\d{1,2})[\/\-\.](\d{2,4})', s)
            if m_es:
                try:
                    y = int(m_es.group(3))
                    if y < 100:
                        y += 2000
                    return datetime(y, int(m_es.group(2)), int(m_es.group(1))).date()
                except Exception:
                    return None
            return None

        ex_past = [e for e in ex_consultas if not (_extract_slot_date(e.get("text")) and _extract_slot_date(e.get("text")) > today_dt)]
        ex_future_count = len(ex_consultas) - len(ex_past)
        appts_for_bono = appts_by_bono_id.get(b_id, [])
        now_dt_eval = datetime.now()
        appts_past = [
            a for a in appts_for_bono
            if bono_sync_engine.is_appointment_elapsed(
                a.get("appointment_date"), a.get("appointment_time"), a.get("status"), now_dt=now_dt_eval
            )
        ]
        appts_future_count = len(appts_for_bono) - len(appts_past)
        # Si en BD se habían sumado citas futuras antes de esta regla, descontarlas del usado real
        future_counted = max(ex_future_count, appts_future_count)
        effective_db_used = max(0, used - future_counted) if future_counted > 0 and used > max(len(ex_past), len(appts_past)) else used
        num_done = min(tot, max(effective_db_used, len(ex_past), len(appts_past)))
        item["used_sessions"] = num_done
        rem_sessions = max(0, tot - num_done)
        item["remaining_sessions"] = rem_sessions

        # Formato fecha compra DD/MM/YYYY para visualización clara
        raw_pd = str(item.get("purchase_date") or "").strip()[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}$", raw_pd):
            pd_parts = raw_pd.split("-")
            item["purchase_date_display"] = f"{pd_parts[2]}/{pd_parts[1]}/{pd_parts[0]}"
        else:
            item["purchase_date_display"] = raw_pd or "--"

        # Paleta de color diferenciada para CADA tipo de bono
        tb_l = str(item.get("tipo_bono") or "").lower()
        if any(k in tb_l for k in ("compet", "oposit", "oposic")):
            item["bono_key"] = "competicion"
            item["bono_label"] = "Competición y Oposiciones"
            item["bono_icon"] = "🏆"
            item["bono_bg"] = "#FEF3C7"
            item["bono_fg"] = "#92400E"
            item["bono_border"] = "#F59E0B"
        elif any(k in tb_l for k in ("suelta", "individual")) or tot == 1:
            item["bono_key"] = "individual"
            item["bono_label"] = "Sesión Individual"
            item["bono_icon"] = "🎯"
            item["bono_bg"] = "#E0F2FE"
            item["bono_fg"] = "#0369A1"
            item["bono_border"] = "#38BDF8"
        elif ("clínica" in tb_l or "clinica" in tb_l) and ("5" in tb_l or tot == 5):
            item["bono_key"] = "clinica_5"
            item["bono_label"] = "Clínica 5"
            item["bono_icon"] = "🏥"
            item["bono_bg"] = "#F3E8FF"
            item["bono_fg"] = "#6B21A8"
            item["bono_border"] = "#A855F7"
        elif "clínica" in tb_l or "clinica" in tb_l:
            item["bono_key"] = "clinica_3"
            item["bono_label"] = "Clínica 3"
            item["bono_icon"] = "🩺"
            item["bono_bg"] = "#CCFBF1"
            item["bono_fg"] = "#115E59"
            item["bono_border"] = "#14B8A6"
        elif "5" in tb_l or tot == 5:
            item["bono_key"] = "deportiva_5"
            item["bono_label"] = "Deportiva 5"
            item["bono_icon"] = "🏅"
            item["bono_bg"] = "#DBEAFE"
            item["bono_fg"] = "#1E40AF"
            item["bono_border"] = "#3B82F6"
        else:
            item["bono_key"] = "deportiva_3"
            item["bono_label"] = "Deportiva 3"
            item["bono_icon"] = "🏃"
            item["bono_bg"] = "#DCFCE7"
            item["bono_fg"] = "#166534"
            item["bono_border"] = "#22C55E"

        is_ficticio = p_id.upper().startswith("FIC-") or "ficticio" in str(item.get("forma_pago") or "").lower()
        item["is_ficticio"] = is_ficticio

        consult_dates_for_eval = [e.get("text") for e in ex_past] + [a.get("appointment_date") for a in appts_past]
        eval_res = bono_rules.evaluate_bono_state(
            db_status=item.get("status") or "Activo",
            used_sessions=num_done,
            total_sessions=tot,
            purchase_date=raw_pd,
            consultation_dates=consult_dates_for_eval,
            grace_until=item.get("expiry_grace_until"),
            today_dt=today_dt,
        )
        item["computed_state"] = eval_res["computed_state"]
        item["last_activity_display"] = eval_res["last_activity_display"]
        item["days_since_last"] = eval_res["days_since_last"]
        item["needs_expiry_validation"] = eval_res["needs_expiry_validation"]

        if item["computed_state"] == "caducado":
            caducados_count += 1
        elif item["computed_state"] == "completado":
            completed_bonos_count += 1
        else:
            real_active_bonos_count += 1
            total_available_sessions += rem_sessions
            if item["computed_state"] == "por_caducar":
                por_caducar_count += 1
            elif item["computed_state"] == "ultima":
                last_session_count += 1
            elif item["computed_state"] == "nuevo":
                unstarted_count += 1
            if is_ficticio:
                ficticio_count += 1
        
        merged_done = []
        for a in appts_past:
            a_dt = _extract_slot_date(a.get("appointment_date")) or today_dt
            merged_done.append({"date_obj": a_dt, "ex_item": "", "appt_item": a})

        for e in ex_past:
            e_txt = e.get("text") or ""
            e_dt = _extract_slot_date(e_txt)
            matched_entry = next((m for m in merged_done if e_dt and m["date_obj"] == e_dt), None)
            if matched_entry:
                if not matched_entry["ex_item"]:
                    matched_entry["ex_item"] = e_txt
            else:
                merged_done.append({"date_obj": e_dt or datetime(2000, 1, 1).date(), "ex_item": e_txt, "appt_item": None})

        merged_done.sort(key=lambda x: x["date_obj"])

        slots = []
        for i in range(1, tot + 1):
            is_done = i <= num_done
            entry = merged_done[i - 1] if (is_done and i <= len(merged_done)) else None
            ex_item = entry["ex_item"] if entry else ""
            appt_item = entry["appt_item"] if entry else None
            
            d_str = ""
            short_d_str = ""
            nutri_str = item.get("nutri") or "Román"
            mod_str = "Presencial"
            notes_str = ex_item or ""
            t_str = ""
            
            if ex_item:
                m_dt = re.search(r'(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})', ex_item)
                if m_dt:
                    d_str = m_dt.group(1)
                ex_low = ex_item.lower()
                if "patrón" in ex_low or "patron" in ex_low:
                    mod_str = "Entrega de patrón"
                elif "online" in ex_low:
                    mod_str = "Online"
                    
            if appt_item:
                if not d_str:
                    d_str = appt_item.get("appointment_date") or ""
                t_str = appt_item.get("appointment_time") or ""
                mod_str = appt_item.get("modality") or mod_str
                srv_low = (appt_item.get("service") or "").lower()
                if "patrón" in srv_low or "patron" in srv_low or "patrón" in mod_str.lower() or "patron" in mod_str.lower():
                    mod_str = "Entrega de patrón"
                elif "online" in srv_low and mod_str.lower() == "presencial":
                    mod_str = "Online"
                if not notes_str:
                    notes_str = appt_item.get("notes") or ""

            slot_source = ""
            if is_done:
                if appt_item and "reservio" in (appt_item.get("notes") or "").lower():
                    slot_source = "Reservio"
                elif appt_item and "firmada desde control de bonos" in (appt_item.get("notes") or "").lower():
                    slot_source = "Manual"
                elif appt_item:
                    slot_source = "Agenda"
                elif ex_item:
                    slot_source = "Excel"
                else:
                    slot_source = "Registrada"

            iso_d_str = ""
            if appt_item and appt_item.get("appointment_date"):
                iso_d_str = str(appt_item.get("appointment_date"))[:10]
            if d_str:
                # Formatear etiqueta corta DD/MM para la píldora rápida
                if re.match(r'^\d{4}-\d{2}-\d{2}', d_str):
                    parts_d = d_str[:10].split("-")
                    if not iso_d_str:
                        iso_d_str = f"{parts_d[0]}-{parts_d[1]}-{parts_d[2]}"
                    short_d_str = f"{parts_d[2]}/{parts_d[1]}"
                    d_str = f"{parts_d[2]}/{parts_d[1]}/{parts_d[0]}"
                else:
                    parts_d = re.split(r'[\/\-\.]', d_str)
                    if len(parts_d) >= 2:
                        short_d_str = f"{parts_d[0].zfill(2)}/{parts_d[1].zfill(2)}"
                        if not iso_d_str and len(parts_d) >= 3:
                            yy = parts_d[2] if len(parts_d[2]) == 4 else f"20{parts_d[2]}"
                            iso_d_str = f"{yy}-{parts_d[1].zfill(2)}-{parts_d[0].zfill(2)}"
                    else:
                        short_d_str = d_str
                    
            mod_low = (mod_str or "").lower()
            if "patrón" in mod_low or "patron" in mod_low:
                slot_kind = "patron"
                mod_str = "Entrega de patrón"
            elif "online" in mod_low:
                slot_kind = "online"
                mod_str = "Online"
            else:
                slot_kind = "presencial"
                mod_str = "Presencial"

            slots.append({
                "slot_number": i,
                "slot_label": f"Consulta {i}",
                "is_done": is_done,
                "status": "Realizada" if is_done else "Disponible",
                "source": slot_source,
                "date": d_str,
                "iso_date": iso_d_str,
                "short_date": short_d_str or (f"{i}ª OK" if is_done else f"{i}ª libre"),
                "time": t_str,
                "nutri": nutri_str,
                "modality": mod_str,
                "slot_kind": slot_kind,
                "service": (appt_item.get("service") or ("Entrega de patrón" if slot_kind == "patron" else "Anyd Nutrición Deportiva")) if appt_item else ("Entrega de patrón" if slot_kind == "patron" else "Anyd Nutrición Deportiva"),
                "appointment_id": appt_item.get("id") if appt_item else None,
                "notes": notes_str,
                "patient_name": (appt_item.get("client_name") or "") if appt_item else ""
            })
            
        item["consultation_slots"] = slots
        bonos.append(item)

    # Obtener lista completa de clientes (para alta de nuevos bonos)
    clients_list = _fetch_clients_ordered_by_bono(cursor)

    # Lista filtrada para el modal de Nueva Reserva:
    # Solo pacientes con bono en vigor (no caducado/completado y <=10 meses o con prórroga vigente)
    # o que hayan adquirido un bono en los últimos 6 meses.
    cutoff_6m = (today_dt - timedelta(days=183)).strftime("%Y-%m-%d")
    cutoff_10m = (today_dt - timedelta(days=305)).strftime("%Y-%m-%d")
    eligible_client_ids = set()
    eligible_client_names = set()
    for b_item in bonos:
        pd_iso = (b_item.get("purchase_date") or "").strip()[:10]
        grace_iso = (b_item.get("expiry_grace_until") or "").strip()[:10]
        st = (b_item.get("computed_state") or "").lower()
        is_recent_6m = bool(pd_iso and len(pd_iso) == 10 and pd_iso >= cutoff_6m)
        is_active_valid = (
            st not in ("caducado", "completado")
            and (
                (pd_iso and len(pd_iso) == 10 and pd_iso >= cutoff_10m)
                or (grace_iso and len(grace_iso) == 10 and grace_iso >= today_str)
            )
        )
        if is_active_valid or is_recent_6m:
            if b_item.get("client_id"):
                eligible_client_ids.add(b_item["client_id"])
            if b_item.get("client_name"):
                eligible_client_names.add(b_item["client_name"].strip().lower())
            for ben in (b_item.get("beneficiaries") or []):
                if isinstance(ben, dict):
                    if ben.get("client_id"):
                        eligible_client_ids.add(ben["client_id"])
                    if ben.get("client_name"):
                        eligible_client_names.add(ben["client_name"].strip().lower())
                elif isinstance(ben, str) and ben.strip():
                    eligible_client_names.add(ben.strip().lower())

    booking_clients_list = [
        c for c in clients_list
        if (c["id"] in eligible_client_ids) or ((c["fullname"] or "").strip().lower() in eligible_client_names)
    ]

    # Construir histórico completo de bonos por deportista (más reciente primero)
    client_bonos_map: Dict[str, List[Dict[str, Any]]] = {}
    client_active_bono_lookup: Dict[int, Optional[int]] = {}
    try:
        for r_cb in cursor.execute("SELECT id, active_bono_id FROM clients WHERE active_bono_id IS NOT NULL").fetchall():
            client_active_bono_lookup[int(r_cb["id"])] = int(r_cb["active_bono_id"])
    except Exception:
        pass

    for b_item in bonos:
        cid_raw = b_item.get("client_id")
        if not cid_raw:
            continue
        cid_key = str(cid_raw)
        entry = {
            "id": b_item.get("id"),
            "order_id": b_item.get("order_id") or "",
            "tipo_bono": b_item.get("tipo_bono") or "",
            "purchase_date": (b_item.get("purchase_date") or "")[:10],
            "purchase_date_display": b_item.get("purchase_date_display") or "--",
            "used_sessions": int(b_item.get("used_sessions") or 0),
            "total_sessions": int(b_item.get("total_sessions") or 0),
            "price": float(b_item.get("price") or 0.0),
            "status": b_item.get("status") or "Activo",
            "computed_state": b_item.get("computed_state") or "activo",
            "is_current": False,
        }
        client_bonos_map.setdefault(cid_key, []).append(entry)

    latest_bono_id_by_client: Dict[str, Optional[int]] = {}
    for cid_key, hist in client_bonos_map.items():
        hist.sort(key=lambda x: ((x.get("purchase_date") or "1970-01-01"), int(x.get("id") or 0)), reverse=True)
        cid_int = int(cid_key)
        target_id = client_active_bono_lookup.get(cid_int)
        if not target_id or all(h["id"] != target_id for h in hist):
            target_id = next(
                (h["id"] for h in hist if str(h.get("status") or "").lower() == "activo" and h["used_sessions"] < h["total_sessions"]),
                hist[0]["id"] if hist else None,
            )
        latest_bono_id_by_client[cid_key] = target_id
        for h in hist:
            h["is_current"] = (h["id"] == target_id)

    for b_item in bonos:
        cid_raw = b_item.get("client_id")
        cid_key = str(cid_raw) if cid_raw else ""
        hist = client_bonos_map.get(cid_key, [])
        b_item["client_bonos_count"] = len(hist) if hist else 1
        b_item["is_latest_for_client"] = (b_item.get("id") == latest_bono_id_by_client.get(cid_key)) if hist else True

    next_bono_code = crm_manager.next_bono_order_code(cursor)

    conn.close()

    stats = {
        "total_clients": total_clients,
        "active_bonos": real_active_bonos_count or active_bonos_count,
        "last_session_bonos": last_session_count,
        "unstarted_bonos": unstarted_count,
        "ficticio_bonos": ficticio_count,
        "por_caducar_bonos": por_caducar_count,
        "caducados_bonos": caducados_count,
        "completed_bonos": completed_bonos_count,
        "pending_bono_appts": pending_bono_appts_count,
        "total_available_sessions": total_available_sessions,
        "today_count": today_count,
        "future_count": future_count,
        "past_count": past_count,
        "all_count": all_count,
        "today_str": today_str
    }

    bonos_slots_json = json.dumps({str(b["id"]): b["consultation_slots"] for b in bonos}, ensure_ascii=False)
    client_bonos_map_json = json.dumps(client_bonos_map, ensure_ascii=False)

    return templates.TemplateResponse(request=request, name=template_name, context={
        "stats": stats,
        "appointments": appointments,
        "bonos": bonos,
        "bonos_slots_json": bonos_slots_json,
        "client_bonos_map_json": client_bonos_map_json,
        "next_bono_code": next_bono_code,
        "clients_list": clients_list,
        "booking_clients_list": booking_clients_list,
        "current_tab": tab,
        "search_query": q or "",
        "is_staging": os.environ.get("ENV") == "staging",
        "active_excel_name": os.path.basename(excel_manager.EXCEL_PATH),
        "active_excel_path": excel_manager.EXCEL_PATH
    })

@app.get("/api/appointments/breakdown")
def api_appointments_breakdown(
    scope: str = "month",
    year: Optional[int] = None,
    month: Optional[int] = None,
):
    """Devuelve el desglose de consultas por tipo de servicio, modalidad y centro."""
    return finance_engine.build_appointments_breakdown(
        db_path=DB_PATH,
        scope=scope,
        year=year,
        month=month,
    )


@app.get("/api/calendar/events")
def get_calendar_events(start: Optional[str] = None, end: Optional[str] = None):
    conn = get_db()
    cursor = conn.cursor()

    query = """
        SELECT a.id, a.bono_id, a.client_id, a.client_name, a.client_email, a.client_phone,
               a.appointment_date, a.appointment_time, a.duration_minutes, a.modality, a.status,
               a.notes, a.service, b.order_id as bono_order_id, b.tipo_bono as bono_tipo
        FROM appointments a
        LEFT JOIN bonos b ON a.bono_id = b.id
        WHERE a.status != 'Cancelada'
    """
    params = []

    if start and end:
        start_date = start[:10]
        end_date = end[:10]
        query += " AND a.appointment_date >= ? AND a.appointment_date <= ?"
        params.extend([start_date, end_date])

    cursor.execute(query, params)
    rows = cursor.fetchall()

    events = []
    for r in rows:
        time_str = r["appointment_time"] or "10:00"
        if len(time_str) >= 5 and ":" in time_str:
            parts = time_str.split(":")
            hh = int(parts[0])
            mm = int(parts[1][:2])
        else:
            hh, mm = 10, 0

        duration = r["duration_minutes"] if ("duration_minutes" in r.keys() and r["duration_minutes"]) else 30
        try:
            start_dt = datetime.strptime(f"{r['appointment_date']} {hh:02d}:{mm:02d}", "%Y-%m-%d %H:%M")
            end_dt = start_dt + timedelta(minutes=duration)
            start_iso = start_dt.strftime("%Y-%m-%dT%H:%M:00")
            end_iso = end_dt.strftime("%Y-%m-%dT%H:%M:00")
        except:
            start_iso = f"{r['appointment_date']}T{hh:02d}:{mm:02d}:00"
            end_iso = f"{r['appointment_date']}T{hh:02d}:{(mm+duration)%60:02d}:00"

        service_title = r["service"] if ("service" in r.keys() and r["service"]) else "Anyd Nutrición Deportiva"
        modality = r["modality"] or "Presencial"
        notes = (r["notes"] or "").lower()

        # Asignar color y servicio igual que Reservio
        bg_color = "#DBEAFE"  # Azul pastel Reservio
        border_color = "#93C5FD"
        text_color = "#1E40AF"

        s_lower = service_title.lower()
        if "catedral" in s_lower:
            service_title = "CF Catedral Nutrición"
            bg_color = "#E9D5FF"  # Lila
            border_color = "#C084FC"
            text_color = "#6B21A8"
        elif "clínica" in s_lower or "clinica" in s_lower:
            service_title = "Anyd Nutrición Clínica"
            bg_color = "#CCFBF1"  # Turquesa
            border_color = "#5EEAD4"
            text_color = "#115E59"
        elif "tracius" in s_lower:
            service_title = "Tracius Nutrición Deportiva"
            bg_color = "#E0E7FF"  # Azul pizarra
            border_color = "#A5B4FC"
            text_color = "#3730A3"
        elif "patrón" in s_lower or "patron" in s_lower:
            service_title = "Entrega de patrón"
            bg_color = "#FEF3C7"  # Ámbar entrega de patrón
            border_color = "#F59E0B"
            text_color = "#92400E"
        elif "informativa" in s_lower:
            service_title = "Sesión informativa"
            bg_color = "#F1F5F9"  # Gris neutro
            border_color = "#CBD5E1"
            text_color = "#475569"
        elif "online" in s_lower or ("online" in modality.lower() and "deportiva" not in s_lower):
            service_title = "Anyd Consulta OnLine"
            bg_color = "#FEF08A"  # Amarillo/Lima Reservio
            border_color = "#FACC15"
            text_color = "#854D0E"
        else:
            service_title = "Anyd Nutrición Deportiva"
            bg_color = "#DBEAFE"  # Azul pastel Reservio
            border_color = "#93C5FD"
            text_color = "#1E40AF"

        bono_order_id = r["bono_order_id"] if "bono_order_id" in r.keys() and r["bono_order_id"] else ""
        bono_tipo = r["bono_tipo"] if "bono_tipo" in r.keys() and r["bono_tipo"] else ""
        event_title = f"{r['client_name']} · #{bono_order_id}" if bono_order_id else r["client_name"]
        if r["status"] == "Pendiente de Bono":
            bg_color = "#FEF3C7"
            border_color = "#F59E0B"
            text_color = "#92400E"
            event_title = f"⏳ {r['client_name']} (Pendiente Bono)"

        events.append({
            "id": r["id"],
            "title": event_title,
            "start": start_iso,
            "end": end_iso,
            "backgroundColor": bg_color,
            "borderColor": border_color,
            "textColor": text_color,
            "extendedProps": {
                "client_id": r["client_id"],
                "client_name": r["client_name"],
                "email": r["client_email"] or "",
                "phone": r["client_phone"] or "",
                "service": service_title,
                "modality": modality,
                "status": r["status"],
                "notes": r["notes"] or "",
                "bono_id": r["bono_id"],
                "bono_order_id": bono_order_id,
                "bono_tipo": bono_tipo,
                "date": r["appointment_date"],
                "time": f"{hh:02d}:{mm:02d}",
                "duration_minutes": duration
            }
        })

    conn.close()

    # Inyectar festivos cerrados oficiales de Alcorcón, Comunidad de Madrid y Nacionales
    try:
        start_d = start[:10] if start else None
        end_d = end[:10] if end else None
        holidays = holidays_manager.get_holidays_list(start_d, end_d)
        for h in holidays:
            if h.get("is_closed", 1):
                h_date = h["date"]
                colors = h.get("colors") or holidays_manager.get_holiday_colors(h.get("scope", ""), h.get("name", ""), h.get("color"))
                events.append({
                    "id": f"holiday_{h['id']}",
                    "title": f"{colors['icon']} {colors['concept'].upper()}: {h['name']}",
                    "start": f"{h_date}T09:00:00",
                    "end": f"{h_date}T21:00:00",
                    "backgroundColor": colors["bg"],
                    "borderColor": colors["border"],
                    "textColor": colors["text"],
                    "editable": False,
                    "startEditable": False,
                    "durationEditable": False,
                    "extendedProps": {
                        "client_name": f"{colors['icon']} {h['name']}",
                        "service": f"{colors['concept']} ({h.get('scope', 'Bloqueo')})",
                        "duration_minutes": 720,
                        "is_holiday": True,
                        "holiday_id": h["id"],
                        "holiday_name": h["name"],
                        "scope": h.get("scope", "Bloqueo"),
                        "concept": colors["concept"],
                        "color": h.get("color") or colors["border"],
                        "notes": f"Día bloqueado por {colors['concept']}: {h['name']}."
                    }
                })
    except Exception as e:
        print(f"Error cargando festivos en calendario: {e}")

    return events

@app.get("/calendar.ics")
@app.get("/calendar/sync.ics")
@app.get("/api/calendar/export.ics")
def export_calendar_ics(request: Request, token: Optional[str] = None):
    """
    Feed iCalendar (.ics) para Google Calendar. Requiere sesión o ?token=CALENDAR_FEED_TOKEN.
    No incluye email ni notas clínicas (minimización RGPD).
    """
    import hmac as _hmac
    feed_token = os.environ.get("CALENDAR_FEED_TOKEN", "").strip()
    token_ok = bool(feed_token and token and _hmac.compare_digest(feed_token, token))
    session_ok = bool(auth_manager.verify_session_token(request.cookies.get("anyd_session")))
    if not (token_ok or session_ok):
        raise HTTPException(status_code=401, detail="Feed protegido: token no válido.")
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT id, client_name, client_email, client_phone, appointment_date, appointment_time, duration_minutes, modality, notes, service
    FROM appointments
    WHERE status != 'Cancelada' AND appointment_date >= date('now', '-30 days')
    ORDER BY appointment_date ASC, appointment_time ASC
    """)
    rows = cursor.fetchall()
    conn.close()

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ANyD Nutricionistas//Sistema de Reservas//ES",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Citas ANyD Nutricionistas",
        "X-WR-TIMEZONE:Europe/Madrid",
        "BEGIN:VTIMEZONE",
        "TZID:Europe/Madrid",
        "X-LIC-LOCATION:Europe/Madrid",
        "BEGIN:DAYLIGHT",
        "TZOFFSETFROM:+0100",
        "TZOFFSETTO:+0200",
        "TZNAME:CEST",
        "DTSTART:19700329T020000",
        "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
        "END:DAYLIGHT",
        "BEGIN:STANDARD",
        "TZOFFSETFROM:+0200",
        "TZOFFSETTO:+0100",
        "TZNAME:CET",
        "DTSTART:19701025T030000",
        "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU",
        "END:STANDARD",
        "END:VTIMEZONE"
    ]

    for r in rows:
        try:
            date_str = r["appointment_date"]
            time_str = r["appointment_time"] or "10:00"
            if len(time_str) >= 5 and ":" in time_str:
                parts = time_str.split(":")
                hh = int(parts[0])
                mm = int(parts[1][:2])
            else:
                hh, mm = 10, 0
            duration = r["duration_minutes"] if ("duration_minutes" in r.keys() and r["duration_minutes"]) else 30

            start_dt = datetime.strptime(f"{date_str} {hh:02d}:{mm:02d}", "%Y-%m-%d %H:%M")
            end_dt = start_dt + timedelta(minutes=duration)

            dt_stamp = datetime.now().strftime("%Y%m%dT%H%M%SZ")
            dt_start = start_dt.strftime("%Y%m%dT%H%M00")
            dt_end = end_dt.strftime("%Y%m%dT%H%M00")

            service_label = r["service"] if ("service" in r.keys() and r["service"]) else "Nutrición Deportiva"
            modality_label = r["modality"] or "Presencial"
            summary = f"{r['client_name']} - {service_label} ({modality_label})"
            location = "ANyD Nutricionistas (Alcorcón)" if modality_label.lower() == "presencial" else "Online / Videollamada"
            desc = f"Deportista: {r['client_name']}\\nServicio: {service_label}\\nModalidad: {modality_label}"

            lines.append("BEGIN:VEVENT")
            lines.append(f"UID:anyd-appt-{r['id']}@anyd.es")
            lines.append(f"DTSTAMP:{dt_stamp}")
            lines.append(f"DTSTART;TZID=Europe/Madrid:{dt_start}")
            lines.append(f"DTEND;TZID=Europe/Madrid:{dt_end}")
            lines.append(f"SUMMARY:{summary}")
            lines.append(f"LOCATION:{location}")
            lines.append(f"DESCRIPTION:{desc}")
            lines.append("STATUS:CONFIRMED")
            lines.append("END:VEVENT")
        except:
            continue

    # 2. Inyectar días bloqueados, festivos, congresos y vacaciones para Google Calendar
    try:
        holidays = holidays_manager.get_holidays_list()
        for h in holidays:
            if h.get("is_closed", 1):
                h_date_raw = h["date"]
                h_date_clean = h_date_raw.replace("-", "")
                colors = h.get("colors") or holidays_manager.get_holiday_colors(h.get("scope", ""), h.get("name", ""), h.get("color"))
                summary = f"{colors['icon']} {colors['concept'].upper()}: {h['name']} (Bloqueado ANyD)"
                desc = f"Concepto: {colors['concept']}\nÁmbito: {h.get('scope', 'Bloqueo')}\nEstado: Clínica Cerrada / Sin Citas Disponibles"

                # DTEND para evento de día completo en VCALENDAR es exclusivo (+1 día)
                h_next_day = (datetime.strptime(h_date_raw, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y%m%d")

                lines.append("BEGIN:VEVENT")
                lines.append(f"UID:anyd-holiday-{h['id']}@anyd.es")
                lines.append(f"DTSTAMP:{datetime.now().strftime('%Y%m%dT%H%M%SZ')}")
                lines.append(f"DTSTART;VALUE=DATE:{h_date_clean}")
                lines.append(f"DTEND;VALUE=DATE:{h_next_day}")
                lines.append(f"SUMMARY:{summary}")
                lines.append(f"DESCRIPTION:{desc}")
                lines.append("STATUS:CONFIRMED")
                lines.append("TRANSP:OPAQUE")
                lines.append("END:VEVENT")
    except Exception as e:
        print(f"Error exportando festivos a iCalendar: {e}")

    lines.append("END:VCALENDAR")
    ics_content = "\r\n".join(lines)
    return Response(content=ics_content, media_type="text/calendar; charset=utf-8", headers={
        "Content-Disposition": "attachment; filename=citas_anyd.ics",
        "Cache-Control": "no-cache, no-store, must-revalidate"
    })

@app.get("/api/client-history")
def get_client_history(name: Optional[str] = None, email: Optional[str] = None, client_id: Optional[int] = None):
    """
    Devuelve la ficha completa del deportista: datos de contacto, bonos activos/pasados,
    citas asistidas/pasadas, citas futuras/programadas y mediciones de Tanita MC-580.
    """
    conn = get_db()
    cursor = conn.cursor()

    client = None
    if client_id:
        cursor.execute("SELECT id, fullname, email, phone, note FROM clients WHERE id = ?", (client_id,))
        client = cursor.fetchone()
    elif email and email.strip():
        cursor.execute("SELECT id, fullname, email, phone, note FROM clients WHERE LOWER(email) = ?", (email.strip().lower(),))
        client = cursor.fetchone()
    elif name and name.strip():
        cursor.execute("SELECT id, fullname, email, phone, note FROM clients WHERE LOWER(fullname) LIKE ? ORDER BY id DESC LIMIT 1", (f"%{name.strip().lower()}%",))
        client = cursor.fetchone()

    client_name = client["fullname"] if client else (name or "")
    c_id = client["id"] if client else None

    # Bonos del deportista
    cursor.execute("""
    SELECT id, order_id, tipo_bono, purchase_date, total_sessions, used_sessions, status
    FROM bonos
    WHERE (client_id = ? OR LOWER(client_name) LIKE ?)
    ORDER BY id DESC
    """, (c_id, f"%{client_name.strip().lower()}%"))
    bonos = [dict(b) for b in cursor.fetchall()]

    # Citas completas del deportista (incluyendo servicio y detalles)
    cursor.execute("""
    SELECT id, bono_id, client_id, client_name, client_email, client_phone,
           appointment_date, appointment_time, duration_minutes, modality, service, status, notes, created_at
    FROM appointments
    WHERE (client_id = ? OR LOWER(client_name) LIKE ?)
    ORDER BY appointment_date ASC, appointment_time ASC
    LIMIT 300
    """, (c_id, f"%{client_name.strip().lower()}%"))
    raw_appts = [dict(a) for a in cursor.fetchall()]

    # Si el cliente no estaba en tabla clients, rescatar datos de contacto de appointments o bonos
    if not client:
        cand_email = ""
        cand_phone = ""
        for a in raw_appts:
            if not cand_email and a.get("client_email"):
                cand_email = a.get("client_email")
            if not cand_phone and a.get("client_phone"):
                cand_phone = a.get("client_phone")
        client_dict = {
            "id": None,
            "fullname": client_name,
            "email": cand_email,
            "phone": cand_phone,
            "notes": ""
        }
    else:
        client_dict = dict(client)
        if not client_dict.get("email"):
            for a in raw_appts:
                if a.get("client_email"):
                    client_dict["email"] = a.get("client_email")
                    break
        if not client_dict.get("phone"):
            for a in raw_appts:
                if a.get("client_phone"):
                    client_dict["phone"] = a.get("client_phone")
                    break

    # Separar reservas futuras vs reservas pasadas
    today_str = datetime.now().strftime("%Y-%m-%d")
    future_appts = []
    past_appts = []

    for a in raw_appts:
        appt_date = (a.get("appointment_date") or "").strip()
        status = (a.get("status") or "").strip()

        if appt_date > today_str:
            future_appts.append(a)
        elif appt_date == today_str:
            if status.lower() in ("completada", "asistida", "realizada"):
                past_appts.append(a)
            else:
                future_appts.append(a)
        else:
            past_appts.append(a)

    # Ordenar futuras en orden cronológico ascendente (la más próxima primero)
    future_appts.sort(key=lambda x: (x.get("appointment_date") or "", x.get("appointment_time") or ""))
    # Ordenar pasadas en orden cronológico descendente (la más reciente primero)
    past_appts.sort(key=lambda x: (x.get("appointment_date") or "", x.get("appointment_time") or ""), reverse=True)

    # Histórico de pesajes Tanita MC-580
    cursor.execute("""
    SELECT id, measurement_date, weight, bmi, fat_percent, fat_mass, muscle_mass, ffm, water_percent, bone_mass, visceral_fat, bmr_cunningham, skinfolds_json, perimeters_json, sum_skinfolds, waist_cm, hip_cm, created_at
    FROM tanita_measurements
    WHERE (client_id = ? OR LOWER(client_name) LIKE ?)
    ORDER BY measurement_date DESC, id DESC
    LIMIT 30
    """, (c_id, f"%{client_name.strip().lower()}%"))
    tanita_records = [dict(t) for t in cursor.fetchall()]

    conn.close()

    return {
        "client": client_dict,
        "bonos": bonos,
        "appointments": sorted(raw_appts, key=lambda x: (x.get("appointment_date") or "", x.get("appointment_time") or ""), reverse=True),
        "future_appointments": future_appts,
        "past_appointments": past_appts,
        "tanita": tanita_records,
        "stats": {
            "future_count": len(future_appts),
            "past_count": len(past_appts),
            "total_count": len(raw_appts),
            "active_bonos": len([b for b in bonos if b.get("status") == "Activo"]),
            "tanita_count": len(tanita_records)
        }
    }

@app.get("/api/client-details")
def get_client_details(name: str):
    """
    Endpoint de autocompletado rápido: busca un deportista por nombre
    y devuelve su email, teléfono, notas y su bono activo (nº de bono/pedido y sesiones).
    """
    conn = get_db()
    cursor = conn.cursor()

    name_clean = name.strip().lower()

    # Buscar cliente
    cursor.execute("""
    SELECT id, fullname, email, phone, note FROM clients
    WHERE LOWER(fullname) LIKE ? OR LOWER(fullname) = ?
    ORDER BY CASE WHEN LOWER(fullname) = ? THEN 1 ELSE 2 END, id DESC LIMIT 1
    """, (f"%{name_clean}%", name_clean, name_clean))
    client = cursor.fetchone()

    client_id = client["id"] if client else None
    client_name = client["fullname"] if client else name
    client_email = client["email"] if client and client["email"] else ""
    client_phone = client["phone"] if client and client["phone"] else ""
    client_note = client["note"] if client and client["note"] else ""

    # Buscar bono activo más reciente (priorizando active_bono_id del cliente)
    cursor.execute("""
    SELECT id, order_id, tipo_bono, total_sessions, used_sessions, status, purchase_date
    FROM bonos
    WHERE (client_id = ? OR LOWER(client_name) LIKE ?)
      AND status = 'Activo' AND used_sessions < total_sessions
    ORDER BY
      CASE WHEN id = (SELECT active_bono_id FROM clients WHERE id = bonos.client_id) THEN 0 ELSE 1 END,
      COALESCE(NULLIF(purchase_date, ''), '1970-01-01') DESC,
      id DESC
    LIMIT 1
    """, (client_id, f"%{name_clean}%"))
    bono_row = cursor.fetchone()

    cursor.execute("""
    SELECT COUNT(*) FROM bonos
    WHERE client_id = ? OR LOWER(client_name) LIKE ?
    """, (client_id, f"%{name_clean}%"))
    bonos_total_count = int((cursor.fetchone() or [0])[0])

    bono_info = None
    if bono_row:
        remaining = bono_row["total_sessions"] - bono_row["used_sessions"]
        bono_info = {
            "id": bono_row["id"],
            "order_id": bono_row["order_id"] or f"BONO-{bono_row['id']}",
            "tipo_bono": bono_row["tipo_bono"],
            "total_sessions": bono_row["total_sessions"],
            "used_sessions": bono_row["used_sessions"],
            "remaining_sessions": remaining,
            "status": bono_row["status"],
            "is_active": True,
            "bonos_total_count": bonos_total_count,
        }
    else:
        # Si no tiene activo, buscar el último bono histórico para avisar
        cursor.execute("""
        SELECT id, order_id, tipo_bono, total_sessions, used_sessions, status
        FROM bonos
        WHERE client_id = ? OR LOWER(client_name) LIKE ?
        ORDER BY COALESCE(NULLIF(purchase_date, ''), '1970-01-01') DESC, id DESC LIMIT 1
        """, (client_id, f"%{name_clean}%"))
        last_bono = cursor.fetchone()
        if last_bono:
            bono_info = {
                "id": None,
                "order_id": last_bono["order_id"],
                "tipo_bono": last_bono["tipo_bono"],
                "total_sessions": last_bono["total_sessions"],
                "used_sessions": last_bono["used_sessions"],
                "remaining_sessions": 0,
                "status": last_bono["status"],
                "is_active": False,
                "is_exhausted": True,
                "bonos_total_count": bonos_total_count,
            }

    conn.close()

    return {
        "found": bool(client or bono_info),
        "id": client_id,
        "name": client_name,
        "email": client_email,
        "phone": client_phone,
        "note": client_note,
        "bono": bono_info,
        "bonos_total_count": bonos_total_count,
    }

def _resolve_active_bono_by_email(cursor, email_clean: str):
    """Resuelve en servidor el deportista y su bono activo con sesiones disponibles a partir del email."""
    if not email_clean or "@" not in email_clean:
        return None, None
    cursor.execute("SELECT id, fullname, phone, active_bono_id FROM clients WHERE LOWER(email) = ? LIMIT 1", (email_clean,))
    client = cursor.fetchone()
    bono = None
    if client and client["active_bono_id"]:
        cursor.execute("""
            SELECT id, order_id, client_id, client_name, client_email, tipo_bono, total_sessions, used_sessions
            FROM bonos
            WHERE id = ? AND status = 'Activo' AND used_sessions < total_sessions
        """, (client["active_bono_id"],))
        bono = cursor.fetchone()
    if not bono:
        cursor.execute("""
            SELECT id, order_id, client_id, client_name, client_email, tipo_bono, total_sessions, used_sessions
            FROM bonos
            WHERE LOWER(client_email) = ? AND status = 'Activo' AND used_sessions < total_sessions
            ORDER BY COALESCE(NULLIF(purchase_date, ''), '1970-01-01') DESC, id DESC LIMIT 1
        """, (email_clean,))
        bono = cursor.fetchone()
    if not bono and client:
        cursor.execute("""
            SELECT DISTINCT b.id, b.order_id, b.client_id, b.client_name, b.client_email, b.tipo_bono, b.total_sessions, b.used_sessions, b.purchase_date
            FROM bonos b
            LEFT JOIN bono_beneficiaries bb ON bb.bono_id = b.id
            WHERE (b.client_id = ? OR bb.client_id = ? OR LOWER(b.client_name) = ?)
              AND b.status = 'Activo' AND b.used_sessions < b.total_sessions
            ORDER BY COALESCE(NULLIF(b.purchase_date, ''), '1970-01-01') DESC, b.id DESC LIMIT 1
        """, (client["id"], client["id"], (client["fullname"] or "").strip().lower()))
        bono = cursor.fetchone()
    return client, bono


@app.get("/api/check-client")
def check_client(email: str, request: Request):
    client_ip = security_shield.get_client_ip(request)
    if not security_shield.check_endpoint_rate_limit(client_ip, "check_client", limit_per_minute=10):
        raise HTTPException(status_code=429, detail="Demasiadas comprobaciones. Espera un minuto e inténtalo de nuevo.")

    email_clean = (email or "").strip().lower()
    conn = get_db()
    cursor = conn.cursor()
    client, bono = _resolve_active_bono_by_email(cursor, email_clean)
    conn.close()

    if not bono:
        return {"found": False, "has_active_bono": False}

    remaining = bono["total_sessions"] - bono["used_sessions"]
    display_name = (client["fullname"] if client and client["fullname"] else bono["client_name"]) or "Deportista"
    return {
        "found": True,
        "has_active_bono": True,
        "name": display_name,
        "email": email_clean,
        "tipo_bono": bono["tipo_bono"],
        "total_sessions": bono["total_sessions"],
        "used_sessions": bono["used_sessions"],
        "remaining_sessions": remaining
    }

@app.get("/api/available-slots")
def get_available_slots(date: str):
    """
    Calcula las franjas horarias disponibles para una fecha específica.
    Por defecto: turnos de mañana (10:00 - 13:30) y tarde (16:00 - 20:00) en intervalos de 30 minutos.
    Comprueba festivos de Alcorcón/Madrid/Nacionales y colisiones exactas.
    """
    # 1. Comprobar si la fecha es festivo oficial o día bloqueado cerrado
    is_h, h_info = holidays_manager.is_holiday(date)
    if is_h:
        return {
            "slots": [],
            "closed": True,
            "is_holiday": True,
            "holiday_name": h_info["name"],
            "scope": h_info["scope"],
            "message": f"Clínica ANyD CERRADA por festividad ({h_info['scope']}): {h_info['name']}."
        }

    # 2. Consultar la oferta de franjas horarias configurada por Román (schedule_manager)
    offered = schedule_manager.get_offered_slots_for_date(date)
    if not offered.get("is_open", False):
        day_label = offered.get("day_name", "este día")
        notes_txt = f" ({offered['notes']})" if offered.get("notes") else ""
        return {
            "slots": [],
            "closed": True,
            "message": f"Clínica sin consultas ofertadas para {day_label}{notes_txt}."
        }

    all_slots = offered.get("slots", [])
    if not all_slots:
        return {
            "slots": [],
            "closed": True,
            "message": f"No hay franjas de 30 min ofertadas para este {offered.get('day_name', 'día')}."
        }

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT appointment_time, duration_minutes FROM appointments
    WHERE appointment_date = ? AND status != 'Cancelada'
    """, (date,))
    booked_rows = cursor.fetchall()
    conn.close()

    # Comprobación de solapamiento dinámico
    available = []
    slot_duration = 30  # Duración por norma general (30 minutos)

    for slot_time in all_slots:
        try:
            slot_start = datetime.strptime(f"{date} {slot_time}", "%Y-%m-%d %H:%M")
            slot_end = slot_start + timedelta(minutes=slot_duration)
            overlap = False

            for b in booked_rows:
                b_time = b["appointment_time"] or "10:00"
                if len(b_time) >= 5 and ":" in b_time:
                    parts = b_time.split(":")
                    b_hh = int(parts[0])
                    b_mm = int(parts[1][:2])
                else:
                    b_hh, b_mm = 10, 0
                b_dur = b["duration_minutes"] if ("duration_minutes" in b.keys() and b["duration_minutes"]) else 30

                b_start = datetime.strptime(f"{date} {b_hh:02d}:{b_mm:02d}", "%Y-%m-%d %H:%M")
                b_end = b_start + timedelta(minutes=b_dur)

                # Hay colisión si los intervalos se solapan
                if max(slot_start, b_start) < min(slot_end, b_end):
                    overlap = True
                    break

            if not overlap:
                available.append(slot_time)
        except:
            continue

    return {"slots": available, "closed": False}

@app.post("/api/book-appointment")
def book_appointment(req: BookingRequest, request: Request):
    client_ip = security_shield.get_client_ip(request)
    if not security_shield.check_endpoint_rate_limit(client_ip, "book_appointment", limit_per_minute=6):
        raise HTTPException(status_code=429, detail="Demasiados intentos de reserva. Espera un minuto.")

    if not req.rgpd_consent:
        return {
            "success": False,
            "message": "Debes aceptar la Política de Privacidad y el tratamiento de datos de salud (RGPD) para confirmar tu cita."
        }

    email_clean = (req.client_email or "").strip().lower()
    if not email_clean or "@" not in email_clean:
        return {"success": False, "message": "Introduce un correo electrónico válido."}

    # 1. Comprobar festivos cerrados
    is_h, h_info = holidays_manager.is_holiday(req.date)
    if is_h:
        return {
            "success": False,
            "message": f"No se pueden agendar consultas: La clínica ANyD permanece CERRADA por festividad ({h_info['scope']}: {h_info['name']})."
        }

    conn = get_db()
    cursor = conn.cursor()

    # 2. Resolver bono y cliente EXCLUSIVAMENTE en servidor por email (anti-IDOR)
    client_row, bono = _resolve_active_bono_by_email(cursor, email_clean)
    if not bono:
        conn.close()
        return {
            "success": False,
            "message": "No encontramos ningún bono activo con sesiones disponibles asociado a este correo."
        }

    resolved_bono_id = bono["id"]
    resolved_client_id = (client_row["id"] if client_row else bono["client_id"])
    resolved_name = ((client_row["fullname"] if client_row and client_row["fullname"] else bono["client_name"]) or "Deportista").strip()
    phone = (client_row["phone"] if client_row and client_row["phone"] else "") or ""
    dur = 30

    # Comprobar que no esté ocupada la hora
    cursor.execute("""
    SELECT id FROM appointments
    WHERE appointment_date = ? AND appointment_time = ? AND status != 'Cancelada'
    """, (req.date, req.time))
    if cursor.fetchone():
        conn.close()
        return {"success": False, "message": "Esa franja horaria ya ha sido reservada. Por favor selecciona otra."}

    bono_order_id = bono["order_id"] if bono["order_id"] else None
    booking_notes = f"Bono #{bono_order_id}" if bono_order_id else None

    cursor.execute("""
    INSERT INTO appointments (bono_id, client_id, client_name, client_email, client_phone, appointment_date, appointment_time, duration_minutes, modality, status, reminder_sent, notes)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Agendada', 0, ?)
    """, (resolved_bono_id, resolved_client_id, resolved_name, email_clean, phone, req.date, req.time, dur, req.modality, booking_notes))

    # Registrar trazabilidad inmutable de consentimiento RGPD (Art. 7 y 9.2 RGPD)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        cursor.execute("""
            INSERT INTO rgpd_consents (client_id, client_name, phone, channel, consent_type, status, patient_reply, timestamp)
            VALUES (?, ?, ?, 'Web /reservar', 'Política de Privacidad y Datos de Salud (Art. 9.2 RGPD)', 'Aceptado', 'Casilla explícita aceptada al reservar cita', ?)
        """, (resolved_client_id, resolved_name, phone, now_str))
        if resolved_client_id:
            cursor.execute("""
                UPDATE clients
                SET rgpd_accepted = 1,
                    rgpd_date = COALESCE(NULLIF(rgpd_date, ''), ?),
                    rgpd_channel = COALESCE(NULLIF(rgpd_channel, ''), 'Web /reservar'),
                    rgpd_evidence = COALESCE(NULLIF(rgpd_evidence, ''), 'Consentimiento explícito en portal /reservar')
                WHERE id = ?
            """, (now_str, resolved_client_id))
    except Exception as _rgpd_err:
        print(f"[RGPD LOG WARNING] {_rgpd_err}")

    # Regla ANyD: La reserva de consulta se contabiliza de inmediato en el saldo del bono
    remaining = None
    res_b = bono_sync_engine.consume_session_for_direct_booking(
        conn=conn,
        bono_id=resolved_bono_id,
        appointment_date=req.date,
        nutri="Román",
        sync_to_excel=False
    )
    if res_b:
        remaining = res_b["remaining_sessions"]
    if resolved_client_id:
        try:
            crm_manager.sync_client_active_bono(conn, resolved_client_id)
        except Exception:
            pass

    conn.commit()
    conn.close()

    # Enviar email de confirmación instantánea con duración de 30 min
    email_service.send_booking_confirmation(
        to_email=email_clean,
        client_name=resolved_name,
        appointment_date=req.date,
        appointment_time=req.time,
        modality=req.modality,
        remaining_sessions=remaining,
        duration_minutes=dur
    )

    return {
        "success": True,
        "name": resolved_name,
        "date": req.date,
        "time": req.time,
        "duration_minutes": dur,
        "modality": req.modality,
        "remaining_sessions": remaining
    }

# --- CONTROL CLÍNICO DE BONOS ACTIVOS, BONOS FICTICIOS Y PENDIENTES ---

@app.get("/api/appointments/{id}/bono-status")
def get_appointment_bono_status(id: int):
    """
    Comprueba si la cita tiene un bono activo con sesiones disponibles.
    Si no lo tiene directamente vinculado, busca si el paciente dispone de algún otro bono activo.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM appointments WHERE id = ?", (id,))
    appt = cursor.fetchone()
    if not appt:
        conn.close()
        return {"success": False, "message": "Cita no encontrada."}

    client_name = (appt["client_name"] or "").strip()
    client_email = (appt["client_email"] or "").strip().lower()
    bono_id = appt["bono_id"]

    active_bono = None

    # 1. Comprobar bono directamente vinculado
    if bono_id:
        cursor.execute("SELECT * FROM bonos WHERE id = ?", (bono_id,))
        b = cursor.fetchone()
        if b and b["status"] == "Activo" and (b["total_sessions"] - b["used_sessions"]) > 0:
            active_bono = b

    # 2. Si no hay bono vinculado o está agotado, buscar bonos activos del paciente (priorizando active_bono_id)
    if not active_bono:
        cursor.execute("""
            SELECT * FROM bonos
            WHERE (LOWER(client_name) = LOWER(?) OR (LOWER(client_email) = LOWER(?) AND client_email != ''))
              AND status = 'Activo'
              AND used_sessions < total_sessions
            ORDER BY
              CASE WHEN id = (SELECT active_bono_id FROM clients WHERE id = bonos.client_id) THEN 0 ELSE 1 END,
              COALESCE(NULLIF(purchase_date, ''), '1970-01-01') DESC,
              id DESC
        """, (client_name, client_email))
        active_bono = cursor.fetchone()

    # 3. Búsqueda por similitud segura de nombre y apellidos
    if not active_bono and client_name:
        cursor.execute("""
            SELECT * FROM bonos
            WHERE status = 'Activo'
              AND used_sessions < total_sessions
            ORDER BY COALESCE(NULLIF(purchase_date, ''), '1970-01-01') DESC, id DESC
        """)
        for cand in cursor.fetchall():
            if crm_manager.names_compatible(client_name, cand["client_name"] or ""):
                active_bono = cand
                break

    res_bono = None
    if active_bono:
        rem = active_bono["total_sessions"] - active_bono["used_sessions"]
        res_bono = {
            "id": active_bono["id"],
            "order_id": active_bono["order_id"],
            "tipo_bono": active_bono["tipo_bono"],
            "total_sessions": active_bono["total_sessions"],
            "used_sessions": active_bono["used_sessions"],
            "remaining": rem,
            "purchase_date": active_bono["purchase_date"]
        }

    conn.close()
    return {
        "success": True,
        "has_active_bono": bool(active_bono),
        "bono": res_bono,
        "appointment_id": id,
        "client_name": client_name,
        "client_email": client_email,
        "client_phone": appt["client_phone"] or "",
        "appointment_date": appt["appointment_date"] or "",
        "appointment_time": appt["appointment_time"] or "",
        "modality": appt["modality"] or "Presencial"
    }

@app.post("/api/appointments/{id}/create-ficticio-bono")
def create_ficticio_bono(
    id: int,
    tipo_bono: str = Form("Bono Trimestral (3 Sesiones)"),
    order_id: Optional[str] = Form(None),
    price: Optional[float] = Form(159.0)
):
    """
    Crea un bono ficticio / provisional e imputa la 1ª sesión completada.
    """
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM appointments WHERE id = ?", (id,))
    appt = cursor.fetchone()
    if not appt:
        conn.close()
        return {"success": False, "message": "Cita no encontrada."}

    client_name = appt["client_name"] or "Deportista"
    client_email = appt["client_email"] or ""
    client_phone = appt["client_phone"] or ""
    client_id = appt["client_id"]

    # Calcular sesiones según el tipo
    total_sessions = excel_manager.determine_num_sessions(tipo_bono)

    import time
    final_order_id = (order_id or "").strip()
    if not final_order_id:
        final_order_id = f"FIC-{int(time.time()) % 100000:05d}"

    today_str = datetime.now().strftime("%Y-%m-%d")
    status = "Activo" if total_sessions > 1 else "Completado"

    # 1. Insertar bono ficticio
    cursor.execute("""
    INSERT INTO bonos (order_id, client_id, client_name, client_email, tipo_bono, total_sessions, used_sessions, purchase_date, price, status, centro, forma_pago, nutri)
    VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, 'ANYD', 'Ficticio / Regularización', 'Román')
    """, (final_order_id, client_id, client_name, client_email, tipo_bono, total_sessions, today_str, float(price or 159.0), status))
    new_bono_id = cursor.lastrowid

    # 2. Actualizar cita
    cursor.execute("UPDATE appointments SET status = 'Completada', bono_id = ? WHERE id = ?", (new_bono_id, id))
    crm_manager.sync_client_active_bono(conn, client_id)

    conn.commit()
    conn.close()

    # 3. Intentar registrar en Excel si procede
    try:
        date_formatted = datetime.strptime(appt["appointment_date"], "%Y-%m-%d").strftime("%d/%m/%Y")
        excel_manager.add_purchase_to_excel(
            centro="ANYD",
            nombre=client_name,
            tipo_bono=tipo_bono,
            fecha_compra=today_str,
            n_pedido=final_order_id,
            importe=price or 159.0,
            forma_pago="Ficticio / Regularización",
            nutri="Román",
            num_sesiones=total_sessions
        )
        excel_manager.record_consultation_in_excel(
            n_pedido=final_order_id,
            nombre=client_name,
            date_str=date_formatted,
            nutri="Román"
        )
    except Exception as e:
        print(f"Excel record notice: {e}")

    return {
        "success": True,
        "message": f"Bono ficticio #{final_order_id} ({tipo_bono}) creado y 1ª sesión imputada (1/{total_sessions}).",
        "bono_id": new_bono_id,
        "order_id": final_order_id
    }

@app.post("/api/appointments/{id}/mark-pending-bono")
def mark_appointment_pending_bono(id: int):
    """
    Marca la cita como 'Pendiente de Bono' a la espera de que el cliente adquiera su bono.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM appointments WHERE id = ?", (id,))
    appt = cursor.fetchone()
    if not appt:
        conn.close()
        return {"success": False, "message": "Cita no encontrada."}

    cursor.execute("UPDATE appointments SET status = 'Pendiente de Bono' WHERE id = ?", (id,))
    conn.commit()
    conn.close()

    return {
        "success": True,
        "message": f"Consulta de {appt['client_name']} añadida a la lista de bonos pendientes de compra.",
        "appointment_id": id,
        "client_name": appt["client_name"]
    }

@app.get("/api/appointments/pending-bonos")
def get_pending_bono_appointments():
    """
    Retorna el listado de consultas que están pendientes de compra de bono.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT a.id, a.client_id, a.client_name, a.client_email, a.client_phone,
               a.appointment_date, a.appointment_time, a.modality, a.service, a.notes, a.status,
               c.phone as client_phone_alt
        FROM appointments a
        LEFT JOIN clients c ON a.client_id = c.id
        WHERE a.status = 'Pendiente de Bono'
        ORDER BY a.appointment_date DESC, a.appointment_time DESC
    """)
    rows = cursor.fetchall()
    conn.close()

    results = []
    for r in rows:
        phone = r["client_phone"] or r["client_phone_alt"] or ""
        results.append({
            "id": r["id"],
            "client_name": r["client_name"],
            "client_email": r["client_email"] or "",
            "client_phone": phone,
            "appointment_date": r["appointment_date"] or "",
            "appointment_time": r["appointment_time"] or "",
            "modality": r["modality"] or "Presencial",
            "service": r["service"] or "Anyd Nutrición Deportiva",
            "notes": r["notes"] or "",
            "status": r["status"]
        })
    return results

@app.post("/api/appointments/{id}/resolve-pending-bono")
def resolve_pending_bono(
    id: int,
    order_id: Optional[str] = Form(None)
):
    """
    Resuelve una consulta pendiente de bono: la asocia a un bono existente o la marca como completada.
    """
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM appointments WHERE id = ?", (id,))
    appt = cursor.fetchone()
    if not appt:
        conn.close()
        return {"success": False, "message": "Cita no encontrada."}

    matched_bono_id = None
    bono_order_for_excel = None
    if order_id:
        cursor.execute("SELECT * FROM bonos WHERE order_id = ?", (order_id.strip(),))
        b = cursor.fetchone()
        if b:
            matched_bono_id = b["id"]
            bono_order_for_excel = b["order_id"]
            new_used = min(b["total_sessions"], (b["used_sessions"] or 0) + 1)
            new_status = "Completado" if new_used >= b["total_sessions"] else "Activo"
            cursor.execute("UPDATE bonos SET used_sessions = ?, status = ? WHERE id = ?", (new_used, new_status, b["id"]))

    cursor.execute("UPDATE appointments SET status = 'Completada', bono_id = COALESCE(?, bono_id) WHERE id = ?", (matched_bono_id, id))
    conn.commit()
    conn.close()

    if bono_order_for_excel:
        try:
            dt_fmt = datetime.strptime(str(appt["appointment_date"])[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
        except Exception:
            dt_fmt = datetime.now().strftime("%d/%m/%Y")
        try:
            excel_manager.record_consultation_in_excel(
                n_pedido=bono_order_for_excel,
                nombre=appt["client_name"],
                date_str=dt_fmt,
                nutri="Román"
            )
        except Exception as e:
            print(f"[AVISO EXCEL] resolve_pending_bono: {e}")

    return {"success": True, "message": f"Consulta de {appt['client_name']} regularizada y completada con éxito."}


@app.delete("/api/admin/bonos/{bono_id}")
def api_delete_bono(bono_id: int, delete_excel: bool = False):
    """
    Borra un pedido/bono (p. ej. pedidos de prueba o duplicados).
    - Desvincula las citas asociadas (no se borran las consultas).
    - Elimina su aviso del banner de nuevos pedidos.
    - Elimina la fila en Excel (con copia de seguridad previa) si delete_excel=True.
    Requiere sesión iniciada (no está bajo prefijos públicos).
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM bonos WHERE id = ?", (bono_id,))
    bono = cursor.fetchone()
    if not bono:
        conn.close()
        return {"success": False, "message": "Bono no encontrado."}

    order_id = bono["order_id"]
    cursor.execute("UPDATE appointments SET bono_id = NULL WHERE bono_id = ?", (bono_id,))
    unlinked = cursor.rowcount
    cursor.execute("DELETE FROM order_notifications WHERE order_id = ?", (order_id,))
    cursor.execute("DELETE FROM bonos WHERE id = ?", (bono_id,))
    # Registrar en imap_processed_orders como 'deleted' para que el correo no vuelva a reimportarlo
    try:
        email_order_scanner.record_processed_order(
            conn,
            order_id=order_id,
            status="deleted",
            client_name=bono["client_name"] or "",
            notes="Eliminado manualmente desde Control de Bonos"
        )
    except Exception as e:
        print(f"[AVISO IMAP] No se pudo marcar #{order_id} como eliminado: {e}")
    try:
        crm_manager.sync_client_active_bono(conn, bono["client_id"])
    except Exception:
        pass
    conn.commit()
    conn.close()

    excel_msg = ""
    if delete_excel:
        try:
            if excel_manager.delete_purchase_from_excel(order_id):
                excel_msg = " Fila eliminada del Excel (copia de seguridad creada)."
            else:
                excel_msg = " No estaba en el Excel."
        except Exception as e:
            excel_msg = f" Aviso: no se pudo borrar del Excel ({e}). Bórralo a mano si estaba abierto."

    return {
        "success": True,
        "message": f"Pedido #{order_id} de {bono['client_name']} borrado. {unlinked} cita(s) desvinculada(s).{excel_msg}"
    }

@app.post("/api/complete-appointment")
def complete_appointment(id: int):
    """
    Marca la cita como asistida y sincroniza de inmediato con Excel ('Bonos activos_claude.xlsx').
    Blindado frente a PermissionError si Excel está abierto.
    """
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM appointments WHERE id = ?", (id,))
    appt = cursor.fetchone()
    if not appt:
        conn.close()
        return {"success": False, "message": "Cita no encontrada."}

    already_completed = (appt["status"] == "Completada")
    now_dt = datetime.now()
    bono_id = appt["bono_id"]
    cursor.execute("SELECT * FROM bonos WHERE id = ?", (bono_id,))
    bono = cursor.fetchone()

    already_counted = False
    if bono and not already_completed and bono_sync_engine.is_appointment_elapsed(
        appt["appointment_date"], appt["appointment_time"], appt["status"], now_dt=now_dt
    ):
        cursor.execute("""
            SELECT appointment_date, appointment_time, status FROM appointments
            WHERE bono_id = ? AND status != 'Cancelada'
        """, (bono_id,))
        consumed_appts = sum(
            1 for r in cursor.fetchall()
            if bono_sync_engine.is_appointment_elapsed(r["appointment_date"], r["appointment_time"], r["status"], now_dt=now_dt)
        )
        if (bono["used_sessions"] or 0) >= consumed_appts:
            already_counted = True

    cursor.execute("UPDATE appointments SET status = 'Completada' WHERE id = ?", (id,))

    msg = "Consulta marcada como completada."
    excel_ok = False
    if bono:
        tot = bono["total_sessions"] or 3
        curr_used = bono["used_sessions"] or 0
        new_used = curr_used if (already_completed or already_counted) else min(tot, curr_used + 1)
        new_status = "Completado" if new_used >= tot else "Activo"
        cursor.execute("UPDATE bonos SET used_sessions = ?, status = ? WHERE id = ?", (new_used, new_status, bono_id))

    conn.commit()
    conn.close()

    if bono:
        try:
            date_formatted = datetime.strptime(str(appt["appointment_date"])[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
        except Exception:
            date_formatted = datetime.now().strftime("%d/%m/%Y")
        try:
            excel_ok, _ = excel_manager.record_consultation_in_excel(
                n_pedido=bono["order_id"],
                nombre=appt["client_name"],
                date_str=date_formatted,
                nutri="Román"
            )
        except Exception as e:
            print(f"[AVISO EXCEL] complete_appointment: {e}")
        if excel_ok:
            msg = f"Excel actualizado. Sesiones consumidas: {new_used}/{bono['total_sessions']}."
        else:
            msg = f"Guardado en Base de Datos ({new_used}/{bono['total_sessions']}). Nota: Cierra Excel y pulsa Sincronizar si estaba abierto."

    return {"success": True, "excel_synced": excel_ok, "message": msg}
 
@app.post("/api/sync-excel")
def api_sync_excel():
    r"""
    Sincroniza en caliente la tabla de bonos desde G:\Mi unidad\1.- ANyD\Bonos activos_claude.xlsx.
    """
    try:
        count = sync_excel.sync_active_bonos()
        return {"success": True, "synced": count, "message": f"Sincronizados {count} bonos activos de 'Bonos activos_claude.xlsx'."}
    except FileNotFoundError as e:
        return {"success": False, "is_cloud": True, "message": str(e)}
    except Exception as e:
        return {"success": False, "is_cloud": False, "message": f"Error al sincronizar con Excel: {str(e)}"}

@app.post("/api/upload-excel")
async def api_upload_excel(file: UploadFile = File(...)):
    r"""
    Permite subir 'Bonos activos_claude.xlsx' directamente desde el navegador
    para sincronizar los bonos en Render sin necesidad de acceso físico a G:\.
    """
    try:
        import tempfile
        suffix = os.path.splitext(file.filename)[1] or ".xlsx"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            content = await file.read()
            tmp.write(content)
            tmp_path = tmp.name

        count = sync_excel.sync_active_bonos(file_path=tmp_path)
        try:
            os.remove(tmp_path)
        except:
            pass
        return {"success": True, "synced": count, "message": f"¡Excel subido y sincronizado con éxito! {count} bonos activos actualizados."}
    except Exception as e:
        return {"success": False, "message": f"Error al procesar el archivo Excel: {str(e)}"}

@app.post("/api/sync-reservio")
def api_sync_reservio():
    """
    Sincroniza en caliente todas las reservas desde el feed oficial de Reservio
    y descuenta automáticamente las consultas utilizadas en los bonos activos.
    """
    try:
        res = sync_reservio_feed.run_reservio_sync()
        bonos_consumed = res.get("bonos_consumed", 0)
        return {
            "success": True,
            "total": res.get("total", 0),
            "inserted": res.get("inserted", 0),
            "updated": res.get("updated", 0),
            "bonos_linked": res.get("bonos_linked", 0),
            "bonos_consumed": bonos_consumed,
            "bonos_details": res.get("bonos_details", []),
            "message": f"Reservio sincronizado ({res['inserted']} citas nuevas, {res['updated']} actualizadas · {bonos_consumed} consulta(s) descontadas en bonos)."
        }
    except Exception as e:
        return {"success": False, "message": f"Error al sincronizar con Reservio: {str(e)}"}

@app.post("/api/manual-booking")
def manual_booking(req: ManualBookingRequest):
    conn = get_db()
    cursor = conn.cursor()

    clean_name = crm_manager.format_spanish_name(req.client_name) or req.client_name.strip()
    clean_email = (req.client_email or "").strip().lower() or None
    clean_phone = (req.client_phone or "").strip() or None

    # Buscar si el cliente tiene bono activo o usar el seleccionado (FIFO: más antiguo primero)
    bono_id = req.bono_id
    if not bono_id:
        cursor.execute("""
        SELECT b.id, b.total_sessions, b.used_sessions FROM bonos b
        WHERE (
            LOWER(b.client_name) LIKE ?
            OR (b.client_email IS NOT NULL AND LOWER(b.client_email) = ?)
            OR EXISTS (
                SELECT 1 FROM bono_beneficiaries bb
                WHERE bb.bono_id = b.id
                  AND (LOWER(bb.client_name) LIKE ? OR (bb.client_email IS NOT NULL AND LOWER(bb.client_email) = ?))
            )
        )
          AND b.status = 'Activo' AND b.used_sessions < b.total_sessions
        ORDER BY COALESCE(NULLIF(b.purchase_date, ''), '2000-01-01') ASC, b.id ASC LIMIT 1
        """, (f"%{clean_name.lower()}%", clean_email or "", f"%{clean_name.lower()}%", clean_email or ""))
        bono = cursor.fetchone()
        bono_id = bono["id"] if bono else None

    # Buscar client_id o enriquecer ficha
    cursor.execute("SELECT id, email, phone FROM clients WHERE LOWER(fullname) LIKE ? OR (email IS NOT NULL AND email != '' AND LOWER(email) = ?) LIMIT 1",
                   (f"%{clean_name.lower()}%", clean_email or ""))
    client_row = cursor.fetchone()
    if client_row:
        client_id = client_row["id"]
        if clean_phone and not client_row["phone"]:
            cursor.execute("UPDATE clients SET phone = ? WHERE id = ?", (clean_phone, client_id))
        if clean_email and not client_row["email"]:
            cursor.execute("UPDATE clients SET email = ? WHERE id = ?", (clean_email, client_id))
    else:
        fname, lname = crm_manager.split_spanish_fullname(clean_name)
        cursor.execute("INSERT INTO clients (firstname, lastname, fullname, email, phone) VALUES (?, ?, ?, ?, ?)",
                       (fname, lname, clean_name, clean_email, clean_phone))
        client_id = cursor.lastrowid

    dur = req.duration_minutes or 30

    serv = req.service or "Anyd Nutrición Deportiva"

    bono_order_id = None
    if bono_id:
        cursor.execute("SELECT order_id FROM bonos WHERE id = ?", (bono_id,))
        b_ord_row = cursor.fetchone()
        if b_ord_row and b_ord_row["order_id"]:
            bono_order_id = b_ord_row["order_id"]

    final_notes = (req.notes or "").strip()
    if bono_order_id and f"#{bono_order_id}" not in final_notes:
        final_notes = f"{final_notes} · [Bono #{bono_order_id}]".strip(" ·")

    cursor.execute("""
    INSERT INTO appointments (bono_id, client_id, client_name, client_email, client_phone, appointment_date, appointment_time, duration_minutes, modality, status, reminder_sent, notes, service)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Agendada', 0, ?, ?)
    """, (bono_id, client_id, req.client_name, req.client_email, req.client_phone, req.date, req.time, dur, req.modality, final_notes or None, serv))
    new_appt_id = cursor.lastrowid

    # Descontar automáticamente la consulta utilizada en el bono (si no es sesión informativa)
    bono_msg = ""
    if bono_id and bono_sync_engine.is_billable_appointment(serv, "Agendada", req.notes):
        res_b = bono_sync_engine.consume_session_for_direct_booking(
            conn=conn,
            bono_id=bono_id,
            appointment_date=req.date,
            nutri="Román",
            sync_to_excel=False
        )
        if res_b:
            bono_msg = f" · Bono #{res_b['order_id']}: {res_b['used_sessions']}/{res_b['total_sessions']} usadas."

    resolved_email = req.client_email or (client_row["email"] if client_row and client_row["email"] else "")
    resolved_phone = req.client_phone or (client_row["phone"] if client_row and client_row["phone"] else "")
    conn.commit()
    conn.close()

    return {
        "success": True,
        "message": f"Cita para {req.client_name} agendada para el {req.date} a las {req.time} ({dur} min).{bono_msg}",
        "appointment": {
            "id": new_appt_id,
            "client_name": req.client_name,
            "client_email": resolved_email,
            "client_phone": resolved_phone,
            "date": req.date,
            "time": req.time,
            "duration_minutes": dur,
            "bono_id": bono_id,
            "bono_order_id": bono_order_id,
            "service": serv,
            "modality": req.modality,
        },
    }

@app.post("/api/calendar/reschedule")
def reschedule_appointment(req: RescheduleRequest):
    conn = get_db()
    cursor = conn.cursor()
    dur = req.duration_minutes or 30

    if req.service is not None or req.modality is not None:
        cursor.execute("""
        UPDATE appointments
        SET appointment_date = ?, appointment_time = ?, duration_minutes = ?,
            service = COALESCE(?, service),
            modality = COALESCE(?, modality),
            notes = COALESCE(?, notes)
        WHERE id = ?
        """, (req.date, req.time, dur, req.service, req.modality, req.notes, req.id))
    else:
        cursor.execute("""
        UPDATE appointments
        SET appointment_date = ?, appointment_time = ?, duration_minutes = ?
        WHERE id = ?
        """, (req.date, req.time, dur, req.id))

    conn.commit()
    row = cursor.execute("""
        SELECT a.id, a.client_name,
               COALESCE(NULLIF(TRIM(a.client_email), ''), c.email, '') as client_email,
               COALESCE(NULLIF(TRIM(a.client_phone), ''), c.phone, '') as client_phone,
               a.appointment_date, a.appointment_time, a.duration_minutes, a.service, a.modality
        FROM appointments a
        LEFT JOIN clients c ON a.client_id = c.id
        WHERE a.id = ?
    """, (req.id,)).fetchone()
    conn.close()
    appt_info = {
        "id": row["id"],
        "client_name": row["client_name"],
        "client_email": row["client_email"],
        "client_phone": row["client_phone"],
        "date": row["appointment_date"],
        "time": row["appointment_time"],
        "duration_minutes": row["duration_minutes"] or dur,
        "service": row["service"] or "Anyd Nutrición Deportiva",
        "modality": row["modality"] or "Presencial",
    } if row else None
    return {
        "success": True,
        "message": f"Cita actualizada con éxito al {req.date} a las {req.time} ({dur} min).",
        "appointment": appt_info,
    }


class NotifyAppointmentRequest(BaseModel):
    channel: str = "email"
    action: str = "confirm"
    email_override: Optional[str] = None
    phone_override: Optional[str] = None


@app.post("/api/appointments/{appt_id}/notify")
def notify_appointment_client(appt_id: int, req: NotifyAppointmentRequest):
    conn = get_db()
    row = conn.execute("""
        SELECT a.id, a.client_id, a.client_name,
               COALESCE(NULLIF(TRIM(a.client_email), ''), c.email, '') as client_email,
               COALESCE(NULLIF(TRIM(a.client_phone), ''), c.phone, '') as client_phone,
               a.appointment_date, a.appointment_time, a.duration_minutes, a.service, a.modality, a.created_at
        FROM appointments a
        LEFT JOIN clients c ON a.client_id = c.id
        WHERE a.id = ?
    """, (appt_id,)).fetchone()
    if not row:
        conn.close()
        return {"success": False, "message": "Cita no encontrada."}

    ch = (req.channel or "email").strip().lower()
    if ch == "whatsapp":
        to_phone = (req.phone_override or "").strip() or (row["client_phone"] or "").strip()
        if not to_phone:
            conn.close()
            return {"success": False, "message": "El paciente no tiene teléfono registrado."}
        if req.phone_override and req.phone_override.strip() != (row["client_phone"] or "").strip():
            conn.execute("UPDATE appointments SET client_phone = ? WHERE id = ?", (to_phone, appt_id))
            if row["client_id"]:
                conn.execute("UPDATE clients SET phone = ? WHERE id = ? AND (phone IS NULL OR phone = '')", (to_phone, row["client_id"]))
            conn.commit()
        conn.close()
        return whatsapp_service.send_appointment_notification(
            to_phone=to_phone,
            client_name=row["client_name"],
            appointment_date=row["appointment_date"],
            appointment_time=row["appointment_time"] or "10:00",
            duration_minutes=row["duration_minutes"] or 30,
            service=row["service"] or "Anyd Nutrición Deportiva",
            modality=row["modality"] or "Presencial",
            action=req.action or "confirm",
        )

    to_email = (req.email_override or "").strip() or (row["client_email"] if row else "").strip()
    if not to_email or "@" not in to_email:
        conn.close()
        return {"success": False, "message": "El paciente no tiene un correo válido registrado."}
    if req.email_override and req.email_override.strip() != (row["client_email"] or "").strip():
        conn.execute("UPDATE appointments SET client_email = ? WHERE id = ?", (to_email, appt_id))
        if row["client_id"]:
            conn.execute("UPDATE clients SET email = ? WHERE id = ? AND (email IS NULL OR email = '')", (to_email, row["client_id"]))
        conn.commit()
    conn.close()

    ok = email_service.send_appointment_reservio_style_email(
        to_email=to_email,
        client_name=row["client_name"],
        appointment_date=row["appointment_date"],
        appointment_time=row["appointment_time"] or "10:00",
        duration_minutes=row["duration_minutes"] or 30,
        service=row["service"] or "Anyd Nutrición Deportiva",
        modality=row["modality"] or "Presencial",
        action=req.action or "confirm",
        appt_id=appt_id,
        force_live=True,
        booked_at=row["created_at"] or "",
    )
    if ok:
        return {"success": True, "message": f"Correo enviado a {to_email} (con invite.ics adjunto)."}
    return {"success": False, "message": f"No se pudo enviar el correo a {to_email}. Revisa la configuración SMTP."}


class WhatsAppConfigRequest(BaseModel):
    whatsapp_enabled: bool = True
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: Optional[str] = None
    whatsapp_template_name: str = "confirmacion_cita_anyd"
    whatsapp_template_lang: str = "es"
    whatsapp_official_phone: str = "34625541513"
    whatsapp_test_phone: str = "34616976729"


class WhatsAppTestRequest(BaseModel):
    to_phone: Optional[str] = None
    use_hello_world: bool = True


@app.get("/api/config/whatsapp")
def get_whatsapp_config():
    cfg = whatsapp_service.load_whatsapp_config()
    tok = str(cfg.get("whatsapp_access_token") or "")
    return {
        "whatsapp_enabled": bool(cfg.get("whatsapp_enabled")),
        "whatsapp_configured": whatsapp_service.is_whatsapp_configured(cfg),
        "whatsapp_phone_number_id": cfg.get("whatsapp_phone_number_id") or "",
        "has_token": bool(tok),
        "token_preview": (tok[:6] + "..." + tok[-4:]) if len(tok) > 12 else ("***" if tok else ""),
        "whatsapp_template_name": cfg.get("whatsapp_template_name") or "confirmacion_cita_anyd",
        "whatsapp_template_lang": cfg.get("whatsapp_template_lang") or "es",
        "whatsapp_official_phone": cfg.get("whatsapp_official_phone") or "34625541513",
        "whatsapp_test_phone": cfg.get("whatsapp_test_phone") or "34616976729",
    }


@app.post("/api/config/whatsapp")
def update_whatsapp_config(req: WhatsAppConfigRequest):
    updates = {
        "whatsapp_enabled": req.whatsapp_enabled,
        "whatsapp_phone_number_id": req.whatsapp_phone_number_id.strip(),
        "whatsapp_template_name": req.whatsapp_template_name.strip() or "confirmacion_cita_anyd",
        "whatsapp_template_lang": req.whatsapp_template_lang.strip() or "es",
        "whatsapp_official_phone": req.whatsapp_official_phone.strip() or "34625541513",
        "whatsapp_test_phone": req.whatsapp_test_phone.strip() or "34616976729",
    }
    if req.whatsapp_access_token is not None and req.whatsapp_access_token.strip():
        updates["whatsapp_access_token"] = req.whatsapp_access_token.strip()
    saved = whatsapp_service.save_whatsapp_config(updates)
    return {
        "success": True,
        "whatsapp_configured": whatsapp_service.is_whatsapp_configured(saved),
        "whatsapp_official_phone": saved.get("whatsapp_official_phone") or "34625541513",
        "whatsapp_test_phone": saved.get("whatsapp_test_phone") or "34616976729",
        "message": "Configuración de WhatsApp Cloud API guardada.",
    }


@app.post("/api/config/whatsapp/verify")
def verify_whatsapp_api():
    return whatsapp_service.verify_whatsapp_connection()


@app.post("/api/config/whatsapp/test-send")
def test_send_whatsapp_api(req: WhatsAppTestRequest):
    return whatsapp_service.send_whatsapp_test_message(
        to_phone=req.to_phone,
        use_hello_world=req.use_hello_world,
    )

class BulkDurationRequest(BaseModel):
    duration_minutes: int = 30
    only_future: bool = False

@app.post("/api/calendar/bulk-set-duration")
def bulk_set_duration(req: BulkDurationRequest):
    conn = get_db()
    cursor = conn.cursor()
    if req.only_future:
        cursor.execute("UPDATE appointments SET duration_minutes = ? WHERE appointment_date >= date('now')", (req.duration_minutes,))
    else:
        cursor.execute("UPDATE appointments SET duration_minutes = ?", (req.duration_minutes,))
    affected = cursor.rowcount
    conn.commit()
    conn.close()
    return {"success": True, "affected": affected, "duration_minutes": req.duration_minutes}

@app.post("/api/cancel-appointment")
def cancel_appointment(req: ActionAppointmentRequest):
    """
    Cancela una cita. Si la cita tenía un bono asignado, libera y devuelve
    la sesión al saldo del bono del deportista según la regla clínica de ANyD.
    """
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT id, bono_id, status, appointment_date, appointment_time FROM appointments WHERE id = ?", (req.id,))
    appt = cursor.fetchone()
    if not appt:
        conn.close()
        return {"success": False, "message": "Cita no encontrada."}

    prev_status = appt["status"]
    bono_id = appt["bono_id"]
    was_consumed = (prev_status == "Completada") or bono_sync_engine.is_appointment_elapsed(
        appt["appointment_date"], appt["appointment_time"], prev_status
    )

    cursor.execute("UPDATE appointments SET status = 'Cancelada' WHERE id = ?", (req.id,))

    # Solo devolver sesión si la cita estaba realmente imputada al bono (completada o pasada)
    if bono_id and prev_status != "Cancelada" and was_consumed:
        cursor.execute("""
        UPDATE bonos
        SET used_sessions = MAX(0, used_sessions - 1),
            status = 'Activo'
        WHERE id = ?
        """, (bono_id,))

    conn.commit()
    conn.close()
    return {"success": True, "message": "Cita cancelada y sesión liberada/devuelta al bono del deportista."}

@app.post("/api/update-notes")
def update_notes(req: ActionAppointmentRequest):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE appointments SET notes = ? WHERE id = ?", (req.notes, req.id))
    conn.commit()
    conn.close()
    return {"success": True, "message": "Notas clínicas guardadas con éxito."}

@app.post("/api/run-reminders")
def run_reminders():
    sent = scheduler.run_reminder_check()
    return {"success": True, "sent": sent}

@app.post("/api/webhook/woocommerce")
async def woocommerce_webhook(request: Request):
    """
    Endpoint para recibir pedidos completados de WooCommerce desde anyd.es
    """
    import hmac as _hmac, hashlib as _hashlib, base64 as _b64
    wc_secret = os.environ.get("WC_WEBHOOK_SECRET", "").strip()
    if not wc_secret:
        raise HTTPException(status_code=503, detail="Webhook desactivado (falta WC_WEBHOOK_SECRET).")
    raw_body = await request.body()
    expected_sig = _b64.b64encode(_hmac.new(wc_secret.encode("utf-8"), raw_body, _hashlib.sha256).digest()).decode()
    provided_sig = (request.headers.get("x-wc-webhook-signature") or "").strip()
    if not provided_sig or not _hmac.compare_digest(expected_sig, provided_sig):
        security_shield.log_security_alert("WEBHOOK_BAD_SIGNATURE", security_shield.get_client_ip(request), "WooCommerce")
        raise HTTPException(status_code=401, detail="Firma no válida")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as e:
        raise HTTPException(status_code=400, detail="Payload inválido")

    order_id = str(payload.get("id"))
    billing = payload.get("billing", {})
    first_name = billing.get("first_name", "")
    last_name = billing.get("last_name", "")
    full_name = f"{first_name} {last_name}".strip()
    email = billing.get("email", "").strip()
    phone = billing.get("phone", "").strip()
    total = payload.get("total", "0")
    payment_method = payload.get("payment_method_title", "Online")
    date_created = payload.get("date_created", datetime.now().strftime("%Y-%m-%d"))

    # Extraer tipo de bono del primer artículo
    line_items = payload.get("line_items", [])
    product_name = line_items[0].get("name", "Bono Consulta") if line_items else "Bono Consulta"

    # Determinar sesiones (regla única: Nutrición y Competición = 4 sesiones)
    total_sessions = excel_manager.determine_num_sessions(product_name)

    # 1. Registrar en Excel (no bloqueante si el archivo está abierto)
    try:
        excel_manager.add_purchase_to_excel(
            centro="ANYD",
            nombre=full_name,
            tipo_bono=product_name,
            fecha_compra=date_created,
            n_pedido=order_id,
            importe=total,
            forma_pago=payment_method,
            nutri="Román",
            num_sesiones=total_sessions
        )
    except Exception as e:
        print(f"[AVISO EXCEL] Webhook: no se pudo escribir el pedido #{order_id} en Excel: {e}")

    # 2. Registrar en Base de Datos Local: Comprobar alta de cliente o registrar automáticamente
    conn = get_db()
    cursor = conn.cursor()

    client_id, was_created, crm_msg = crm_manager.find_or_create_client_for_bono(
        conn=conn,
        client_name=full_name,
        email=email,
        phone=phone,
        order_id=order_id,
        tipo_bono=product_name
    )
    print(f"[CRM Webhook] {crm_msg} para el bono #{order_id}")

    cursor.execute("""
    INSERT INTO bonos (order_id, client_id, client_name, client_email, tipo_bono, total_sessions, used_sessions, purchase_date, price, status, centro, forma_pago, nutri)
    VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, 'Activo', 'ANYD', ?, 'Román')
    ON CONFLICT(order_id) DO NOTHING
    """, (order_id, client_id, full_name, email, product_name, total_sessions, str(date_created)[:10], float(total), payment_method))

    # Registrar notificación para el banner del UI
    try:
        cursor.execute("""
        INSERT INTO order_notifications (order_id, client_name, client_email, client_phone, tipo_bono, price, source, is_read)
        VALUES (?, ?, ?, ?, ?, ?, 'webhook', 0)
        ON CONFLICT(order_id) DO NOTHING
        """, (order_id, full_name, email, phone, product_name, float(total or 0)))
    except Exception as e:
        print(f"Error registrando notificación webhook: {e}")

    # Auto-vincular a cita pendiente si el cliente tenía una consulta en espera
    try:
        cursor.execute("SELECT id FROM bonos WHERE order_id = ?", (order_id,))
        b_row = cursor.fetchone()
        if b_row:
            crm_manager.auto_link_bono_to_pending_appointment(
                conn=conn,
                client_id=client_id,
                bono_id=b_row["id"],
                order_id=order_id,
                client_name=full_name
            )
    except Exception as e:
        print(f"Error auto-vinculando en webhook: {e}")

    try:
        crm_manager.sync_client_active_bono(conn, client_id)
    except Exception:
        pass

    conn.commit()
    conn.close()

    # 3. Enviar email de bienvenida con enlace para reservar
    email_service.send_purchase_confirmation(
        to_email=email,
        client_name=full_name,
        order_id=order_id,
        tipo_bono=product_name,
        sessions_count=total_sessions
    )

    return {"status": "ok", "order_id": order_id, "client": full_name}


# --- ENDPOINTS GESTIÓN DE BONOS Y COMPRAS (FASE 1 AGENTE ANYD) ---

class CreateBonoRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: str
    buyer_name: Optional[str] = ""
    email: Optional[str] = ""
    phone: Optional[str] = ""
    tipo_bono: str = "Deportiva 3"
    total_sessions: Optional[int] = None
    price: Optional[float] = 159.0
    forma_pago: Optional[str] = "Transferencia"
    order_id: Optional[str] = None
    fecha_compra: Optional[str] = None
    centro: Optional[str] = "ANYD"
    nutri: Optional[str] = "Román"
    order_note: Optional[str] = ""
    consume_first_session: Optional[bool] = False
    photo_url: Optional[str] = None
    beneficiaries: Optional[List[str]] = None

class ConsumeBonoSessionRequest(BaseModel):
    date: Optional[str] = None
    time: Optional[str] = None
    modality: Optional[str] = "Presencial"
    nutri: Optional[str] = "Román"
    notes: Optional[str] = ""

class UpdateBonoRequest(BaseModel):
    order_id: Optional[str] = None
    client_name: Optional[str] = None
    buyer_name: Optional[str] = None
    order_note: Optional[str] = None
    tipo_bono: Optional[str] = None
    total_sessions: Optional[int] = None
    used_sessions: Optional[int] = None
    price: Optional[float] = None
    forma_pago: Optional[str] = None
    centro: Optional[str] = None
    purchase_date: Optional[str] = None
    status: Optional[str] = None
    photo_url: Optional[str] = None
    beneficiaries: Optional[List[str]] = None


def _save_bono_beneficiaries(cursor, bono_id: int, beneficiaries: Optional[List[str]], owner_name: str = "", owner_client_id: Optional[int] = None) -> List[str]:
    """Guarda los pacientes adicionales que comparten un bono sin duplicar al titular."""
    if beneficiaries is None or not bono_id:
        return []
    cursor.execute("DELETE FROM bono_beneficiaries WHERE bono_id = ?", (bono_id,))
    owner_norm = (owner_name or "").strip().lower()
    saved = []
    seen = set()
    for raw in beneficiaries:
        b_name = crm_manager.format_spanish_name(str(raw or "").strip())
        if not b_name:
            continue
        b_norm = b_name.lower()
        if b_norm == owner_norm or b_norm in seen:
            continue
        seen.add(b_norm)
        cursor.execute(
            "SELECT id, fullname, email FROM clients WHERE LOWER(fullname) = ? OR LOWER(fullname) LIKE ? ORDER BY id ASC LIMIT 1",
            (b_norm, f"%{b_norm}%")
        )
        c_row = cursor.fetchone()
        c_id = c_row["id"] if c_row else None
        if c_id and owner_client_id and c_id == owner_client_id:
            continue
        c_email = (c_row["email"] if c_row and c_row["email"] else None)
        final_name = crm_manager.format_spanish_name(c_row["fullname"]) if (c_row and c_row["fullname"]) else b_name
        cursor.execute(
            "INSERT OR IGNORE INTO bono_beneficiaries (bono_id, client_id, client_name, client_email) VALUES (?, ?, ?, ?)",
            (bono_id, c_id, final_name, c_email)
        )
        saved.append(final_name)
    return saved

@app.post("/api/bonos/crear")
def api_crear_bono(req: CreateBonoRequest):
    """
    Fase 1 del Agente ANyD: Registra una nueva compra de bono.
    Crea la fila y las celdas de consultas en el archivo Excel 'Bonos activos_claude.xlsx'
    en función del tipo de bono, y lo archiva en la base de datos de pacientes.
    """
    client_name = crm_manager.format_spanish_name(req.client_name)
    if not client_name:
        raise HTTPException(status_code=400, detail="El nombre del deportista es obligatorio.")

    conn = get_db()
    cursor = conn.cursor()

    num_sessions = req.total_sessions or excel_manager.determine_num_sessions(req.tipo_bono)

    order_id = (req.order_id or "").strip()
    if not order_id:
        order_id = crm_manager.next_bono_order_code(cursor)

    cursor.execute("SELECT id, client_name FROM bonos WHERE order_id = ?", (order_id,))
    dup_row = cursor.fetchone()
    if dup_row:
        conn.close()
        raise HTTPException(
            status_code=400,
            detail=f"El código de bono #{order_id} ya existe ({dup_row['client_name']}). Indica un código único."
        )

    fecha = req.fecha_compra or datetime.now().strftime("%Y-%m-%d")

    excel_created = False
    try:
        excel_created = excel_manager.add_purchase_to_excel(
            centro=req.centro or "ANYD",
            nombre=client_name,
            tipo_bono=req.tipo_bono,
            fecha_compra=fecha,
            n_pedido=order_id,
            importe=req.price or 0.0,
            forma_pago=req.forma_pago or "Transferencia",
            nutri=req.nutri or "Román",
            num_sesiones=num_sessions
        )
    except Exception as e:
        print(f"[AVISO EXCEL] Error añadiendo bono manual a Excel: {e}")

    email = (req.email or "").strip().lower()
    phone = (req.phone or "").strip()

    if req.client_id:
        cursor.execute("SELECT id, fullname, email, phone FROM clients WHERE id = ?", (req.client_id,))
        c_row = cursor.fetchone()
        if c_row:
            client_id = c_row["id"]
            if c_row["fullname"]:
                client_name = crm_manager.format_spanish_name(c_row["fullname"])
            if not email and c_row["email"]:
                email = c_row["email"]
            if not phone and c_row["phone"]:
                phone = c_row["phone"]
        else:
            client_id, was_created, crm_msg = crm_manager.find_or_create_client_for_bono(
                conn=conn, client_name=client_name, email=email, phone=phone, order_id=order_id, tipo_bono=req.tipo_bono
            )
    else:
        client_id, was_created, crm_msg = crm_manager.find_or_create_client_for_bono(
            conn=conn,
            client_name=client_name,
            email=email,
            phone=phone,
            order_id=order_id,
            tipo_bono=req.tipo_bono
        )
        print(f"[CRM Manual] {crm_msg} para el bono #{order_id}")

    init_used = 1 if req.consume_first_session else 0
    init_status = "Completado" if init_used >= num_sessions else "Activo"

    buyer_name = crm_manager.format_spanish_name(req.buyer_name) or client_name
    order_note = (req.order_note or "").strip()

    photo_url = (req.photo_url or "").strip() or None
    if photo_url and client_id:
        cursor.execute("UPDATE clients SET photo_url = ? WHERE id = ? AND (photo_url IS NULL OR photo_url = '')", (photo_url, client_id))

    cursor.execute("""
    INSERT INTO bonos (order_id, client_id, client_name, client_email, client_phone, buyer_name, order_note, source, tipo_bono, total_sessions, used_sessions, purchase_date, price, status, centro, forma_pago, nutri, photo_url)
    VALUES (?, ?, ?, ?, ?, ?, ?, 'manual', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(order_id) DO UPDATE SET
        client_name = excluded.client_name,
        buyer_name = CASE WHEN excluded.buyer_name != '' THEN excluded.buyer_name ELSE bonos.buyer_name END,
        order_note = CASE WHEN excluded.order_note != '' THEN excluded.order_note ELSE bonos.order_note END,
        tipo_bono = excluded.tipo_bono,
        total_sessions = excluded.total_sessions,
        used_sessions = excluded.used_sessions,
        status = excluded.status,
        price = excluded.price,
        forma_pago = excluded.forma_pago,
        centro = excluded.centro,
        photo_url = COALESCE(excluded.photo_url, bonos.photo_url)
    """, (order_id, client_id, client_name, email, phone, buyer_name, order_note, req.tipo_bono, num_sessions, init_used, str(fecha)[:10], float(req.price or 0.0), init_status, req.centro or "ANYD", req.forma_pago or "Transferencia", req.nutri or "Román", photo_url))

    cursor.execute("SELECT id FROM bonos WHERE order_id = ?", (order_id,))
    bono_row = cursor.fetchone()
    bono_id = bono_row["id"] if bono_row else None
    if bono_id and req.beneficiaries is not None:
        _save_bono_beneficiaries(cursor, bono_id, req.beneficiaries, owner_name=client_name, owner_client_id=client_id)

    if req.consume_first_session and bono_id:
        today_iso = datetime.now().strftime("%Y-%m-%d")
        date_fmt = datetime.now().strftime("%d/%m/%Y")
        cursor.execute("""
            INSERT INTO appointments (bono_id, client_id, client_name, client_email, client_phone, appointment_date, appointment_time, duration_minutes, modality, status, notes, service)
            VALUES (?, ?, ?, ?, ?, ?, ?, 30, 'Presencial', 'Completada', '1ª sesión imputada al crear el bono', 'Anyd Nutrición Deportiva')
        """, (bono_id, client_id, client_name, email, phone, today_iso, datetime.now().strftime("%H:%M")))
        try:
            excel_manager.record_consultation_in_excel(n_pedido=order_id, nombre=client_name, date_str=date_fmt, nutri=req.nutri or "Román")
        except Exception as e:
            print(f"[AVISO EXCEL] Error firmando 1ª sesión al crear bono: {e}")
    elif bono_id:
        try:
            crm_manager.auto_link_bono_to_pending_appointment(
                conn=conn,
                client_id=client_id,
                bono_id=bono_id,
                order_id=order_id,
                client_name=client_name
            )
        except Exception as e:
            print(f"[CRM AutoLink] {e}")

    try:
        crm_manager.sync_client_active_bono(conn, client_id)
        if bono_id:
            for r_ben in cursor.execute("SELECT client_id FROM bono_beneficiaries WHERE bono_id = ? AND client_id IS NOT NULL", (bono_id,)).fetchall():
                crm_manager.sync_client_active_bono(conn, r_ben["client_id"])
    except Exception:
        pass

    conn.commit()
    conn.close()

    return {
        "success": True,
        "bono_id": bono_id,
        "order_id": order_id,
        "client_id": client_id,
        "client_name": client_name,
        "tipo_bono": req.tipo_bono,
        "total_sessions": num_sessions,
        "used_sessions": init_used,
        "cells_created": num_sessions,
        "excel_created": excel_created,
        "message": f"Bono #{order_id} ({req.tipo_bono}) creado con éxito para {client_name}."
    }


@app.get("/api/bonos/next-code")
def api_next_bono_code():
    """Devuelve el siguiente código numérico libre para un nuevo bono."""
    conn = get_db()
    cursor = conn.cursor()
    next_code = crm_manager.next_bono_order_code(cursor)
    conn.close()
    return {"next_code": next_code}


@app.get("/api/clients/{client_id}/bonos")
def api_get_client_bonos_history(client_id: int):
    """Devuelve el bono vigente y el histórico completo de bonos asociados al deportista."""
    conn = get_db()
    data = crm_manager.get_client_bonos_history(conn, client_id)
    conn.close()
    return data

class UpdateBonoSlotRequest(BaseModel):
    appointment_id: Optional[int] = None
    date: Optional[str] = None
    time: Optional[str] = "10:00"
    modality: Optional[str] = "Presencial"
    service: Optional[str] = "Anyd Nutrición Deportiva"
    notes: Optional[str] = None
    unlink: bool = False


@app.post("/api/bonos/{bono_id}/update-slot")
def api_update_bono_slot(bono_id: int, req: UpdateBonoSlotRequest):
    """Permite modificar o desvincular/anular una consulta ya realizada dentro de un bono."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM bonos WHERE id = ?", (bono_id,))
    bono = cursor.fetchone()
    if not bono:
        conn.close()
        return {"success": False, "message": "Bono no encontrado."}

    if req.unlink:
        if req.appointment_id:
            cursor.execute("SELECT id, notes FROM appointments WHERE id = ? AND bono_id = ?", (req.appointment_id, bono_id))
            appt = cursor.fetchone()
            if appt:
                nts = (appt["notes"] or "").lower()
                if "firmada desde control de bonos" in nts or "importada de excel" in nts or "1ª sesión imputada" in nts:
                    cursor.execute("DELETE FROM appointments WHERE id = ?", (req.appointment_id,))
                else:
                    cursor.execute("UPDATE appointments SET bono_id = NULL WHERE id = ?", (req.appointment_id,))
        new_used = max(0, int(bono["used_sessions"] or 0) - 1)
        new_status = "Completado" if new_used >= int(bono["total_sessions"] or 3) else "Activo"
        cursor.execute("UPDATE bonos SET used_sessions = ?, status = ? WHERE id = ?", (new_used, new_status, bono_id))
        crm_manager.sync_client_active_bono(conn, bono["client_id"])
        conn.commit()
        conn.close()
        return {"success": True, "used_sessions": new_used, "status": new_status, "message": f"Sesión devuelta al bono #{bono['order_id']} ({new_used}/{bono['total_sessions']})."}

    new_date = (req.date or "").strip()[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", new_date):
        conn.close()
        return {"success": False, "message": "Fecha inválida (usa YYYY-MM-DD)."}
    new_time = (req.time or "10:00").strip()[:5] or "10:00"
    new_mod = (req.modality or "Presencial").strip()
    new_srv = (req.service or "Anyd Nutrición Deportiva").strip()
    if "patrón" in new_srv.lower() or "patron" in new_srv.lower() or "patrón" in new_mod.lower() or "patron" in new_mod.lower():
        new_mod = "Entrega de patrón"
        new_srv = "Entrega de patrón"
    elif "online" in new_srv.lower() and new_mod.lower() == "presencial":
        new_mod = "Online"

    if req.appointment_id:
        cursor.execute(
            """UPDATE appointments
               SET appointment_date = ?, appointment_time = ?, modality = ?, service = ?,
                   notes = COALESCE(NULLIF(?, ''), notes)
               WHERE id = ? AND bono_id = ?""",
            (new_date, new_time, new_mod, new_srv, (req.notes or "").strip(), req.appointment_id, bono_id)
        )
    else:
        cursor.execute(
            """INSERT INTO appointments (bono_id, client_id, client_name, client_email, client_phone, appointment_date, appointment_time, duration_minutes, modality, status, notes, service)
               VALUES (?, ?, ?, ?, ?, ?, ?, 30, ?, 'Completada', ?, ?)""",
            (bono_id, bono["client_id"], bono["client_name"], bono["client_email"], bono["client_phone"], new_date, new_time, new_mod, (req.notes or "Modificada desde Control de Bonos").strip(), new_srv)
        )

    conn.commit()
    conn.close()
    return {"success": True, "message": f"Consulta del bono #{bono['order_id']} actualizada ({new_date} {new_time} · {new_srv})."}


@app.post("/api/bonos/{bono_id}/consume-session")
def api_consume_bono_session(bono_id: int, req: ConsumeBonoSessionRequest):
    """
    Firma e imputa 1 sesión en el bono directamente con 1 clic desde el Centro de Control de Bonos.
    Sincroniza tanto en SQLite (bonos y appointments) como en el Excel 'Bonos activos_claude.xlsx'.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM bonos WHERE id = ?", (bono_id,))
    bono = cursor.fetchone()
    if not bono:
        conn.close()
        return {"success": False, "message": "Bono no encontrado."}

    tot = bono["total_sessions"] or 3
    used = bono["used_sessions"] or 0
    if used >= tot:
        conn.close()
        return {"success": False, "message": f"Este bono (#{bono['order_id']}) ya tiene todas sus sesiones consumidas ({used}/{tot})."}

    raw_date = (req.date or datetime.now().strftime("%Y-%m-%d")).strip()
    try:
        dt_obj = datetime.strptime(raw_date[:10], "%Y-%m-%d")
        iso_date = dt_obj.strftime("%Y-%m-%d")
        excel_date_str = dt_obj.strftime("%d/%m/%Y")
    except Exception:
        iso_date = datetime.now().strftime("%Y-%m-%d")
        excel_date_str = datetime.now().strftime("%d/%m/%Y")

    nutri = (req.nutri or bono["nutri"] or "Román").strip()
    modality = (req.modality or "Presencial").strip()
    raw_time = (req.time or "").strip()
    if re.match(r"^\d{2}:\d{2}$", raw_time):
        session_time = raw_time
    else:
        session_time = datetime.now().strftime("%H:%M")
    if "patr" in modality.lower():
        session_service = "Entrega de patrón"
    elif modality.lower() == "online":
        session_service = "Anyd Consulta OnLine"
    else:
        session_service = "Anyd Nutrición Deportiva"
    notes = (req.notes or f"Sesión {used + 1}/{tot} firmada desde Control de Bonos").strip()

    new_used = used + 1
    new_status = "Completado" if new_used >= tot else "Activo"

    cursor.execute("UPDATE bonos SET used_sessions = ?, status = ? WHERE id = ?", (new_used, new_status, bono_id))

    # Crear registro de consulta completada vinculada al bono para trazabilidad clínica
    cursor.execute("""
        INSERT INTO appointments (bono_id, client_id, client_name, client_email, appointment_date, appointment_time, duration_minutes, modality, status, notes, service)
        VALUES (?, ?, ?, ?, ?, ?, 30, ?, 'Completada', ?, ?)
    """, (bono_id, bono["client_id"], bono["client_name"], bono["client_email"] or "", iso_date, session_time, modality, notes, session_service))

    crm_manager.sync_client_active_bono(conn, bono["client_id"])
    conn.commit()
    conn.close()

    excel_ok = False
    try:
        excel_ok, _ = excel_manager.record_consultation_in_excel(
            n_pedido=bono["order_id"],
            nombre=bono["client_name"],
            date_str=excel_date_str,
            nutri=nutri
        )
    except Exception as e:
        print(f"[AVISO EXCEL] No se pudo anotar sesión en Excel: {e}")

    return {
        "success": True,
        "bono_id": bono_id,
        "used_sessions": new_used,
        "total_sessions": tot,
        "remaining": max(0, tot - new_used),
        "status": new_status,
        "excel_synced": excel_ok,
        "message": f"Sesión {new_used}/{tot} firmada para {bono['client_name']} ({excel_date_str})."
    }

@app.post("/api/bonos/{bono_id}/update")
def api_update_bono(bono_id: int, req: UpdateBonoRequest):
    """
    Permite editar o ajustar cualquier parámetro de un bono (sesiones consumidas,
    sesiones totales, tipo de bono, nº pedido, precio, forma de pago, estado o centro)
    sincronizando también el archivo Excel y las citas autogeneradas.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM bonos WHERE id = ?", (bono_id,))
    bono = cursor.fetchone()
    if not bono:
        conn.close()
        return {"success": False, "message": "Bono no encontrado."}

    old_order_id = bono["order_id"]
    old_client_id = bono["client_id"]
    order_id = (req.order_id if req.order_id is not None else bono["order_id"]).strip()
    if not order_id:
        conn.close()
        return {"success": False, "message": "El código de bono es obligatorio."}

    if order_id != old_order_id:
        cursor.execute("SELECT id, client_name FROM bonos WHERE order_id = ? AND id != ?", (order_id, bono_id))
        dup_row = cursor.fetchone()
        if dup_row:
            conn.close()
            return {"success": False, "message": f"El código de bono #{order_id} ya pertenece a {dup_row['client_name']}."}

    client_name = (req.client_name if req.client_name is not None else bono["client_name"]).strip()
    new_client_id = old_client_id
    if client_name and client_name.lower() != str(bono["client_name"] or "").strip().lower():
        try:
            new_client_id, _, _ = crm_manager.find_or_create_client_for_bono(
                conn=conn,
                client_name=client_name,
                email=bono["client_email"] or "",
                phone=bono["client_phone"] or "",
                order_id=order_id,
                tipo_bono=(req.tipo_bono if req.tipo_bono is not None else bono["tipo_bono"]).strip(),
            )
        except Exception as _relink_err:
            print(f"[AVISO RELINK BONO] {_relink_err}")
    existing_buyer = bono["buyer_name"] if "buyer_name" in bono.keys() and bono["buyer_name"] else ""
    existing_note = bono["order_note"] if "order_note" in bono.keys() and bono["order_note"] else ""
    buyer_name = (req.buyer_name if req.buyer_name is not None else existing_buyer).strip()
    order_note = (req.order_note if req.order_note is not None else existing_note).strip()
    tipo_bono = (req.tipo_bono if req.tipo_bono is not None else bono["tipo_bono"]).strip()
    tot = int(req.total_sessions if req.total_sessions is not None else (bono["total_sessions"] or 3))
    used = int(req.used_sessions if req.used_sessions is not None else (bono["used_sessions"] or 0))
    used = max(0, min(tot, used))
    price = float(req.price if req.price is not None else (bono["price"] or 0.0))
    forma_pago = (req.forma_pago if req.forma_pago is not None else (bono["forma_pago"] or "Online")).strip()
    centro = (req.centro if req.centro is not None else (bono["centro"] or "ANYD")).strip()
    p_date = (req.purchase_date if req.purchase_date is not None else (bono["purchase_date"] or "")).strip()

    if req.status is not None and used < tot:
        status = req.status
    else:
        status = "Completado" if used >= tot else "Activo"

    photo_url = req.photo_url.strip() if req.photo_url is not None else (bono["photo_url"] if "photo_url" in bono.keys() else None)
    if photo_url == "":
        photo_url = None
    if photo_url and new_client_id:
        cursor.execute("UPDATE clients SET photo_url = ? WHERE id = ?", (photo_url, new_client_id))

    cursor.execute("""
        UPDATE bonos
        SET order_id = ?, client_id = ?, client_name = ?, buyer_name = ?, order_note = ?, tipo_bono = ?, total_sessions = ?,
            used_sessions = ?, price = ?, forma_pago = ?, centro = ?,
            purchase_date = ?, status = ?, photo_url = ?
        WHERE id = ?
    """, (order_id, new_client_id, client_name, buyer_name, order_note, tipo_bono, tot, used, price, forma_pago, centro, p_date, status, photo_url, bono_id))

    # Si se redujo used_sessions manualmente, desvincular citas sobrantes vinculadas a este bono
    cursor.execute("SELECT id FROM appointments WHERE bono_id = ? ORDER BY appointment_date ASC, id ASC", (bono_id,))
    linked_appts = cursor.fetchall()
    if len(linked_appts) > used:
        excess_ids = [r["id"] for r in linked_appts[used:]]
        for ex_id in excess_ids:
            cursor.execute("DELETE FROM appointments WHERE id = ? AND notes LIKE '%firmada desde Control de Bonos%'", (ex_id,))
            cursor.execute("UPDATE appointments SET bono_id = NULL WHERE id = ?", (ex_id,))

    saved_beneficiaries = None
    if req.beneficiaries is not None:
        saved_beneficiaries = _save_bono_beneficiaries(cursor, bono_id, req.beneficiaries, owner_name=client_name, owner_client_id=new_client_id)

    try:
        if old_client_id and old_client_id != new_client_id:
            crm_manager.sync_client_active_bono(conn, old_client_id)
        if new_client_id:
            crm_manager.sync_client_active_bono(conn, new_client_id)
        for r_ben in cursor.execute("SELECT client_id FROM bono_beneficiaries WHERE bono_id = ? AND client_id IS NOT NULL", (bono_id,)).fetchall():
            crm_manager.sync_client_active_bono(conn, r_ben["client_id"])
    except Exception:
        pass

    conn.commit()
    conn.close()

    if saved_beneficiaries:
        try:
            bono_sync_engine.reconcile_appointments_to_bonos(db_path=DB_PATH, sync_to_excel=False)
        except Exception as e:
            print(f"[AVISO RECONCILE BENEFICIARIES] {e}")

    excel_synced = False
    try:
        excel_synced = excel_manager.update_bono_in_excel(
            old_order_id=old_order_id,
            new_order_id=order_id,
            client_name=client_name,
            tipo_bono=tipo_bono,
            price=price,
            forma_pago=forma_pago,
            centro=centro,
            used_sessions=used,
            total_sessions=tot,
            nutri=bono["nutri"] or "Román"
        )
    except Exception as e:
        print(f"[AVISO EXCEL] api_update_bono: {e}")

    return {
        "success": True,
        "bono_id": bono_id,
        "order_id": order_id,
        "client_name": client_name,
        "buyer_name": buyer_name,
        "order_note": order_note,
        "tipo_bono": tipo_bono,
        "used_sessions": used,
        "total_sessions": tot,
        "remaining": max(0, tot - used),
        "price": price,
        "forma_pago": forma_pago,
        "centro": centro,
        "purchase_date": p_date,
        "status": status,
        "excel_synced": excel_synced,
        "message": f"Bono #{order_id} de {client_name} actualizado ({used}/{tot} sesiones · {status})."
    }


class ValidateBonoExpiryRequest(BaseModel):
    action: str = "caducar"  # "caducar" o "mantener"
    grace_days: int = 30


@app.post("/api/bonos/{bono_id}/validate-expiry")
def api_validate_bono_expiry(bono_id: int, req: ValidateBonoExpiryRequest = Body(default=ValidateBonoExpiryRequest())):
    """Valida manualmente el paso de un bono (>6 meses sin consulta) a Caducado o lo mantiene Activo."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, order_id, client_id, client_name, status FROM bonos WHERE id = ?", (bono_id,))
    bono = cursor.fetchone()
    if not bono:
        conn.close()
        raise HTTPException(status_code=404, detail="Bono no encontrado")

    action = (req.action or "caducar").strip().lower()
    if action == "mantener":
        grace_until = (datetime.now().date() + timedelta(days=max(1, int(req.grace_days or 30)))).isoformat()
        cursor.execute("UPDATE bonos SET status = 'Activo', expiry_grace_until = ? WHERE id = ?", (grace_until, bono_id))
        msg = f"Bono #{bono['order_id']} de {bono['client_name']} mantenido Activo hasta {grace_until}."
        new_status = "Activo"
    else:
        cursor.execute("UPDATE bonos SET status = 'Caducado' WHERE id = ?", (bono_id,))
        msg = f"Bono #{bono['order_id']} de {bono['client_name']} validado como Caducado."
        new_status = "Caducado"

    crm_manager.sync_client_active_bono(conn, bono["client_id"])
    conn.commit()
    conn.close()
    return {"success": True, "bono_id": bono_id, "status": new_status, "message": msg}

def _bono_photos_dir() -> str:
    """Directorio persistente de fotos junto a la BD SQLite."""
    db_parent = os.path.dirname(os.path.abspath(DB_PATH))
    photos_dir = os.path.join(db_parent, "uploads", "photos")
    os.makedirs(photos_dir, exist_ok=True)
    return photos_dir


@app.post("/api/bonos/upload-photo")
async def api_upload_bono_photo(file: UploadFile = File(...), bono_id: Optional[int] = Form(None)):
    """Sube una foto de deportista/bono al almacenamiento persistente y, si hay bono_id, la guarda al instante."""
    import uuid
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        raise HTTPException(status_code=400, detail="Formato de imagen no válido (usa JPG, PNG o WEBP).")
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="La foto supera el límite de 5 MB.")
    fname = f"bono_{uuid.uuid4().hex[:12]}{ext}"
    dest_path = os.path.join(_bono_photos_dir(), fname)
    with open(dest_path, "wb") as f:
        f.write(content)
    photo_url = f"/api/bonos/photos/{fname}"
    saved = False
    if bono_id:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT id, client_id FROM bonos WHERE id = ?", (bono_id,))
        b_row = cursor.fetchone()
        if b_row:
            cursor.execute("UPDATE bonos SET photo_url = ? WHERE id = ?", (photo_url, bono_id))
            if b_row["client_id"]:
                cursor.execute("UPDATE clients SET photo_url = ? WHERE id = ?", (photo_url, b_row["client_id"]))
            conn.commit()
            saved = True
        conn.close()
    return {"success": True, "photo_url": photo_url, "saved": saved}


@app.get("/api/bonos/photos/{fname}")
def api_get_bono_photo(fname: str):
    """Sirve una foto de bono guardada (con fallback a la ruta antigua static/uploads/photos/)."""
    safe_name = os.path.basename(fname or "")
    if not safe_name or safe_name != fname or ".." in safe_name:
        raise HTTPException(status_code=400, detail="Nombre de archivo no válido.")
    candidates = [
        os.path.join(_bono_photos_dir(), safe_name),
        os.path.join(BASE_DIR, "static", "uploads", "photos", safe_name),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})
    raise HTTPException(status_code=404, detail="Foto no encontrada.")


@app.post("/api/bonos/{bono_id}/photo")
async def api_update_bono_photo(bono_id: int, request: Request):
    """Actualiza o elimina inmediatamente la foto de un bono."""
    payload = await request.json()
    photo_url = (payload.get("photo_url") or "").strip() or None
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id, client_id FROM bonos WHERE id = ?", (bono_id,))
    b_row = cursor.fetchone()
    if not b_row:
        conn.close()
        raise HTTPException(status_code=404, detail="Bono no encontrado.")
    cursor.execute("UPDATE bonos SET photo_url = ? WHERE id = ?", (photo_url, bono_id))
    if b_row["client_id"]:
        cursor.execute("UPDATE clients SET photo_url = ? WHERE id = ?", (photo_url, b_row["client_id"]))
    conn.commit()
    conn.close()
    return {"success": True, "photo_url": photo_url or ""}


@app.get("/api/bonos/finance-summary")
def api_bonos_finance_summary(
    period: str = "month",
    year: Optional[int] = None,
    month: Optional[int] = None,
    centro: str = "",
    nutri: str = "",
):
    """Control económico de bonos (mensual/anual/histórico) y liquidación de consultas a nutricionistas."""
    return finance_engine.build_finance_summary(
        db_path=DB_PATH,
        period=period,
        year=year,
        month=month,
        centro=centro,
        nutri=nutri,
    )


@app.post("/api/bonos/nutri-rates")
def api_set_nutri_rate(payload: Dict[str, Any] = Body(...)):
    """Guarda la tarifa por consulta (€) de un nutricionista."""
    nutri = str(payload.get("nutri") or "Román").strip()
    rate = float(payload.get("rate_per_consultation") or 0.0)
    return finance_engine.set_nutri_rate(DB_PATH, nutri=nutri, rate=rate)


@app.post("/api/bonos/finance-movements")
def api_add_finance_movement(payload: Dict[str, Any] = Body(...)):
    """Registra un gasto o un ingreso no procedente de bonos para contabilidad completa."""
    return finance_engine.add_finance_movement(
        DB_PATH,
        movement_type=str(payload.get("movement_type") or "gasto"),
        movement_date=str(payload.get("movement_date") or ""),
        concept=str(payload.get("concept") or ""),
        amount=float(payload.get("amount") or 0.0),
        category=str(payload.get("category") or "General"),
        payment_method=str(payload.get("payment_method") or "Transferencia"),
        centro=str(payload.get("centro") or "ANYD"),
        notes=str(payload.get("notes") or ""),
    )


@app.delete("/api/bonos/finance-movements/{movement_id}")
def api_delete_finance_movement(movement_id: int):
    """Elimina un movimiento contable manual."""
    return finance_engine.delete_finance_movement(DB_PATH, movement_id)


@app.post("/api/bonos/room-rental-settings")
def api_set_room_rental_settings(payload: Dict[str, Any] = Body(...)):
    """Guarda los parámetros de alquiler de sala (coste por consulta presencial y redondeo horario)."""
    return finance_engine.set_room_rental_setting(
        DB_PATH,
        centro=str(payload.get("centro") or "Tracius"),
        per_consultation_eur=float(payload.get("per_consultation_eur") or 5.0),
        round_multiple_eur=float(payload.get("round_multiple_eur") or 10.0),
    )


@app.get("/api/bonos/activos-recientes")
def api_bonos_activos_recientes():
    """Devuelve los bonos activos recientes para selección en 1-clic."""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT b.id, b.order_id, b.client_name, b.client_email, b.tipo_bono, 
               b.total_sessions, b.used_sessions, b.purchase_date, b.price, b.forma_pago,
               c.phone, c.id as client_id
        FROM bonos b
        LEFT JOIN clients c ON b.client_id = c.id
        WHERE b.status = 'Activo' AND b.used_sessions < b.total_sessions
        ORDER BY b.id DESC LIMIT 40
    """)
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return {"bonos": rows}


# --- ENDPOINTS IMAP DE ESCANEO DE PEDIDOS (info@anyd.es) ---

@app.get("/api/imap/status")
def api_imap_status():
    """Consulta el estado de la conexión IMAP con mail.anyd.es."""
    cfg = email_order_scanner.load_imap_config()
    return {
        "server": cfg.get("imap_server"),
        "port": cfg.get("imap_port"),
        "user": cfg.get("imap_user"),
        "live_mode": cfg.get("enable_live_imap"),
        "configured": bool(cfg.get("imap_password"))
    }

@app.post("/api/imap/scan-orders")
def api_imap_scan_orders(mark_as_read: bool = False, max_messages: int = 35, dry_run: bool = False):
    """
    Sondea la cuenta info@anyd.es en mail.anyd.es:993,
    contrasta contra BD, Excel y pedidos ya procesados/cancelados,
    e integra únicamente los pedidos de bonos NUEVOS (o devuelve vista previa si dry_run=True).
    """
    res = email_order_scanner.scan_imap_orders(mark_as_read=mark_as_read, max_messages=max_messages, dry_run=dry_run)
    # Tras integrar bonos nuevos, reconciliar si ya tenían alguna cita agendada en Reservio/Agenda
    if res.get("status") == "success" and not dry_run and res.get("new_orders_count", 0) > 0:
        try:
            usage = bono_sync_engine.reconcile_appointments_to_bonos(db_path=DB_PATH, sync_to_excel=False)
            res["bono_usage"] = usage
        except Exception as e:
            print(f"[AVISO RECONCILE POST-IMAP] {e}")
    return res


@app.post("/api/imap/commit-orders")
def api_imap_commit_orders(payload: Dict[str, Any] = Body(...)):
    """Confirma pedidos revisados manualmente (ingresar bono sí/no, dar de alta cliente sí/no) y reconcilia citas."""
    decisions = payload.get("decisions") or []
    res = email_order_scanner.commit_reviewed_orders(decisions)
    if res.get("imported_count", 0) > 0:
        try:
            usage = bono_sync_engine.reconcile_appointments_to_bonos(db_path=DB_PATH, sync_to_excel=False)
            res["bono_usage"] = usage
        except Exception as e:
            print(f"[AVISO RECONCILE POST-COMMIT] {e}")
    return res

@app.post("/api/bonos/reconcile-appointments")
def api_reconcile_bonos_appointments(include_reservio: bool = True):
    """
    Sincroniza Reservio (opcional) y marca automáticamente como consultas utilizadas
    todas las citas (de Reservio y del gestor de citas del agente) en los bonos activos.
    """
    reservio_res = None
    if include_reservio:
        try:
            reservio_res = sync_reservio_feed.run_reservio_sync()
        except Exception as e:
            reservio_res = {"error": str(e), "inserted": 0, "updated": 0, "bonos_consumed": 0, "bonos_details": []}

    # Reconciliar también citas locales del gestor de citas del agente
    usage_res = bono_sync_engine.reconcile_appointments_to_bonos(db_path=DB_PATH, sync_to_excel=False)

    # Combinar detalles de consultas consumidas (Reservio + Agenda local)
    all_consumed = list((reservio_res or {}).get("bonos_details", [])) + list(usage_res.get("consumed_details", []))
    total_consumed = len(all_consumed)

    return {
        "success": True,
        "reservio": reservio_res,
        "consumed_count": total_consumed,
        "consumed_details": all_consumed,
        "message": (
            f"Citas sincronizadas: {total_consumed} consulta(s) nueva(s) marcada(s) como utilizada(s) en los bonos."
            if total_consumed > 0
            else "Citas al día: todas las consultas de Reservio y Agenda ya estaban descontadas en sus bonos."
        )
    }

@app.post("/api/bonos/sync-all")
def api_bonos_sync_all(max_messages: int = 35, preview_orders: bool = False):
    """
    Sincronización integral en 1 clic desde Control de Bonos:
    0) Sincroniza bonos activos desde el Excel vinculado (si es accesible).
    1) Contrasta info@anyd.es (en modo preview si preview_orders=True para revisión previa).
    2) Sincroniza Reservio y cruza con el gestor de citas del agente.
    """
    excel_synced = 0
    try:
        excel_synced = sync_excel.sync_active_bonos()
    except Exception:
        excel_synced = 0

    imap_res = email_order_scanner.scan_imap_orders(mark_as_read=False, max_messages=max_messages, dry_run=preview_orders)

    reservio_res = None
    reservio_error = None
    try:
        reservio_res = sync_reservio_feed.run_reservio_sync()
    except Exception as e:
        reservio_error = str(e)
        reservio_res = {"inserted": 0, "updated": 0, "bonos_consumed": 0, "bonos_details": []}

    # Pase final de reconciliación (citas locales del agente + nuevos bonos recién entrados)
    usage_res = bono_sync_engine.reconcile_appointments_to_bonos(db_path=DB_PATH, sync_to_excel=False)

    consumed_details = list((reservio_res or {}).get("bonos_details", [])) + list(usage_res.get("consumed_details", []))
    new_orders = imap_res.get("new_orders", []) if imap_res.get("status") == "success" else []

    return {
        "success": True,
        "imap": imap_res,
        "new_orders_count": len(new_orders),
        "new_orders": new_orders,
        "skipped_existing_count": imap_res.get("skipped_existing_count", 0),
        "reservio": reservio_res,
        "reservio_error": reservio_error,
        "consumed_count": len(consumed_details),
        "consumed_details": consumed_details,
        "message": (
            f"Sincronización completa: {len(new_orders)} bono(s) nuevo(s) desde info@anyd.es · "
            f"{len(consumed_details)} consulta(s) marcada(s) como utilizada(s)."
        )
    }

@app.get("/api/config/email-imap")
def api_get_email_imap_config():
    """Devuelve la configuración IMAP actual sin exponer la contraseña."""
    cfg = email_order_scanner.load_imap_config()
    return {
        "imap_server": cfg.get("imap_server", "mail.anyd.es"),
        "imap_port": int(cfg.get("imap_port", 993)),
        "imap_user": cfg.get("imap_user", "info@anyd.es"),
        "enable_live_imap": bool(cfg.get("enable_live_imap", True)),
        "has_password": bool(cfg.get("imap_password")),
    }

@app.post("/api/config/email-imap")
def api_update_email_imap_config(payload: dict = Body(...)):
    """Prueba la conexión IMAP (opcional) y guarda la contraseña/configuración en config.json."""
    import imaplib
    cfg_path = email_order_scanner.CONFIG_FILE
    current_disk = {}
    if os.path.exists(cfg_path):
        with open(cfg_path, "r", encoding="utf-8") as f:
            current_disk = json.load(f)

    effective = email_order_scanner.load_imap_config()
    imap_server = (payload.get("imap_server") or effective.get("imap_server") or "mail.anyd.es").strip()
    imap_port = int(payload.get("imap_port") or effective.get("imap_port") or 993)
    imap_user = (payload.get("imap_user") or effective.get("imap_user") or "info@anyd.es").strip()
    new_pw = payload.get("imap_password")
    imap_password = new_pw.strip() if isinstance(new_pw, str) and new_pw.strip() else effective.get("imap_password", "")
    enable_live = bool(payload.get("enable_live_imap", True))
    test_conn = bool(payload.get("test_connection", True))

    if not imap_password:
        raise HTTPException(status_code=400, detail="Debes indicar una contraseña IMAP válida.")

    if test_conn:
        try:
            mail = imaplib.IMAP4_SSL(imap_server, imap_port, timeout=10)
            mail.login(imap_user, imap_password)
            mail.select("INBOX")
            mail.logout()
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"No se pudo conectar con {imap_user} ({imap_server}:{imap_port}): {e}")

    current_disk["imap_server"] = imap_server
    current_disk["imap_port"] = imap_port
    current_disk["imap_user"] = imap_user
    current_disk["imap_password"] = imap_password
    current_disk["enable_live_imap"] = enable_live

    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(current_disk, f, indent=4, ensure_ascii=False)

    return {
        "success": True,
        "imap_server": imap_server,
        "imap_port": imap_port,
        "imap_user": imap_user,
        "enable_live_imap": enable_live,
        "message": f"Acceso IMAP verificado y guardado para {imap_user}."
    }


@app.get("/api/admin/db-backup")
def api_admin_db_backup():
    """Genera y descarga una copia consistente de la base de datos SQLite actual."""
    import tempfile
    if not os.path.exists(DB_PATH):
        raise HTTPException(status_code=404, detail="Base de datos no encontrada.")
    fd, tmp_path = tempfile.mkstemp(prefix="anyd_backup_", suffix=".db")
    os.close(fd)
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(tmp_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    fname = f"anyd_booking_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    from starlette.background import BackgroundTask
    return FileResponse(
        tmp_path,
        media_type="application/octet-stream",
        filename=fname,
        background=BackgroundTask(lambda p=tmp_path: os.path.exists(p) and os.unlink(p)),
    )


@app.post("/api/admin/db-restore")
async def api_admin_db_restore(file: UploadFile = File(...)):
    """Restaura un archivo SQLite (.db) validado en DB_PATH (pensado para poblar disco persistente en Render)."""
    import shutil
    import tempfile
    raw = await file.read()
    if not raw or not raw.startswith(b"SQLite format 3\x00"):
        raise HTTPException(status_code=400, detail="El archivo no es una base de datos SQLite válida.")

    fd, tmp_path = tempfile.mkstemp(prefix="anyd_restore_", suffix=".db")
    os.close(fd)
    try:
        with open(tmp_path, "wb") as f:
            f.write(raw)
        chk = sqlite3.connect(tmp_path)
        try:
            tables = {r[0] for r in chk.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "bonos" not in tables or "clients" not in tables:
                raise HTTPException(status_code=400, detail="La base de datos no contiene las tablas 'bonos' y 'clients'.")
            bonos_cnt = chk.execute("SELECT COUNT(*) FROM bonos").fetchone()[0]
            clients_cnt = chk.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
        finally:
            chk.close()

        if os.path.dirname(DB_PATH):
            os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        if os.path.exists(DB_PATH):
            shutil.copy2(DB_PATH, DB_PATH + ".bak")
        shutil.copy2(tmp_path, DB_PATH)
        init_db()
        return {
            "success": True,
            "bonos": bonos_cnt,
            "clients": clients_cnt,
            "db_path": DB_PATH,
            "message": f"Base de datos restaurada ({bonos_cnt} bonos, {clients_cnt} pacientes).",
        }
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

# --- ENDPOINTS DE NOTIFICACIONES DE NUEVOS PEDIDOS (UI BANNER) ---

@app.get("/api/orders/pending-notifications")
def api_get_pending_order_notifications():
    """
    Retorna las notificaciones de nuevos pedidos que aún no han sido leídas por el usuario.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, order_id, client_name, client_email, client_phone, tipo_bono, price, source, created_at
        FROM order_notifications
        WHERE is_read = 0
        ORDER BY id DESC
    """)
    rows = cursor.fetchall()
    conn.close()
    return [{
        "id": r["id"],
        "order_id": r["order_id"],
        "client_name": r["client_name"],
        "client_email": r["client_email"],
        "client_phone": r["client_phone"],
        "tipo_bono": r["tipo_bono"],
        "price": r["price"],
        "source": r["source"],
        "created_at": str(r["created_at"])[:19]
    } for r in rows]

@app.post("/api/orders/dismiss-notification/{notif_id}")
def api_dismiss_order_notification(notif_id: int):
    """
    Marca como leída / descartada una notificación de nuevo pedido.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE order_notifications SET is_read = 1 WHERE id = ?", (notif_id,))
    conn.commit()
    conn.close()
    return {"success": True, "dismissed_id": notif_id}

@app.post("/api/orders/dismiss-all-notifications")
def api_dismiss_all_order_notifications():
    """
    Descarta todas las notificaciones pendientes.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("UPDATE order_notifications SET is_read = 1 WHERE is_read = 0")
    conn.commit()
    conn.close()
    return {"success": True}

@app.post("/api/orders/simulate-new-order")
def api_simulate_new_order(
    order_id: Optional[str] = None,
    client_name: Optional[str] = None,
    tipo_bono: Optional[str] = None,
    price: Optional[float] = 159.0
):
    """
    Simula la llegada de un nuevo pedido para pruebas de la alerta y banner UI.
    """
    import random
    o_id = order_id or f"TEST-{random.randint(10000, 99999)}"
    c_name = client_name or "Deportista Prueba"
    t_bono = tipo_bono or "Bono Trimestral (3 Sesiones)"
    
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    INSERT INTO order_notifications (order_id, client_name, client_email, client_phone, tipo_bono, price, source, is_read)
    VALUES (?, ?, 'prueba@anyd.es', '600123456', ?, ?, 'simulacion', 0)
    ON CONFLICT(order_id) DO UPDATE SET
        client_name = excluded.client_name,
        tipo_bono = excluded.tipo_bono,
        price = excluded.price,
        is_read = 0,
        created_at = CURRENT_TIMESTAMP
    """, (o_id, c_name, t_bono, price))
    cursor.execute("SELECT id FROM order_notifications WHERE order_id = ?", (o_id,))
    row = cursor.fetchone()
    new_id = row[0] if row else cursor.lastrowid
    conn.commit()
    conn.close()
    return {"success": True, "notification_id": new_id, "order_id": o_id, "client_name": c_name}


# --- ENDPOINTS DE ANALÍTICA, INGRESOS Y CONTROL DE SESIONES ---

@app.get("/api/analytics/financial-sessions")
def api_analytics_financial_sessions(period: str = "month", limit: int = 12):
    """
    Calcula simultáneamente:
    1. Criterio de Caja Cobrada (ventas de bonos).
    2. Criterio de Producción por Sesión Impartida (sesiones completadas).
    3. Sesiones totales, presenciales, online y canceladas.
    4. Alertas de bonos próximos a agotarse (1 o 0 sesiones) con enlace wa.me.
    """
    if period not in ["month", "week"]:
        period = "month"
    return analytics_manager.get_financial_and_sessions_analytics(period=period, limit=limit)


# --- ENDPOINTS WHATSAPP 1-CLIC ---

class WhatsAppLinkRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: str
    phone: str
    msg_type: str = "confirmation"
    date_str: Optional[str] = ""
    time_str: Optional[str] = ""
    modality: Optional[str] = "Presencial"
    service: Optional[str] = "Nutrición Deportiva"
    bono_type: Optional[str] = "Bono ANyD"
    remaining_sessions: Optional[int] = 1
    total_sessions: Optional[int] = 3

@app.post("/api/whatsapp/generate-link")
def api_whatsapp_generate_link(req: WhatsAppLinkRequest):
    """Genera enlace wa.me oficial con plantilla clínica formateada."""
    payload = whatsapp_service.build_whatsapp_payload(
        client_name=req.client_name,
        phone=req.phone,
        msg_type=req.msg_type,
        date_str=req.date_str,
        time_str=req.time_str,
        modality=req.modality,
        service=req.service,
        bono_type=req.bono_type,
        remaining_sessions=req.remaining_sessions,
        total_sessions=req.total_sessions
    )
    return payload


# --- ENDPOINTS RGPD Y CONSENTIMIENTO INFORMADO ---

class RecordRgpdConsentRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: Optional[str] = ""
    phone: Optional[str] = ""
    channel: str = "WhatsApp"
    reply_text: str = "ACEPTO"

@app.post("/api/rgpd/record-consent")
def api_record_rgpd_consent(req: RecordRgpdConsentRequest):
    """
    Registra de forma trazable e inmutable el consentimiento explícito (Art. 7 y 9.2.a RGPD).
    """
    conn = get_db()
    c = conn.cursor()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    client_id = req.client_id
    if not client_id and req.phone:
        clean_p = whatsapp_service.normalize_es_phone(req.phone)
        c.execute("SELECT id, fullname FROM clients WHERE phone LIKE ? OR phone LIKE ?", (f"%{req.phone[-9:]}%", f"%{clean_p}%"))
        row = c.fetchone()
        if row:
            client_id = row["id"]
            if not req.client_name:
                req.client_name = row["fullname"]

    # 1. Registrar auditoría inmutable en rgpd_consents
    c.execute("""
        INSERT INTO rgpd_consents (client_id, client_name, phone, channel, consent_type, status, patient_reply, timestamp)
        VALUES (?, ?, ?, ?, 'Datos de Salud y Planificación Nutricional', 'Aceptado', ?, ?)
    """, (client_id, req.client_name, req.phone, req.channel, req.reply_text, now_str))

    # 2. Actualizar ficha del cliente si está identificado
    if client_id:
        c.execute("""
            UPDATE clients 
            SET rgpd_accepted = 1, rgpd_date = ?, rgpd_channel = ?, rgpd_evidence = ?
            WHERE id = ?
        """, (now_str, req.channel, f"Consentimiento WhatsApp: '{req.reply_text}'", client_id))

    conn.commit()
    conn.close()
    return {
        "success": True,
        "client_id": client_id,
        "recorded_at": now_str,
        "channel": req.channel,
        "status": "Aceptado"
    }

@app.get("/api/rgpd/status/{client_id}")
def api_get_rgpd_status(client_id: int):
    """Consulta el estado de consentimiento RGPD de un deportista."""
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, fullname, phone, rgpd_accepted, rgpd_date, rgpd_channel FROM clients WHERE id = ?", (client_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Paciente no encontrado")

    c.execute("SELECT * FROM rgpd_consents WHERE client_id = ? ORDER BY id DESC LIMIT 5", (client_id,))
    audit_trail = [dict(r) for r in c.fetchall()]
    conn.close()

    return {
        "client_id": row["id"],
        "fullname": row["fullname"],
        "rgpd_accepted": bool(row["rgpd_accepted"]),
        "rgpd_date": row["rgpd_date"],
        "rgpd_channel": row["rgpd_channel"],
        "audit_trail": audit_trail
    }


@app.get("/api/rgpd/export/{client_id}")
def api_rgpd_export_client(client_id: int):
    """Derecho de acceso y portabilidad (Art. 15 y 20 RGPD): exporta en JSON estructurado toda la ficha del deportista."""
    data_360 = clinical_manager.get_athlete_360(client_id)
    if not data_360 or not data_360.get("client"):
        raise HTTPException(status_code=404, detail="Deportista no encontrado")
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT * FROM rgpd_consents WHERE client_id = ? ORDER BY id DESC", (client_id,))
    consents = [dict(r) for r in c.fetchall()]
    conn.close()
    return {
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "controller": "Román Illescas Quiroga · ANyD Nutricionistas (Col. MAD00274)",
        "regulation": "RGPD (UE) 2016/679 Art. 15 y 20 · LOPDGDD 3/2018",
        "rgpd_consents": consents,
        "athlete_record": data_360,
    }


class RgpdAnonymizeRequest(BaseModel):
    confirm: bool = False
    reason: Optional[str] = "Solicitud de supresión/bloqueo del interesado (Art. 17 RGPD)"


@app.post("/api/rgpd/anonymize/{client_id}")
def api_rgpd_anonymize_client(client_id: int, req: RgpdAnonymizeRequest):
    """
    Derecho de supresión y bloqueo (Art. 17 RGPD + Art. 32 LOPDGDD + Ley 41/2002):
    Anonimiza identificadores directos de contacto y elimina foto asociada conservando integridad estadística/clínica bloqueada.
    """
    if not req.confirm:
        raise HTTPException(status_code=400, detail="Se requiere confirmación explícita (confirm=true).")
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, fullname, photo_url FROM clients WHERE id = ?", (client_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Deportista no encontrado")

    anon_tag = f"ANONIMIZADO_RGPD_{client_id}"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    old_photo = row["photo_url"] or ""
    if old_photo.startswith("/static/uploads/"):
        abs_photo = os.path.join(BASE_DIR, old_photo.lstrip("/").replace("/", os.sep))
        if os.path.exists(abs_photo):
            try:
                os.unlink(abs_photo)
            except Exception:
                pass

    c.execute("""
        UPDATE clients
        SET firstname = 'Anonimizado', lastname = ?, fullname = ?,
            email = NULL, phone = NULL, address = NULL, photo_url = NULL,
            note = ?
        WHERE id = ?
    """, (f"#{client_id}", anon_tag, f"Bloqueado/anonimizado RGPD el {now_str}. Motivo: {req.reason}", client_id))
    c.execute("UPDATE appointments SET client_name = ?, client_email = NULL, client_phone = NULL WHERE client_id = ?", (anon_tag, client_id))
    c.execute("UPDATE bonos SET client_name = ?, client_email = NULL, client_phone = NULL, buyer_name = NULL WHERE client_id = ?", (anon_tag, client_id))
    c.execute("UPDATE tanita_measurements SET client_name = ? WHERE client_id = ?", (anon_tag, client_id))
    c.execute("""
        INSERT INTO rgpd_consents (client_id, client_name, phone, channel, consent_type, status, patient_reply, timestamp)
        VALUES (?, ?, '', 'Admin RGPD', 'Supresión / Anonimización (Art. 17 RGPD · Ley 41/2002)', 'Ejecutado', ?, ?)
    """, (client_id, anon_tag, req.reason or "", now_str))
    conn.commit()
    conn.close()
    return {"success": True, "client_id": client_id, "anonymized_as": anon_tag, "timestamp": now_str}


# --- ENDPOINTS TANITA MC-580 ---


class TanitaConnectRequest(BaseModel):
    port: str
    baud_rate: int = 9600

class TanitaSaveRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: str
    measurement: dict
    appointment_id: Optional[int] = None

@app.get("/tanita", response_class=HTMLResponse)
def page_tanita(request: Request):
    conn = get_db()
    cursor = conn.cursor()
    clients_list = _fetch_clients_ordered_by_bono(cursor)
    conn.close()
    return templates.TemplateResponse(request=request, name="tanita.html", context={"clients_list": clients_list})

@app.get("/api/tanita/ports")
def get_tanita_ports():
    ports = tanita_receiver.tanita_instance.get_available_ports()
    return {"ports": ports}

@app.post("/api/tanita/connect")
def connect_tanita(req: TanitaConnectRequest):
    success = tanita_receiver.tanita_instance.connect(port_name=req.port, baud_rate=req.baud_rate)
    return {"success": success, "port": req.port}

@app.post("/api/tanita/disconnect")
def disconnect_tanita():
    tanita_receiver.tanita_instance.disconnect()
    return {"success": True}

@app.get("/api/tanita/live")
def get_tanita_live():
    return {
        "connected": tanita_receiver.tanita_instance.is_listening,
        "active_port": tanita_receiver.tanita_instance.active_port,
        "latest_measurement": tanita_receiver.tanita_instance.latest_measurement
    }

@app.post("/api/tanita/simulate")
def simulate_tanita():
    meas = tanita_receiver.tanita_instance.simulate_measurement()
    return {"success": True, "measurement": meas}

@app.post("/api/tanita/upload")
async def upload_tanita(file: UploadFile = File(...)):
    try:
        content_bytes = await file.read()
        content_str = content_bytes.decode("utf-8", errors="replace")
        meas = tanita_receiver.tanita_instance.parse_csv_file(content_str)
        if meas:
            return {"success": True, "measurement": meas}
        return {"success": False, "message": "No se encontraron datos biométricos válidos en el archivo."}
    except Exception as e:
        return {"success": False, "message": f"Error leyendo el archivo: {e}"}

class TanitaFeedRequest(BaseModel):
    measurement: dict

@app.post("/api/tanita/feed")
def feed_tanita_measurement(req: TanitaFeedRequest, request: Request):
    """
    Recibe una medición desde el puente local Tanita o Web Serial y la almacena en memoria
    para que esté disponible inmediatamente en /api/tanita/live.
    Acceso: sesión válida o cabecera X-Tanita-Key (TANITA_BRIDGE_KEY).
    """
    if not auth_manager.verify_session_token(request.cookies.get("anyd_session")):
        _require_service_key(request, "TANITA_BRIDGE_KEY", "X-Tanita-Key")
    tanita_receiver.tanita_instance.latest_measurement = req.measurement
    tanita_receiver.tanita_instance.is_listening = True
    tanita_receiver.tanita_instance.active_port = "USB/COM Directo"
    return {"success": True, "measurement": req.measurement}

class TanitaRawParseRequest(BaseModel):
    raw_text: str

@app.post("/api/tanita/parse-raw")
def parse_tanita_raw(req: TanitaRawParseRequest):
    """
    Parsea una trama de texto en crudo recibida por Web Serial directamente desde el navegador o relay.
    """
    raw_str = req.raw_text.strip()
    if not raw_str:
        return {"success": False, "message": "Cadena de texto vacía."}
    
    meas = tanita_receiver.tanita_instance.parse_tanita_string(raw_str)
    if not meas or not meas.get("weight"):
        meas = tanita_receiver.tanita_instance.parse_csv_file(raw_str)
        
    if meas and meas.get("weight"):
        tanita_receiver.tanita_instance.latest_measurement = meas
        tanita_receiver.tanita_instance.is_listening = True
        tanita_receiver.tanita_instance.active_port = "Web Serial API (Navegador)"
        return {"success": True, "measurement": meas}
        
    return {"success": False, "message": "No se encontraron datos biométricos válidos en la trama de la báscula."}

# --- CONTROL REMOTO / CARGA DE PACIENTE EN BÁSCULA TANITA MC-580 ---
pending_tanita_command: Optional[Dict[str, Any]] = None

class TanitaSendCommandRequest(BaseModel):
    gender: Optional[int] = 1        # 1=Hombre, 2=Mujer
    body_type: Optional[int] = 2     # 2=Atleta, 0=Estándar
    height_cm: Optional[float] = 178.0
    age: Optional[int] = 30
    tare_kg: Optional[float] = 0.2

@app.post("/api/tanita/send-patient")
def api_tanita_send_patient(req: TanitaSendCommandRequest):
    """
    Encola la orden de inicialización de la báscula Tanita MC-580 con los datos del paciente
    (Sexo, Tipo de cuerpo, Altura, Edad y Tara de ropa).
    """
    global pending_tanita_command
    pending_tanita_command = {
        "gender": req.gender,
        "body_type": req.body_type,
        "height_cm": req.height_cm,
        "age": req.age,
        "tare_kg": req.tare_kg,
        "timestamp": time.time()
    }
    return {"success": True, "message": "Datos de paciente encolados para la báscula Tanita.", "command": pending_tanita_command}

@app.get("/api/tanita/pending-command")
def api_tanita_get_pending_command(request: Request):
    """
    Consultado por tanita_bridge.py en el PC de consulta.
    Si hay una orden pendiente reciente (<90 seg), la devuelve y la limpia.
    Acceso: sesión válida o cabecera X-Tanita-Key (TANITA_BRIDGE_KEY).
    """
    if not auth_manager.verify_session_token(request.cookies.get("anyd_session")):
        _require_service_key(request, "TANITA_BRIDGE_KEY", "X-Tanita-Key")
    global pending_tanita_command
    if pending_tanita_command and (time.time() - pending_tanita_command.get("timestamp", 0) < 90):
        cmd = pending_tanita_command
        pending_tanita_command = None
        return {"has_command": True, "command": cmd}
    return {"has_command": False}

@app.get("/api/client-tanita-profile")
def api_get_client_tanita_profile(name: str):
    """
    Recupera los datos antropométricos del paciente (Sexo, Edad, Altura)
    para enviar los comandos protocolarios D1..D4 a la báscula Tanita.
    """
    clean_name = name.strip()
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT c.id, c.fullname, ap.gender, ap.birth_date, ap.height_cm, ap.sport_discipline
        FROM clients c
        LEFT JOIN athlete_profiles ap ON c.id = ap.client_id
        WHERE LOWER(c.fullname) LIKE ? OR LOWER(c.fullname) = ?
        ORDER BY CASE WHEN LOWER(c.fullname) = ? THEN 1 ELSE 2 END, c.id DESC LIMIT 1
    """, (f"%{clean_name.lower()}%", clean_name.lower(), clean_name.lower()))
    row = cursor.fetchone()
    
    gender = "M"
    height = 175.0
    age = 30
    sport = "Deporte"
    
    if row:
        if row["gender"]:
            gender = row["gender"].upper()
        if row["height_cm"]:
            try: height = float(row["height_cm"])
            except: pass
        if row["birth_date"]:
            try:
                b_dt = datetime.strptime(str(row["birth_date"])[:10], "%Y-%m-%d")
                age = int((datetime.now() - b_dt).days / 365.25)
            except: pass
        if row["sport_discipline"]:
            sport = row["sport_discipline"]
    else:
        cursor.execute("""
            SELECT bmi, weight FROM tanita_measurements
            WHERE LOWER(client_name) LIKE ? ORDER BY id DESC LIMIT 1
        """, (f"%{clean_name.lower()}%",))
        t_row = cursor.fetchone()
        if t_row and t_row["bmi"] and t_row["weight"]:
            try:
                height = round(((float(t_row["weight"]) / float(t_row["bmi"])) ** 0.5) * 100, 1)
            except: pass

    conn.close()
    
    gender_code = 2 if gender in ("F", "MUJER", "FEMENINO") else 1
    body_type_code = 2 if len(sport) > 2 else 0

    return {
        "name": clean_name,
        "gender": gender,
        "gender_code": gender_code,
        "age": age,
        "height_cm": height,
        "body_type": body_type_code,
        "tare_kg": 0.2
    }

@app.post("/api/tanita/save")
def save_tanita(req: TanitaSaveRequest):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM clients WHERE LOWER(fullname) LIKE ? LIMIT 1", (f"%{req.client_name.strip().lower()}%",))
    client_row = cursor.fetchone()
    client_id = client_row["id"] if client_row else None
    conn.close()

    ok = tanita_receiver.tanita_instance.save_measurement_to_db(
        client_id=client_id,
        client_name=req.client_name,
        appt_id=req.appointment_id,
        data=req.measurement
    )
    return {"success": ok}

# --- ENDPOINTS GOOGLE DRIVE (EXPEDIENTES DEPORTISTAS) ---

class DriveActionRequest(BaseModel):
    name: str

class DriveTanitaSaveRequest(BaseModel):
    name: str
    measurement: dict

@app.get("/api/drive/folder-info")
def get_drive_folder_info(name: str):
    info = drive_manager.get_athlete_folder_info(name)
    return info

@app.post("/api/drive/open-folder")
def open_drive_folder(req: DriveActionRequest):
    res = drive_manager.open_athlete_folder(req.name)
    return res

@app.post("/api/drive/save-tanita")
def save_tanita_to_drive(req: DriveTanitaSaveRequest):
    res = drive_manager.save_tanita_report_to_athlete_folder(req.name, req.measurement)
    return res

# --- ENDPOINTS COPILOTO IA ANyD ---

class CopilotQueryRequest(BaseModel):
    prompt: str
    active_athlete: Optional[str] = None

@app.post("/api/ai/copilot")
def query_ai_copilot(req: CopilotQueryRequest):
    res = ai_copilot.process_copilot_query(req.prompt, req.active_athlete)
    return res

@app.get("/agente", response_class=HTMLResponse)
@app.get("/copiloto", response_class=HTMLResponse)
def page_agente_standalone(request: Request, client: Optional[str] = None):
    """
    Ventana exclusiva del Agente Copiloto ANyD.
    Permite tener el asistente clínico abierto en una ventana flotante independiente.
    """
    logo_b64 = dossier_pdf_generator.get_logo_base64()
    conn = get_db()
    cursor = conn.cursor()
    clients = _fetch_clients_ordered_by_bono(cursor)
    conn.close()

    return templates.TemplateResponse(
        request=request,
        name="agente.html",
        context={
            "logo_base64": logo_b64,
            "clients": clients,
            "initial_client": client or ""
        }
    )

@app.get("/api/athlete-summary")
def api_athlete_summary(name: str):
    """Retorna métricas clave, última Tanita, bonos y citas para el card táctico del deportista."""
    clean_name = name.strip()
    if not clean_name:
        return {"success": False, "error": "Nombre no especificado"}

    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
    SELECT id, fullname, phone, email, note, photo_url FROM clients
    WHERE LOWER(fullname) = ? OR LOWER(fullname) LIKE ?
    LIMIT 1
    """, (clean_name.lower(), f"%{clean_name.lower()}%"))
    client = cursor.fetchone()

    if not client:
        conn.close()
        return {"success": False, "error": "Deportista no encontrado"}

    client_id = client["id"]
    client_fullname = client["fullname"]
    client_photo = client["photo_url"] or ""

    # Última Tanita
    cursor.execute("""
    SELECT id, weight, fat_percent, ffm, muscle_mass, visceral_fat, bmr_cunningham, measurement_date, created_at
    FROM tanita_measurements
    WHERE client_id = ? OR LOWER(client_name) LIKE ?
    ORDER BY id DESC LIMIT 1
    """, (client_id, f"%{client_fullname.lower()}%"))
    tanita = cursor.fetchone()

    # Bonos activos
    cursor.execute("""
    SELECT id, tipo_bono, total_sessions, used_sessions, status
    FROM bonos
    WHERE (client_id = ? OR LOWER(client_name) LIKE ?) AND status = 'Activo'
    ORDER BY id DESC LIMIT 1
    """, (client_id, f"%{client_fullname.lower()}%"))
    bono = cursor.fetchone()

    # Próxima cita
    today_str = datetime.now().strftime("%Y-%m-%d")
    cursor.execute("""
    SELECT appointment_date, appointment_time, modality, status
    FROM appointments
    WHERE (client_id = ? OR LOWER(client_name) LIKE ?) AND appointment_date >= ? AND status != 'Cancelada'
    ORDER BY appointment_date ASC, appointment_time ASC LIMIT 1
    """, (client_id, f"%{client_fullname.lower()}%", today_str))
    next_appt = cursor.fetchone()

    conn.close()

    tanita_data = None
    if tanita:
        tanita_data = {
            "weight": tanita["weight"],
            "fat_percent": tanita["fat_percent"],
            "ffm": tanita["ffm"],
            "muscle_mass": tanita["muscle_mass"],
            "visceral_fat": tanita["visceral_fat"],
            "bmr_cunningham": tanita["bmr_cunningham"],
            "measurement_date": tanita["measurement_date"] or str(tanita["created_at"])[:10]
        }

    bono_data = None
    if bono:
        remaining = bono["total_sessions"] - bono["used_sessions"]
        bono_data = {
            "tipo_bono": bono["tipo_bono"],
            "total_sessions": bono["total_sessions"],
            "used_sessions": bono["used_sessions"],
            "remaining": remaining
        }

    appt_data = None
    if next_appt:
        appt_data = {
            "date": next_appt["appointment_date"],
            "time": next_appt["appointment_time"],
            "modality": next_appt["modality"]
        }

    return {
        "success": True,
        "client": {
            "id": client["id"],
            "fullname": client["fullname"],
            "phone": client["phone"] or "",
            "email": client["email"] or "",
            "note": client["note"] or "",
            "photo_url": client_photo
        },
        "tanita": tanita_data,
        "bono": bono_data,
        "next_appointment": appt_data
    }

# --- ENDPOINTS GESTIÓN DE FESTIVOS Y CIERRES (ALCORCÓN Y NACIONALES) ---

class AddHolidayRequest(BaseModel):
    date: str
    name: str
    scope: str = "Bloqueo Clínica / Congreso"
    is_closed: int = 1
    end_date: Optional[str] = None
    color: Optional[str] = None

@app.get("/api/holidays")
def api_get_holidays(start: Optional[str] = None, end: Optional[str] = None):
    return {"holidays": holidays_manager.get_holidays_list(start, end)}

@app.post("/api/holidays/add")
def api_add_holiday(req: AddHolidayRequest):
    """
    Bloquea un día o un rango completo de fechas (ej. Congresos, Fiestas, Vacaciones)
    impidiendo reservas online y mostrando el bloqueo en FullCalendar.
    """
    try:
        start_dt = datetime.strptime(req.date[:10], "%Y-%m-%d")
        end_dt = datetime.strptime(req.end_date[:10], "%Y-%m-%d") if req.end_date else start_dt
    except Exception as e:
        raise HTTPException(status_code=400, detail="Formato de fecha inválido. Utilice AAAA-MM-DD.")

    if end_dt < start_dt:
        raise HTTPException(status_code=400, detail="La fecha de fin no puede ser anterior a la de inicio.")

    count = 0
    cur_dt = start_dt
    scope = req.scope or "Bloqueo Clínica / Congreso"
    name = req.name.strip() if req.name else "Día Bloqueado (Congreso/Fiesta)"

    while cur_dt <= end_dt:
        cur_str = cur_dt.strftime("%Y-%m-%d")
        ok = holidays_manager.add_custom_holiday(cur_str, name, scope, req.is_closed, req.color)
        if not ok:
            raise HTTPException(status_code=500, detail=f"No se pudo guardar el bloqueo para el día {cur_str} en la base de datos.")
        count += 1
        cur_dt += timedelta(days=1)

    return {
        "success": True,
        "count": count,
        "message": f"Se ha(n) bloqueado {count} día(s) con éxito por '{name}'."
    }

class EditHolidayRequest(BaseModel):
    date: str
    name: str
    scope: str = "Bloqueo Clínica"
    color: Optional[str] = None

@app.put("/api/holidays/{holiday_id}")
def api_edit_holiday(holiday_id: int, req: EditHolidayRequest):
    """Actualiza un día bloqueado existente."""
    date_clean = req.date[:10]
    ok = holidays_manager.update_holiday(holiday_id, date_clean, req.name.strip(), req.scope, req.color)
    if not ok:
        raise HTTPException(status_code=500, detail="Error al actualizar el bloqueo en la base de datos.")
    return {
        "success": True,
        "message": f"Bloqueo actualizado con éxito para el día {date_clean}."
    }

@app.delete("/api/holidays/{holiday_id}")
def api_delete_holiday(holiday_id: int):
    ok = holidays_manager.remove_holiday(holiday_id)
    return {"success": ok}

# ========================================================
# GESTIÓN DE HORARIOS Y FRANJAS OFERTADAS (RESERVAS WEB)
# ========================================================

class DayScheduleItem(BaseModel):
    day_of_week: int
    is_enabled: bool = True
    slots: List[str] = []
    notes: Optional[str] = ""

class UpdateWeeklyScheduleRequest(BaseModel):
    days: List[DayScheduleItem]

class SpecificDateScheduleRequest(BaseModel):
    date: str
    is_enabled: bool = True
    slots: List[str] = []
    notes: Optional[str] = ""

@app.get("/api/booking-schedule")
def api_get_booking_schedule():
    """Devuelve la configuración semanal y las excepciones de fecha para reservas web."""
    return {
        "weekly": schedule_manager.get_weekly_schedule(),
        "specific_dates": schedule_manager.get_specific_date_schedules(),
        "all_possible_slots": schedule_manager.ALL_CLINICAL_SLOTS,
        "default_slots": schedule_manager.DEFAULT_WEEKDAY_SLOTS
    }

@app.put("/api/booking-schedule")
def api_update_weekly_schedule(req: UpdateWeeklyScheduleRequest):
    """Actualiza la oferta semanal de días y franjas de 30 min."""
    days_data = [d.model_dump() if hasattr(d, "model_dump") else d.dict() for d in req.days]
    ok = schedule_manager.save_weekly_schedule(days_data)
    if not ok:
        raise HTTPException(status_code=500, detail="Error al guardar el horario semanal de reservas.")
    return {
        "success": True,
        "message": "Horario semanal de reservas web actualizado correctamente."
    }

@app.post("/api/booking-schedule/date")
def api_save_date_schedule(req: SpecificDateScheduleRequest):
    """Configura u oferta franjas especiales para una fecha concreta."""
    ok = schedule_manager.save_date_schedule(req.date, req.is_enabled, req.slots, req.notes or "")
    if not ok:
        raise HTTPException(status_code=500, detail="Error al guardar el horario especial de fecha.")
    return {
        "success": True,
        "message": f"Horario especial para {req.date[:10]} guardado correctamente."
    }

@app.delete("/api/booking-schedule/date/{date}")
def api_delete_date_schedule(date: str):
    """Elimina la excepción de fecha específica y regresa al horario semanal."""
    ok = schedule_manager.delete_date_schedule(date)
    return {
        "success": ok,
        "message": f"Excepción para {date} eliminada. Aplica el horario semanal habitual."
    }

# --- ENDPOINTS DIETOWIN 2.0 (ANyD NUTRI-PLANNER) ---

class CalculateNeedsRequest(BaseModel):
    weight_kg: float
    ffm_kg: Optional[float] = 0.0
    height_cm: Optional[float] = 175.0
    age: Optional[int] = 30
    gender: Optional[str] = "M"
    formula: Optional[str] = "cunningham"
    pal: Optional[float] = 1.5
    goal: Optional[str] = "mantenimiento"

class SmartWeekRequest(BaseModel):
    target_kcal: float = 2200.0
    target_protein_g: float = 140.0

class SavePlanRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: str
    plan_name: str
    client_id: Optional[int] = None
    weight: Optional[float] = 0.0
    ffm: Optional[float] = 0.0
    bmr: Optional[float] = 0.0
    tdee: Optional[float] = 0.0
    target_kcal: Optional[float] = 0.0
    target_protein_g: Optional[float] = 0.0
    target_carbs_g: Optional[float] = 0.0
    target_fat_g: Optional[float] = 0.0
    weekly_data: Optional[Dict[str, Any]] = None
    notes: Optional[str] = ""

class CompleteNuevoPacienteRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: str
    email: Optional[str] = ""
    phone: Optional[str] = ""
    photo_base64: Optional[str] = ""
    birthdate: Optional[str] = ""
    age: Optional[int] = 30
    gender: Optional[str] = "M"
    height_cm: Optional[float] = 175.0
    bono_type: Optional[str] = ""
    order_id: Optional[str] = ""
    bono_price: Optional[float] = 159.0
    bono_payment: Optional[str] = "Transferencia"
    bono_action: Optional[str] = "auto"
    sport: Optional[str] = ""
    level: Optional[str] = ""
    weekly_hours: Optional[float] = 0.0
    goal: Optional[str] = ""
    supermarket: Optional[str] = "Mercadona"
    cook_style: Optional[str] = "rapida"
    notes: Optional[str] = ""
    weight_kg: Optional[float] = 75.0
    fat_percent: Optional[float] = 12.0
    ffm_kg: Optional[float] = 66.0
    muscle_kg: Optional[float] = 63.0
    water_percent: Optional[float] = 62.0
    visceral_fat: Optional[int] = 3
    bmr_cunningham: Optional[float] = 1950.0
    tdee_kcal: Optional[float] = 2700.0
    skinfolds: Optional[Dict[str, float]] = None
    perimeters: Optional[Dict[str, float]] = None
    sum_skinfolds: Optional[float] = None
    waist_cm: Optional[float] = None
    hip_cm: Optional[float] = None
    weekly_plan: Optional[Dict[str, Any]] = None

@app.get("/nuevo-paciente", response_class=HTMLResponse)
@app.get("/alta-paciente", response_class=HTMLResponse)
def page_nuevo_paciente(request: Request):
    """
    Workstation clínico guiado: Alta de nuevo paciente y flujo integral Dietowin 360°
    (Anamnesis -> Tanita MC-580 -> Cunningham 1980/1991 -> Macros ACSM/ISSN -> Patrón 7 Días -> Dossier en Drive).
    """
    logo_b64 = dossier_pdf_generator.get_logo_base64()
    return templates.TemplateResponse(
        request=request,
        name="nuevo_paciente.html",
        context={
            "logo_base64": logo_b64
        }
    )

@app.post("/api/nuevo-paciente/completar")
def api_completar_nuevo_paciente(req: CompleteNuevoPacienteRequest):
    """
    Procesa el pipeline completo de alta del paciente:
    1. Registra o actualiza al paciente en la tabla 'clients'.
    2. Archiva la valoración de composición corporal en 'tanita_measurements'.
    3. Guarda la planificación nutricional de 7 días en 'diet_plans'.
    4. Compila y guarda automáticamente el Dossier Oficial ANyD de 20 páginas (con Hoja de Nevera y Lista de Compra) en Drive.
    """
    conn = get_db()
    cursor = conn.cursor()

    client_name_clean = req.client_name.strip()
    if not client_name_clean:
        raise HTTPException(status_code=400, detail="El nombre del deportista es obligatorio.")

    email_clean = (req.email or "").strip().lower()

    # 1. Buscar o crear en clients
    cursor.execute("SELECT id FROM clients WHERE LOWER(fullname) = ? OR (email != '' AND LOWER(email) = ?)", 
                   (client_name_clean.lower(), email_clean))
    row = cursor.fetchone()

    client_note = f"Deporte: {req.sport or 'General'} | Nivel: {req.level or 'Popular'} | Horas/sem: {req.weekly_hours or 0}h | Objetivo: {req.goal or 'Salud/Rendimiento'} | Súper: {req.supermarket or 'Mercadona'} | Cocina: {req.cook_style or 'Rápida'}. {req.notes or ''}".strip()

    if row:
        client_id = row["id"]
        cursor.execute("""
            UPDATE clients 
            SET phone = COALESCE(NULLIF(?, ''), phone),
                email = COALESCE(NULLIF(?, ''), email),
                note = ?
            WHERE id = ?
        """, (req.phone or "", req.email or "", client_note, client_id))
    else:
        parts = client_name_clean.split(" ", 1)
        fname = parts[0]
        lname = parts[1] if len(parts) > 1 else ""
        cursor.execute("""
            INSERT INTO clients (firstname, lastname, fullname, email, phone, note)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (fname, lname, client_name_clean, req.email or "", req.phone or "", client_note))
        client_id = cursor.lastrowid

    # Guardar fotografía del paciente si se ha proporcionado
    if req.photo_base64 and len(req.photo_base64) > 50:
        try:
            import base64
            import re
            uploads_dir = os.path.join(BASE_DIR, "static", "uploads", "patients")
            os.makedirs(uploads_dir, exist_ok=True)
            img_b64 = req.photo_base64
            if "," in img_b64:
                img_b64 = img_b64.split(",", 1)[1]
            decoded_bytes = base64.b64decode(img_b64)
            safe_name = re.sub(r'[^a-zA-Z0-9_-]', '_', client_name_clean)
            photo_filename = f"{client_id}_{safe_name}.jpg"
            photo_disk_path = os.path.join(uploads_dir, photo_filename)
            with open(photo_disk_path, "wb") as f:
                f.write(decoded_bytes)
            photo_url = f"/static/uploads/patients/{photo_filename}"
            cursor.execute("UPDATE clients SET photo_url = ? WHERE id = ?", (photo_url, client_id))
        except Exception as pe:
            print(f"[PHOTO SAVE ERROR] {pe}")

    # 2. Guardar medición en tanita_measurements
    today_str = datetime.now().strftime("%Y-%m-%d")
    bmi = round(req.weight_kg / (((req.height_cm or 175.0) / 100) ** 2), 1) if req.height_cm and req.height_cm > 0 else 24.0
    fat_mass = round((req.weight_kg or 75.0) * ((req.fat_percent or 12.0) / 100), 2)

    skinfolds_str = json.dumps(req.skinfolds) if req.skinfolds else None
    perimeters_str = json.dumps(req.perimeters) if req.perimeters else None

    cursor.execute("""
        INSERT INTO tanita_measurements (
            client_id, client_name, measurement_date, weight, bmi, fat_percent, fat_mass,
            muscle_mass, ffm, water_percent, visceral_fat, bmr_cunningham,
            skinfolds_json, perimeters_json, sum_skinfolds, waist_cm, hip_cm
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        client_id, client_name_clean, today_str, req.weight_kg or 75.0, bmi, req.fat_percent or 12.0, fat_mass,
        req.muscle_kg or 63.0, req.ffm_kg or 66.0, req.water_percent or 62.0, req.visceral_fat or 3, req.bmr_cunningham or 1950.0,
        skinfolds_str, perimeters_str, req.sum_skinfolds, req.waist_cm, req.hip_cm
    ))
    conn.commit()
    conn.close()

    # 3. Guardar plan semanal en diet_plans
    plan_name = f"Patrón Nutricional Oficial 7 Días - {client_name_clean}"
    weekly_data = req.weekly_plan
    if not weekly_data or not isinstance(weekly_data, dict) or not weekly_data.get("Lunes"):
        gen_res = diet_manager.generate_smart_week(target_kcal=req.tdee_kcal or 2500.0, target_protein_g=(req.weight_kg or 75.0) * 2.0)
        weekly_data = gen_res.get("week", {})

    target_prot = round((req.weight_kg or 75.0) * 2.0, 1)
    target_carbs = round((req.weight_kg or 75.0) * 4.5, 1)
    target_fat = round(((req.tdee_kcal or 2500.0) * 0.25) / 9.0, 1)

    diet_manager.save_diet_plan(
        client_name=client_name_clean,
        plan_name=plan_name,
        client_id=client_id,
        weight=req.weight_kg or 75.0,
        ffm=req.ffm_kg or 66.0,
        bmr=req.bmr_cunningham or 1950.0,
        tdee=req.tdee_kcal or 2500.0,
        target_kcal=req.tdee_kcal or 2500.0,
        target_prot=target_prot,
        target_carbs=target_carbs,
        target_fat=target_fat,
        weekly_data=weekly_data,
        notes=client_note
    )

    # 4. Compilar y generar automáticamente el Dossier Oficial de 20 páginas con Edge y Drive
    overrides = {
        "name": client_name_clean,
        "weight_kg": req.weight_kg or 75.0,
        "fat_percent": req.fat_percent or 12.0,
        "ffm_kg": req.ffm_kg or 66.0,
        "muscle_kg": req.muscle_kg or 63.0,
        "sport": req.sport or "Deporte",
        "sum_skinfolds": req.sum_skinfolds,
        "skinfolds": req.skinfolds,
        "perimeters": req.perimeters,
        "waist_cm": req.waist_cm,
        "hip_cm": req.hip_cm,
        "goal": req.goal or "Pérdida de grasa / Rendimiento",
        "bmr_cunningham": int(req.bmr_cunningham or 1950),
        "tdee_kcal": int(req.tdee_kcal or 2600)
    }

    dossier_res = dossier_pdf_generator.auto_generate_official_dossier(
        client_name=client_name_clean,
        user_plan=weekly_data,
        overrides=overrides
    )

    # 5. Gestión de Bono y Sellado de Consulta en Excel (Fase 1)
    bono_record_info = None
    if req.bono_type and req.bono_type.strip():
        tipo_bono = req.bono_type.strip()
        num_sessions = excel_manager.determine_num_sessions(tipo_bono)
        order_id = req.order_id or ""

        # Si no hay orden o es nueva, asegurar compra en Excel y DB
        if not order_id:
            conn_temp = get_db()
            c_temp = conn_temp.cursor()
            c_temp.execute("SELECT MAX(CAST(order_id AS INTEGER)) FROM bonos WHERE order_id GLOB '[0-9]*'")
            max_r = c_temp.fetchone()
            max_id = max_r[0] if (max_r and max_r[0]) else 25783
            order_id = str(max_id + 1)

            excel_manager.add_purchase_to_excel(
                centro="ANYD",
                nombre=client_name_clean,
                tipo_bono=tipo_bono,
                fecha_compra=today_str,
                n_pedido=order_id,
                importe=req.bono_price or 159.0,
                forma_pago=req.bono_payment or "Transferencia",
                nutri="Román",
                num_sesiones=num_sessions
            )

            c_temp.execute("""
            INSERT INTO bonos (order_id, client_id, client_name, client_email, tipo_bono, total_sessions, used_sessions, purchase_date, price, status, centro, forma_pago, nutri)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, 'Activo', 'ANYD', ?, 'Román')
            ON CONFLICT(order_id) DO NOTHING
            """, (order_id, client_id, client_name_clean, email_clean, tipo_bono, num_sessions, today_str, float(req.bono_price or 159.0), req.bono_payment or "Transferencia"))
            conn_temp.commit()
            conn_temp.close()

        # Firmar / sellar la primera consulta en Excel con 'Román DD/MM/AAAA'
        today_formatted = datetime.now().strftime("%d/%m/%Y")
        excel_stamped, is_exhausted = excel_manager.record_consultation_in_excel(
            n_pedido=order_id,
            nombre=client_name_clean,
            date_str=today_formatted,
            nutri="Román"
        )

        # Actualizar used_sessions en DB
        conn_up = get_db()
        c_up = conn_up.cursor()
        c_up.execute("""
            UPDATE bonos
            SET used_sessions = used_sessions + 1,
                status = CASE WHEN used_sessions + 1 >= total_sessions THEN 'Completado' ELSE 'Activo' END
            WHERE order_id = ?
        """, (order_id,))
        crm_manager.sync_client_active_bono(conn_up, client_id)
        conn_up.commit()
        conn_up.close()

        bono_record_info = {
            "order_id": order_id,
            "tipo_bono": tipo_bono,
            "excel_stamped": excel_stamped,
            "is_exhausted": is_exhausted
        }

    return {
        "success": True,
        "client_id": client_id,
        "client_name": client_name_clean,
        "pdf_url": dossier_res.get("pdf_url"),
        "html_url": dossier_res.get("html_url"),
        "drive_folder": dossier_res.get("drive_folder"),
        "bono_info": bono_record_info,
        "message": "Alta de paciente completada, dossier compilado y consulta sellada en Excel."
    }

class PatientPhotoUploadRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: Optional[str] = ""
    photo_base64: str

@app.post("/api/patient/photo")
def api_upload_patient_photo(req: PatientPhotoUploadRequest):
    """Guarda o actualiza la fotografía del paciente desde el móvil, WhatsApp o PC."""
    conn = get_db()
    cursor = conn.cursor()
    client = None
    if req.client_id:
        cursor.execute("SELECT id, fullname FROM clients WHERE id = ?", (req.client_id,))
        client = cursor.fetchone()
    elif req.client_name:
        cursor.execute("SELECT id, fullname FROM clients WHERE LOWER(fullname) = ? LIMIT 1", (req.client_name.strip().lower(),))
        client = cursor.fetchone()

    if not client:
        conn.close()
        raise HTTPException(status_code=404, detail="Deportista no encontrado")

    c_id = client["id"]
    c_name = client["fullname"]
    uploads_dir = os.path.join(BASE_DIR, "static", "uploads", "patients")
    os.makedirs(uploads_dir, exist_ok=True)

    import base64
    import re
    img_b64 = req.photo_base64 or ""
    if "," in img_b64:
        img_b64 = img_b64.split(",", 1)[1]
    try:
        decoded = base64.b64decode(img_b64, validate=False)
    except Exception:
        conn.close()
        raise HTTPException(status_code=400, detail="Imagen Base64 no válida.")
    if len(decoded) > 5 * 1024 * 1024:
        conn.close()
        raise HTTPException(status_code=400, detail="La imagen supera el límite de 5 MB.")
    if decoded.startswith(b"\xff\xd8\xff"):
        ext = ".jpg"
    elif decoded.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = ".png"
    elif decoded.startswith(b"RIFF") and decoded[8:12] == b"WEBP":
        ext = ".webp"
    else:
        conn.close()
        raise HTTPException(status_code=400, detail="Formato de imagen no permitido (solo JPG, PNG o WEBP).")
    safe_name = re.sub(r'[^a-zA-Z0-9_-]', '_', c_name)
    photo_filename = f"{c_id}_{safe_name}{ext}"
    photo_path = os.path.join(uploads_dir, photo_filename)
    with open(photo_path, "wb") as f:
        f.write(decoded)

    photo_url = f"/static/uploads/patients/{photo_filename}"
    cursor.execute("UPDATE clients SET photo_url = ? WHERE id = ?", (photo_url, c_id))
    conn.commit()
    conn.close()
    return {"success": True, "photo_url": photo_url, "message": "Fotografía guardada con éxito"}

@app.get("/patrones-nutricionales", response_class=HTMLResponse)
@app.get("/patron-nutricional", response_class=HTMLResponse)
@app.get("/dietas", response_class=HTMLResponse)
def page_patrones_nutricionales(request: Request, client: Optional[str] = None):
    conn = get_db()
    cursor = conn.cursor()
    clients = _fetch_clients_ordered_by_bono(cursor)
    conn.close()

    groups = diet_manager.get_canonical_groups()
    recipes_info = diet_manager.get_recipes(limit=1)
    foods_info = diet_manager.get_foods(limit=1)

    return templates.TemplateResponse(request=request, name="dietas.html", context={
        "clients": clients,
        "selected_client": client or "",
        "groups": groups,
        "total_recipes": recipes_info["total"],
        "total_foods": foods_info["total"]
    })

@app.get("/api/diet/recipes")
def api_get_recipes(q: str = "", group: str = "", meal_slot: str = "", limit: int = 50, offset: int = 0):
    return diet_manager.get_recipes(query=q, group=group, meal_slot=meal_slot, limit=limit, offset=offset)

@app.get("/api/diet/foods")
def api_get_foods(q: str = "", familia: str = "", fuente: str = "", limit: int = 50, offset: int = 0):
    return diet_manager.get_foods(query=q, familia=familia, fuente=fuente, limit=limit, offset=offset)

@app.get("/api/diet/food/{food_id}")
def api_get_food_detail(food_id: int):
    food = diet_manager.get_food_by_id(food_id)
    if not food:
        raise HTTPException(status_code=404, detail="Alimento no encontrado")
    return food

@app.get("/api/diet/off/search")
def api_search_off(q: str = "", limit: int = 15):
    if not q or len(q.strip()) < 2:
        return {"products": []}
    return {"products": diet_manager.search_open_food_facts(q, page_size=limit)}

@app.get("/api/diet/off/import")
@app.post("/api/diet/off/import")
def api_import_off(item: Dict[str, Any] = Body(...)):
    res = diet_manager.import_off_product_to_db(item)
    return res

# --- ENDPOINTS CRUD Y MANTENIMIENTO DE RECETAS ---
@app.get("/api/diet/recipe/{recipe_id}")
def api_get_recipe_detail(recipe_id: int):
    recipe = diet_manager.get_recipe_by_id(recipe_id)
    if not recipe:
        raise HTTPException(status_code=404, detail="Receta no encontrada")
    return recipe

@app.post("/api/diet/recipe")
def api_create_recipe(data: Dict[str, Any] = Body(...)):
    return diet_manager.create_recipe(data)

@app.put("/api/diet/recipe/{recipe_id}")
def api_update_recipe(recipe_id: int, data: Dict[str, Any] = Body(...)):
    return diet_manager.update_recipe(recipe_id, data)

@app.delete("/api/diet/recipe/{recipe_id}")
def api_delete_recipe(recipe_id: int):
    return diet_manager.delete_recipe(recipe_id)

@app.post("/api/diet/recipe/{recipe_id}/copy")
def api_copy_recipe(recipe_id: int):
    return diet_manager.copy_recipe(recipe_id)

# --- ENDPOINTS CRUD Y MANTENIMIENTO DE ALIMENTOS ---
@app.post("/api/diet/food")
def api_create_food(data: Dict[str, Any] = Body(...)):
    return diet_manager.create_food(data)

@app.put("/api/diet/food/{food_id}")
def api_update_food(food_id: int, data: Dict[str, Any] = Body(...)):
    return diet_manager.update_food(food_id, data)

@app.delete("/api/diet/food/{food_id}")
def api_delete_food(food_id: int):
    return diet_manager.delete_food(food_id)

@app.post("/api/diet/food/{food_id}/copy")
def api_copy_food(food_id: int):
    return diet_manager.copy_food(food_id)

@app.get("/api/diet/groups")
def api_get_diet_groups():
    return {"groups": diet_manager.get_canonical_groups()}

@app.post("/api/diet/calculate-needs")
def api_calculate_needs(req: CalculateNeedsRequest):
    return diet_manager.calculate_metabolism(
        weight_kg=req.weight_kg,
        ffm_kg=req.ffm_kg or 0.0,
        height_cm=req.height_cm or 175.0,
        age=req.age or 30,
        gender=req.gender or "M",
        formula=req.formula or "cunningham",
        pal=req.pal or 1.5,
        goal=req.goal or "mantenimiento"
    )

@app.post("/api/diet/generate-smart-week")
def api_generate_smart_week(req: SmartWeekRequest):
    return diet_manager.generate_smart_week(
        target_kcal=req.target_kcal,
        target_protein_g=req.target_protein_g
    )

@app.post("/api/diet/plan/save")
def api_save_diet_plan(req: SavePlanRequest):
    plan_id = diet_manager.save_diet_plan(
        client_name=req.client_name,
        plan_name=req.plan_name,
        client_id=req.client_id,
        weight=req.weight or 0.0,
        ffm=req.ffm or 0.0,
        bmr=req.bmr or 0.0,
        tdee=req.tdee or 0.0,
        target_kcal=req.target_kcal or 0.0,
        target_prot=req.target_protein_g or 0.0,
        target_carbs=req.target_carbs_g or 0.0,
        target_fat=req.target_fat_g or 0.0,
        weekly_data=req.weekly_data or {},
        notes=req.notes or ""
    )
    return {"success": True, "plan_id": plan_id, "message": f"Plan '{req.plan_name}' guardado con éxito."}

@app.get("/api/diet/plans")
def api_get_diet_plans(client: str = ""):
    plans = diet_manager.get_diet_plans_list(client_name=client)
    return {"plans": plans}

@app.get("/api/diet/plan/{plan_id}")
def api_get_diet_plan(plan_id: int):
    plan = diet_manager.get_diet_plan_by_id(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan no encontrado")
    return plan

@app.post("/api/diet/shopping-list")
def api_generate_shopping_list(data: Dict[str, Any] = Body(...)):
    week_data = data.get("week_data") or data
    return diet_manager.generate_shopping_list(week_data)

@app.get("/api/diet/latest-tanita/{client_name}")
def api_get_latest_tanita(client_name: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
    SELECT weight, ffm, fat_percent, muscle_mass, bmr_cunningham, measurement_date
    FROM tanita_measurements
    WHERE client_name LIKE ?
    ORDER BY measurement_date DESC, id DESC LIMIT 1
    """, (f"%{client_name.strip()}%",))
    row = cursor.fetchone()
    conn.close()
    if row:
        return {"found": True, "data": dict(row)}
    return {"found": False}

@app.post("/api/diet/upload-training-schedule")
async def api_upload_training_schedule(file: UploadFile = File(...), weight_kg: float = 75.0):
    try:
        content = await file.read()
        res = diet_manager.parse_training_excel_or_csv(
            file_bytes=content,
            filename=file.filename or "entrenamientos.xlsx",
            weight_kg=weight_kg
        )
        return {"success": True, **res}
    except Exception as e:
        return {"success": False, "error": str(e)}

@app.post("/api/diet/calculate-peri-workout")
def api_calculate_peri_workout(payload: Dict[str, Any] = Body(...)):
    guidelines = diet_manager.compute_peri_workout_guidelines(
        sport=payload.get("sport", "Entrenamiento"),
        duration_min=int(payload.get("duration_min", 60)),
        intensity=payload.get("intensity", "Moderada"),
        weight_kg=float(payload.get("weight_kg", 75.0)),
        start_time=payload.get("start_time", "18:00"),
        notes=payload.get("notes", "")
    )
    return {"success": True, "guidelines": guidelines}

@app.get("/api/diet/download-training-template")
def api_download_training_template():
    excel_bytes = diet_manager.generate_training_excel_template()
    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=plantilla_entrenamientos_anyd.xlsx"}
    )

@app.get("/api/diet/athlete-details/{client_name}")
def api_get_athlete_details(client_name: str):
    return diet_manager.get_athlete_clinical_parameters(client_name)

@app.get("/api/diet/athlete-training-files")
def api_get_athlete_training_files(name: str):
    return {"files": diet_manager.get_athlete_training_files_from_drive(name)}

class LoadTrainingFileRequest(BaseModel):
    file_path: str
    weight_kg: Optional[float] = 75.0

@app.post("/api/diet/load-athlete-training-file")
def api_load_athlete_training_file(req: LoadTrainingFileRequest):
    return diet_manager.load_training_file_by_path(req.file_path, req.weight_kg or 75.0)

class ParsePastedTrainingRequest(BaseModel):
    text: str
    weight_kg: Optional[float] = 75.0
    auto_periodize_carbs: Optional[bool] = True
    auto_adjust_digestibility: Optional[bool] = True

@app.post("/api/diet/parse-pasted-training")
def api_parse_pasted_training(req: ParsePastedTrainingRequest):
    """
    Parsea texto plano de entrenamientos (Copy-Paste) y genera el microciclo
    con las 28 disciplinas oficiales ANyD, periodización de hidratos ACSM/IOC
    y protocolos de digestibilidad peri-entreno.
    """
    return training_parser.parse_training_copy_paste(
        raw_text=req.text,
        weight_kg=req.weight_kg or 75.0,
        auto_periodize_carbs=bool(req.auto_periodize_carbs),
        auto_adjust_digestibility=bool(req.auto_adjust_digestibility)
    )

@app.get("/api/diet/dietowin-client-sheet/{client_name}")
def api_get_dietowin_client_sheet(client_name: str):
    """
    Recupera el expediente completo del cliente en Dietowin / SuiteBiológica 11:
    última composición corporal (BIA Tanita MC-580 / PDF / Excel / Anamnesis)
    e historial de patrones nutricionales guardados en DietaWeb.
    """
    return dietowin_scanner.scan_client_dietowin_profile(client_name)

class SaveDietowinCompositionRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: str
    weight: Optional[float] = None
    ffm: Optional[float] = None
    fat_percent: Optional[float] = None
    muscle_mass: Optional[float] = None
    water_percent: Optional[float] = None
    bone_mass: Optional[float] = None
    visceral_fat: Optional[float] = None
    measurement_date: Optional[str] = None

@app.post("/api/diet/save-dietowin-composition")
def api_save_dietowin_composition(req: SaveDietowinCompositionRequest):
    """
    Guarda o edita los parámetros de composición corporal del deportista
    en tanita_measurements y actualiza el expediente clínico.
    """
    compo_dict = {
        "weight_kg": req.weight,
        "ffm_kg": req.ffm,
        "fat_percent": req.fat_percent,
        "muscle_mass_kg": req.muscle_mass,
        "water_percent": req.water_percent,
        "bone_mass_kg": req.bone_mass,
        "visceral_fat": req.visceral_fat,
        "measurement_date": req.measurement_date
    }
    ok = dietowin_scanner.save_dietowin_composition_to_db(req.client_name, compo_dict)
    bmr_c = round(500 + 22 * float(req.ffm)) if req.ffm else None
    return {
        "success": ok,
        "bmr_cunningham": bmr_c,
        "message": "Composición corporal guardada con éxito en el expediente del deportista." if ok else "Error al guardar en el expediente."
    }

class LoadOrRegisterPatientRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: str
    phone: Optional[str] = ""
    email: Optional[str] = ""
    auto_register: Optional[bool] = True

@app.post("/api/diet/load-or-register-patient")
def api_load_or_register_patient(req: LoadOrRegisterPatientRequest):
    """
    Comprueba si el paciente existe; si no, lo da de alta en el CRM.
    Recupera:
    1. Datos del cliente (clients + athlete_profiles).
    2. Ultima composicion corporal (BIA Tanita / Dietowin).
    3. Notas particulares agregadas (Dietowin consejos, CRM, evolucion medica, anamnesis).
    4. Ultimo patron nutricional de Dietowin (*.DW11W) listo para cargar en el cuadrante del agente.
    """
    check_res = dietowin_scanner.check_or_register_athlete(
        client_name=req.client_name,
        phone=req.phone or "",
        email=req.email or "",
        auto_register=bool(req.auto_register)
    )
    
    compo_profile = dietowin_scanner.scan_client_dietowin_profile(req.client_name)
    composition = compo_profile.get("composition")
    particular_notes = dietowin_scanner.get_client_particular_notes(req.client_name)
    dw_pattern = dietowin_scanner.parse_latest_dw11w_for_client(req.client_name)
    
    return {
        "success": True,
        "action": check_res.get("action", "loaded"),
        "message": check_res.get("message", "Paciente procesado."),
        "client": check_res.get("client"),
        "composition": composition,
        "particular_notes": particular_notes,
        "dietowin_pattern": dw_pattern
    }

@app.get("/api/diet/athlete-evolution/{client_name}")
def api_get_athlete_evolution(client_name: str):
    """
    Recupera todo el historial evolutivo de consultas, pesajes y variaciones de composicion
    para generar graficos evolutivos interactivos.
    """
    return dietowin_scanner.get_athlete_evolution_history(client_name)

class AddConsultationMeasurementRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: str
    measurement_date: Optional[str] = None
    weight: float
    fat_percent: Optional[float] = None
    fat_mass: Optional[float] = None
    ffm: Optional[float] = None
    muscle_mass: Optional[float] = None
    water_percent: Optional[float] = None
    bone_mass: Optional[float] = None
    visceral_fat: Optional[float] = None
    bmi: Optional[float] = None
    cintura_cm: Optional[float] = None
    cadera_cm: Optional[float] = None
    brazo_cm: Optional[float] = None
    muslo_cm: Optional[float] = None
    notes: Optional[str] = ""

@app.post("/api/diet/add-consultation-measurement")
def api_add_consultation_measurement(req: AddConsultationMeasurementRequest):
    """
    Permite al agente actuar como gestor principal e introducir nuevos valores
    de consulta para continuar con los evolutivos del paciente.
    """
    return dietowin_scanner.add_consultation_measurement(req.client_name, req.dict())



# ==========================================
# RUTAS PATRÓN NUTRICIONAL OFICIAL (20 PÁGINAS PDF)
# ==========================================

class OfficialDossierRequest(BaseModel):
    client_id: Optional[int] = None
    client_name: str
    weekly_plan: Optional[Dict[str, Any]] = None
    overrides: Optional[Dict[str, Any]] = None

@app.post("/api/diet/generate-official-dossier-pdf")
def api_generate_official_dossier_pdf(req: OfficialDossierRequest):
    """
    Automatización integral ANyD:
    Extrae composición corporal Tanita MC-580 + Cuadrante de entrenamientos Drive + Plan de 7 días,
    compila el PDF vectorial de 20 páginas mediante Microsoft Edge y lo guarda en Google Drive.
    """
    import urllib.parse
    res = dossier_pdf_generator.auto_generate_official_dossier(
        client_name=req.client_name,
        user_plan=req.weekly_plan,
        overrides=req.overrides
    )
    if res.get("success"):
        res["pdf_url"] = f"/api/diet/download-dossier-pdf?client={urllib.parse.quote(req.client_name)}"
    return res

@app.get("/api/diet/download-dossier-pdf")
def api_download_official_dossier_pdf(client: str):
    """
    Sirve el PDF oficial generado de 20 páginas para previsualización directa o descarga.
    """
    safe_name = dossier_pdf_generator.sanitize_filename(client.strip())
    folder = dossier_pdf_generator.find_athlete_drive_folder(client.strip())
    pdf_path = None

    if folder and os.path.exists(folder):
        for f in os.listdir(folder):
            if f.endswith(".pdf") and "20_paginas" in f.lower():
                pdf_path = os.path.join(folder, f)
                break
        if not pdf_path:
            candidate = os.path.join(folder, f"Patron_Nutricional_20_Paginas_{safe_name}_Oficial.pdf")
            if os.path.exists(candidate):
                pdf_path = candidate

    if not pdf_path or not os.path.exists(pdf_path):
        candidate_scratch = os.path.join(dossier_pdf_generator.SCRATCH_DIR, f"temp_Patron_Nutricional_20_Paginas_{safe_name}_Oficial.pdf")
        if os.path.exists(candidate_scratch):
            pdf_path = candidate_scratch

    if not pdf_path or not os.path.exists(pdf_path):
        raise HTTPException(status_code=404, detail="PDF oficial no encontrado en la carpeta de Google Drive.")

    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"inline; filename={os.path.basename(pdf_path)}"}
    )

@app.get("/api/diet/view-dossier-html")
def api_view_dossier_html(client: str):
    """
    Sirve la versión HTML completa del Patrón Nutricional Oficial de 20 páginas
    para previsualización o impresión directa a PDF mediante el motor del navegador (Ctrl+P / Imprimir).
    """
    safe_name = dossier_pdf_generator.sanitize_filename(client.strip())
    folder = dossier_pdf_generator.find_athlete_drive_folder(client.strip())
    html_path = None

    if folder and os.path.exists(folder):
        candidate = os.path.join(folder, f"Patron_Nutricional_20_Paginas_{safe_name}.html")
        if os.path.exists(candidate):
            html_path = candidate

    if not html_path or not os.path.exists(html_path):
        candidate_scratch = os.path.join(dossier_pdf_generator.SCRATCH_DIR, f"Patron_Nutricional_20_Paginas_{safe_name}.html")
        if os.path.exists(candidate_scratch):
            html_path = candidate_scratch

    # Si todavía no existe, generarlo al vuelo
    if not html_path or not os.path.exists(html_path):
        res = dossier_pdf_generator.auto_generate_official_dossier(client)
        html_path = res.get("html_path")

    if not html_path or not os.path.exists(html_path):
        raise HTTPException(status_code=404, detail="Dossier HTML no encontrado.")

    with open(html_path, "r", encoding="utf-8") as f:
        html_content = f.read()

    # Inyectar barra de herramientas flotante de impresión si no la tiene
    if "btn-floating-print" not in html_content:
        floating_toolbar = '''
        <div style="position:fixed; top:16px; right:20px; z-index:99999; display:flex; gap:10px;" class="no-print">
            <button onclick="window.print()" class="btn-floating-print" style="background:#0284c7; color:#ffffff; border:none; padding:12px 22px; border-radius:8px; font-weight:800; font-size:14px; cursor:pointer; box-shadow:0 4px 12px rgba(2,132,199,0.35); display:flex; align-items:center; gap:8px;">
                🖨️ Guardar como PDF / Imprimir
            </button>
            <button onclick="window.close()" style="background:#475569; color:#ffffff; border:none; padding:12px 18px; border-radius:8px; font-weight:700; font-size:13px; cursor:pointer;">
                ✕ Cerrar
            </button>
        </div>
        <style>@media print { .no-print { display: none !important; } }</style>
        '''
        html_content = html_content.replace("<body>", f"<body>\n{floating_toolbar}")

    return HTMLResponse(content=html_content)

@app.get("/api/documents/anamnesis-html")
def api_get_anamnesis_html():
    """
    Sirve el documento oficial de Anamnesis Clínico-Nutricional y Deportiva ANyD en HTML imprimible.
    """
    doc_path = r"G:\Mi unidad\1.- ANyD\1.- Deportistas\1.- Documentos\ANyD_Anamnesis_Clinico_Deportiva_Oficial.html"
    if not os.path.exists(doc_path):
        doc_path = os.path.join(BASE_DIR, "templates", "anamnesis.html")
    if not os.path.exists(doc_path):
        raise HTTPException(status_code=404, detail="Plantilla de anamnesis no encontrada")
    with open(doc_path, "r", encoding="utf-8") as f:
        return HTMLResponse(content=f.read())

@app.get("/api/documents/anamnesis-pdf")
def api_get_anamnesis_pdf():
    """
    Descarga el documento oficial de Anamnesis Clínico-Nutricional y Deportiva ANyD en PDF vectorial.
    """
    pdf_path = r"G:\Mi unidad\1.- ANyD\1.- Deportistas\1.- Documentos\ANyD_Anamnesis_Clinico_Deportiva_Oficial.pdf"
    if not os.path.exists(pdf_path):
        raise HTTPException(status_code=404, detail="PDF de anamnesis no encontrado")
    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": "inline; filename=ANyD_Anamnesis_Clinico_Deportiva_Oficial.pdf"}
    )


@app.get("/api/diet/athlete-auto-parameters")
def api_get_athlete_auto_parameters(name: str):
    """
    Devuelve los parámetros de bioimpedancia Tanita MC-580 y los archivos de entrenamiento
    detectados en Google Drive para el deportista seleccionado.
    """
    athlete_data = dossier_pdf_generator.extract_tanita_body_composition(name)
    folder = dossier_pdf_generator.find_athlete_drive_folder(name)
    training_data = dossier_pdf_generator.extract_athlete_training_schedule(name, folder, athlete_data.get("weight_kg", 75.0))
    return {
        "athlete": athlete_data,
        "training": training_data,
        "drive_folder": folder
    }


# ==========================================
# RUTAS DE LA ESTACIÓN CLÍNICA & DEPORTIVA (CONSULTA 360°)
# ==========================================

@app.get("/consulta", response_class=HTMLResponse)
@app.get("/clinica", response_class=HTMLResponse)
def page_clinica_workstation(request: Request, client_id: Optional[int] = None):
    """
    Estación Clínica Integral: Historia Clínica SOAP, Tanita MC-580,
    Cunningham, Dietowin 2.0 y Analíticas de Sangre.
    """
    return templates.TemplateResponse(request=request, name="consulta.html", context={"initial_client_id": client_id})

@app.get("/api/clinica/athletes")
def api_clinica_athletes(q: str = "", limit: int = 50):
    athletes = clinical_manager.search_athletes(query=q, limit=limit)
    return {"athletes": athletes}

@app.get("/api/clinica/today-appointments")
def api_clinica_today():
    today_list = clinical_manager.get_today_scheduled_athletes()
    return {"today": today_list}

@app.get("/api/clinica/athlete/{client_id}")
def api_clinica_athlete_360(client_id: int):
    data = clinical_manager.get_athlete_360(client_id)
    if not data or not data.get("client"):
        raise HTTPException(status_code=404, detail="Deportista no encontrado")
    return data

@app.post("/api/clinica/athlete/{client_id}/profile")
async def api_save_athlete_profile(client_id: int, request: Request):
    payload = await request.json()
    clinical_manager.save_athlete_profile(client_id, payload)
    return {"success": True, "message": "Ficha y perfil clínico guardados correctamente"}

@app.post("/api/clinica/athlete/{client_id}/soap")
async def api_save_soap_note(client_id: int, request: Request):
    payload = await request.json()
    note_id = clinical_manager.save_soap_note(client_id, payload)
    return {"success": True, "note_id": note_id, "message": "Consulta SOAP registrada correctamente"}

@app.post("/api/clinica/athlete/{client_id}/tanita")
async def api_save_tanita(client_id: int, request: Request):
    payload = await request.json()
    client_name = payload.get("client_name") or f"Atleta {client_id}"
    m_id = clinical_manager.save_manual_tanita(client_id, client_name, payload)
    return {"success": True, "measurement_id": m_id, "message": "Medición de bioimpedancia registrada"}

@app.post("/api/clinica/athlete/{client_id}/lab-test")
async def api_save_lab_test(client_id: int, request: Request):
    payload = await request.json()
    test_id = clinical_manager.save_lab_test(client_id, payload)
    return {"success": True, "test_id": test_id, "message": "Analítica sanguínea registrada correctamente"}





# ==========================================
# DIETOWIN NEXT — BLOQUE A: CONSULTA + ANTROPOMETRÍA + EVOLUTIVO
# ==========================================
import consultation_manager

@app.get("/evolutivo", response_class=HTMLResponse)
@app.get("/consulta-evolutiva", response_class=HTMLResponse)
def page_evolutivo(request: Request, client_id: Optional[int] = None):
    """Ficha de consulta (Tanita + antropometría) e informe evolutivo."""
    return templates.TemplateResponse(request=request, name="evolutivo.html", context={"initial_client_id": client_id})

@app.get("/evolutivo/informe/{client_id}", response_class=HTMLResponse)
def page_evolutivo_informe(request: Request, client_id: int):
    """Informe evolutivo imprimible (A4) — Ctrl+P / Guardar como PDF."""
    if not consultation_manager.get_patient(client_id):
        raise HTTPException(status_code=404, detail="Paciente no encontrado")
    return templates.TemplateResponse(request=request, name="informe_evolutivo.html", context={"client_id": client_id})

@app.get("/api/evolutivo/{client_id}")
def api_evolutivo(client_id: int):
    data = consultation_manager.get_evolution(client_id)
    if not data:
        raise HTTPException(status_code=404, detail="Paciente no encontrado")
    return data

@app.post("/api/evolutivo/{client_id}/consulta")
async def api_evolutivo_crear_consulta(client_id: int, request: Request):
    payload = await request.json()
    try:
        return consultation_manager.save_consultation(client_id, payload)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.put("/api/evolutivo/{client_id}/consulta/{consultation_id}")
async def api_evolutivo_editar_consulta(client_id: int, consultation_id: int, request: Request):
    payload = await request.json()
    try:
        return consultation_manager.save_consultation(client_id, payload, consultation_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/api/evolutivo/{client_id}/consulta/{consultation_id}")
def api_evolutivo_borrar_consulta(client_id: int, consultation_id: int):
    if not consultation_manager.delete_consultation(client_id, consultation_id):
        raise HTTPException(status_code=404, detail="Consulta no encontrada")
    return {"success": True}

@app.post("/api/evolutivo/{client_id}/datos-basicos")
async def api_evolutivo_datos_basicos(client_id: int, request: Request):
    payload = await request.json()
    consultation_manager.update_patient_basics(client_id, payload)
    return {"success": True, "patient": consultation_manager.get_patient(client_id)}
