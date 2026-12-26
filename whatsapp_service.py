import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

CONFIG_FILE = os.environ.get(
    "CONFIG_FILE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"),
)
GRAPH_API_VERSION = "v21.0"


def load_whatsapp_config() -> Dict[str, Any]:
    defaults = {
        "whatsapp_enabled": False,
        "whatsapp_phone_number_id": "",
        "whatsapp_access_token": "",
        "whatsapp_template_name": "confirmacion_cita_anyd",
        "whatsapp_template_lang": "es",
        "whatsapp_official_phone": "34625541513",
        "whatsapp_test_phone": "34616976729",
    }
    cfg = dict(defaults)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    for k, v in defaults.items():
        cfg.setdefault(k, v)

    if os.environ.get("WHATSAPP_ENABLED"):
        cfg["whatsapp_enabled"] = os.environ["WHATSAPP_ENABLED"].strip().lower() in ("1", "true", "yes", "on")
    if os.environ.get("WHATSAPP_PHONE_NUMBER_ID"):
        cfg["whatsapp_phone_number_id"] = os.environ["WHATSAPP_PHONE_NUMBER_ID"].strip()
    if os.environ.get("WHATSAPP_ACCESS_TOKEN"):
        cfg["whatsapp_access_token"] = os.environ["WHATSAPP_ACCESS_TOKEN"].strip()
    if os.environ.get("WHATSAPP_TEMPLATE_NAME"):
        cfg["whatsapp_template_name"] = os.environ["WHATSAPP_TEMPLATE_NAME"].strip()
    if os.environ.get("WHATSAPP_TEMPLATE_LANG"):
        cfg["whatsapp_template_lang"] = os.environ["WHATSAPP_TEMPLATE_LANG"].strip()
    if os.environ.get("WHATSAPP_OFFICIAL_PHONE"):
        cfg["whatsapp_official_phone"] = normalize_es_phone(os.environ["WHATSAPP_OFFICIAL_PHONE"])
    if os.environ.get("WHATSAPP_TEST_PHONE"):
        cfg["whatsapp_test_phone"] = normalize_es_phone(os.environ["WHATSAPP_TEST_PHONE"])
    return cfg


def save_whatsapp_config(updates: Dict[str, Any]) -> Dict[str, Any]:
    cfg = {}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
    for k in (
        "whatsapp_enabled",
        "whatsapp_phone_number_id",
        "whatsapp_access_token",
        "whatsapp_template_name",
        "whatsapp_template_lang",
        "whatsapp_official_phone",
        "whatsapp_test_phone",
    ):
        if k in updates and updates[k] is not None:
            if k in ("whatsapp_official_phone", "whatsapp_test_phone"):
                cfg[k] = normalize_es_phone(str(updates[k]))
            else:
                cfg[k] = updates[k]
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=4, ensure_ascii=False)
    return load_whatsapp_config()


def is_whatsapp_configured(cfg: Optional[Dict[str, Any]] = None) -> bool:
    c = cfg or load_whatsapp_config()
    return bool(
        c.get("whatsapp_enabled")
        and str(c.get("whatsapp_phone_number_id") or "").strip()
        and str(c.get("whatsapp_access_token") or "").strip()
    )


def normalize_es_phone(raw_phone: str) -> str:
    """Devuelve dígitos internacionales sin '+' (ej: 34616876756)."""
    digits = re.sub(r"\D", "", str(raw_phone or ""))
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 9 and digits[0] in ("6", "7", "8", "9"):
        digits = "34" + digits
    return digits


def format_spanish_appt_date(appointment_date: str, appointment_time: str, duration_minutes: int) -> str:
    dias = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
    meses = [
        "enero", "febrero", "marzo", "abril", "mayo", "junio",
        "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
    ]
    dur = int(duration_minutes or 30)
    raw_time = str(appointment_time or "10:00").strip()
    time_hhmm = raw_time[:5] if len(raw_time) >= 5 else raw_time
    try:
        dt_start = datetime.strptime(f"{str(appointment_date).strip()[:10]} {time_hhmm}", "%Y-%m-%d %H:%M")
        dt_end = dt_start + timedelta(minutes=dur)
        return (
            f"{dias[dt_start.weekday()]}, {dt_start.day} de {meses[dt_start.month - 1]} "
            f"de {dt_start.year} · {dt_start.strftime('%H:%M')} – {dt_end.strftime('%H:%M')} ({dur} min)"
        )
    except Exception:
        return f"{appointment_date} {time_hhmm} ({dur} min)"


def verify_whatsapp_connection() -> Dict[str, Any]:
    cfg = load_whatsapp_config()
    phone_id = str(cfg.get("whatsapp_phone_number_id") or "").strip()
    access_token = str(cfg.get("whatsapp_access_token") or "").strip()
    official_phone = str(cfg.get("whatsapp_official_phone") or "34625541513").strip()
    test_phone = str(cfg.get("whatsapp_test_phone") or "34616976729").strip()
    if not phone_id or not access_token:
        return {
            "success": False,
            "configured": False,
            "official_phone": official_phone,
            "test_phone": test_phone,
            "message": "Falta Phone Number ID o Access Token de Meta.",
        }
    url = (
        f"https://graph.facebook.com/{GRAPH_API_VERSION}/{phone_id}"
        "?fields=display_phone_number,verified_name,quality_rating"
    )
    req = urllib.request.Request(
        url,
        method="GET",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw else {}
            display_num = data.get("display_phone_number") or ""
            verified_name = data.get("verified_name") or ""
            quality = data.get("quality_rating") or ""
            return {
                "success": True,
                "configured": True,
                "official_phone": official_phone,
                "test_phone": test_phone,
                "display_phone_number": display_num,
                "verified_name": verified_name,
                "quality_rating": quality,
                "message": f"Conectado a Meta Cloud API ({display_num or phone_id} · {verified_name or 'OK'} · calidad {quality or 'N/A'}).",
            }
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        try:
            err_json = json.loads(err_body)
            err_msg = err_json.get("error", {}).get("message") or err_body
        except Exception:
            err_msg = err_body or str(e)
        return {
            "success": False,
            "configured": True,
            "official_phone": official_phone,
            "test_phone": test_phone,
            "message": f"Error Meta WhatsApp API (HTTP {e.code}): {err_msg}",
        }
    except Exception as e:
        return {
            "success": False,
            "configured": True,
            "official_phone": official_phone,
            "test_phone": test_phone,
            "message": f"Error de conexión con Meta: {e}",
        }


def send_whatsapp_test_message(to_phone: Optional[str] = None, use_hello_world: bool = False) -> Dict[str, Any]:
    cfg = load_whatsapp_config()
    target = normalize_es_phone(to_phone or cfg.get("whatsapp_test_phone") or "34616976729")
    if use_hello_world:
        return send_whatsapp_template(
            to_phone=target,
            template_name="hello_world",
            language_code="en_US",
            body_params=None,
        )
    return send_appointment_notification(
        to_phone=target,
        client_name="Prueba Local ANyD",
        appointment_date="2026-12-26",
        appointment_time="10:00",
        duration_minutes=30,
        service="Anyd Nutrición Deportiva",
        modality="Presencial",
        action="confirm",
    )


def _post_graph_message(phone_number_id: str, access_token: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    url = f"https://graph.facebook.com/{GRAPH_API_VERSION}/{phone_number_id}/messages"
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw else {}
            msg_id = (data.get("messages") or [{}])[0].get("id")
            return {"success": True, "message_id": msg_id, "raw": data}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        try:
            err_json = json.loads(err_body)
            err_msg = err_json.get("error", {}).get("message") or err_body
        except Exception:
            err_msg = err_body or str(e)
        return {"success": False, "error": f"HTTP {e.code}: {err_msg}"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def send_whatsapp_template(
    to_phone: str,
    template_name: str,
    language_code: str = "es",
    body_params: Optional[List[str]] = None,
) -> Dict[str, Any]:
    cfg = load_whatsapp_config()
    if not is_whatsapp_configured(cfg):
        return {
            "success": False,
            "configured": False,
            "message": "WhatsApp Cloud API no configurada (falta Phone Number ID o Access Token).",
        }
    to_digits = normalize_es_phone(to_phone)
    if len(to_digits) < 10:
        return {"success": False, "configured": True, "message": "Teléfono no válido para WhatsApp."}

    components = []
    if body_params:
        components.append({
            "type": "body",
            "parameters": [{"type": "text", "text": str(p)} for p in body_params],
        })

    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_digits,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": language_code or "es"},
            **({"components": components} if components else {}),
        },
    }
    res = _post_graph_message(
        str(cfg["whatsapp_phone_number_id"]).strip(),
        str(cfg["whatsapp_access_token"]).strip(),
        payload,
    )
    if res.get("success"):
        return {
            "success": True,
            "configured": True,
            "message": f"WhatsApp enviado a +{to_digits} (ID: {res.get('message_id') or 'OK'}).",
            "message_id": res.get("message_id"),
        }
    return {
        "success": False,
        "configured": True,
        "message": f"Error Meta WhatsApp API: {res.get('error')}",
    }


def send_appointment_notification(
    to_phone: str,
    client_name: str,
    appointment_date: str,
    appointment_time: str,
    duration_minutes: int = 30,
    service: str = "Anyd Nutrición Deportiva",
    modality: str = "Presencial",
    action: str = "confirm",
) -> Dict[str, Any]:
    cfg = load_whatsapp_config()
    tpl_name = str(cfg.get("whatsapp_template_name") or "confirmacion_cita_anyd").strip()
    tpl_lang = str(cfg.get("whatsapp_template_lang") or "es").strip()
    primer_nombre = str(client_name or "").strip().split()[0] if str(client_name or "").strip() else "Deportista"
    fecha_txt = format_spanish_appt_date(appointment_date, appointment_time, duration_minutes)
    lugar_txt = (
        "Consulta Online (Videollamada)"
        if "online" in str(modality or "").lower() or "online" in str(service or "").lower()
        else "Calle Industrias 39, Alcorcón"
    )
    # Parámetros ordenados para plantilla estándar de utilidad:
    # {{1}} Nombre, {{2}} Fecha y hora, {{3}} Servicio, {{4}} Lugar/Modalidad
    params = [primer_nombre, fecha_txt, service or "Anyd Nutrición", lugar_txt]
    return send_whatsapp_template(
        to_phone=to_phone,
        template_name=tpl_name,
        language_code=tpl_lang,
        body_params=params,
    )
