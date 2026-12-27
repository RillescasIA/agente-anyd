import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from email.utils import formataddr, formatdate, make_msgid
from email.header import Header
from datetime import datetime, timedelta, timezone
try:
    from zoneinfo import ZoneInfo
    _MADRID_TZ = ZoneInfo("Europe/Madrid")
except Exception:
    _MADRID_TZ = None
import os
import json
import html as _html

CONFIG_FILE = os.environ.get("CONFIG_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"))

DEFAULT_CONFIG = {
    "smtp_server": "smtp.gmail.com",
    "smtp_port": 587,
    "smtp_user": "",
    "smtp_password": "",
    "sender_email": "info@anyd.es",
    "sender_name": "Román Illescas - ANyD Nutricionistas",
    "clinic_name": "ANyD Nutricionistas",
    "website_url": "https://anyd.es",
    "booking_url": "https://agente.anyd.es/reservar",
    "enable_live_email": False
}

def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if not os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_CONFIG, f, indent=4, ensure_ascii=False)
        except Exception:
            pass
    else:
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass

    if os.environ.get("SMTP_SERVER"):
        cfg["smtp_server"] = os.environ["SMTP_SERVER"].strip()
    if os.environ.get("SMTP_PORT"):
        try:
            cfg["smtp_port"] = int(os.environ["SMTP_PORT"])
        except Exception:
            pass
    if os.environ.get("SMTP_USER"):
        cfg["smtp_user"] = os.environ["SMTP_USER"].strip()
    if os.environ.get("SMTP_PASSWORD"):
        cfg["smtp_password"] = os.environ["SMTP_PASSWORD"]
    if os.environ.get("SENDER_EMAIL"):
        cfg["sender_email"] = os.environ["SENDER_EMAIL"].strip()
    if os.environ.get("ENABLE_LIVE_EMAIL"):
        cfg["enable_live_email"] = os.environ["ENABLE_LIVE_EMAIL"].strip().lower() in ("1", "true", "yes", "on")
    return cfg

def send_email(to_email, subject, html_body, force_live=False, ics_content=None):
    cfg = load_config()

    if (not force_live and not cfg.get("enable_live_email")) or not cfg.get("smtp_user"):
        print(f"\n[EMAIL SIMULADO -> {to_email}] Asunto: {subject}")
        print("Para activar envíos reales, configura tus credenciales SMTP en config.json y pon 'enable_live_email': true.\n")
        return True

    try:
        sender_addr = (cfg.get("sender_email") or cfg.get("smtp_user") or "info@anyd.es").strip()
        sender_name = (cfg.get("sender_name") or "ANyD Nutricionistas").strip()
        msg = MIMEMultipart("mixed")
        msg["Subject"] = str(Header(subject, "utf-8"))
        msg["From"] = formataddr((str(Header(sender_name, "utf-8")), sender_addr))
        msg["To"] = to_email
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain="anyd.es")
        msg["Reply-To"] = sender_addr

        import re as _re
        plain_text = _re.sub(r"<[^>]+>", " ", html_body)
        plain_text = _re.sub(r"[ \t]+", " ", plain_text).strip()
        alt = MIMEMultipart("alternative")
        alt.attach(MIMEText(plain_text, "plain", "utf-8"))
        alt.attach(MIMEText(html_body, "html", "utf-8"))
        msg.attach(alt)

        if ics_content:
            part_ics = MIMEBase("text", "calendar", method="REQUEST", name="invite.ics")
            part_ics.set_payload(ics_content.encode("utf-8"))
            encoders.encode_base64(part_ics)
            part_ics.add_header("Content-Disposition", 'attachment; filename="invite.ics"')
            msg.attach(part_ics)

        port = int(cfg.get("smtp_port", 465))
        server_host = cfg["smtp_server"]
        sender_addr = cfg.get("sender_email") or cfg["smtp_user"]
        if port == 465:
            with smtplib.SMTP_SSL(server_host, port, timeout=15) as server:
                server.login(cfg["smtp_user"], cfg["smtp_password"])
                server.sendmail(sender_addr, [to_email], msg.as_string())
        else:
            with smtplib.SMTP(server_host, port, timeout=15) as server:
                server.starttls()
                server.login(cfg["smtp_user"], cfg["smtp_password"])
                server.sendmail(sender_addr, [to_email], msg.as_string())

        print(f"[EMAIL ENVIADO] A: {to_email} | Asunto: {subject}")
        return True
    except Exception as e:
        print(f"[ERROR ENVIANDO EMAIL] A: {to_email} | Error: {e}")
        return False


def _email_social_footer() -> str:
    """Pie común para emails ANyD con iconos discretos y enlaces oficiales de Instagram, Facebook y WhatsApp."""
    img_css = "width:12px;height:12px;max-width:12px;max-height:12px;display:inline-block;vertical-align:middle;margin-right:4px;border:0;"
    btn_css = "display:inline-block;color:#FFFFFF;text-decoration:none;font-size:11px;line-height:1.2;font-weight:600;padding:4px 9px;border-radius:999px;"
    return f"""
    <div style="margin-top: 16px; padding-top: 12px; border-top: 1px solid #E2E8F0; text-align: center;">
        <div style="font-size: 11px; color: #64748B; margin-bottom: 8px;">Síguenos o contáctanos directamente</div>
        <table role="presentation" align="center" cellspacing="0" cellpadding="0" border="0" style="margin: 0 auto;">
            <tr>
                <td style="padding: 0 4px;">
                    <a href="https://www.instagram.com/anyd.nutricionistas/" target="_blank" style="{btn_css}background-color:#E1306C;">
                        <img src="https://cdn-icons-png.flaticon.com/24/174/174855.png" width="12" height="12" alt="" style="{img_css}">Instagram
                    </a>
                </td>
                <td style="padding: 0 4px;">
                    <a href="https://www.facebook.com/anydpage/" target="_blank" style="{btn_css}background-color:#1877F2;">
                        <img src="https://cdn-icons-png.flaticon.com/24/733/733547.png" width="12" height="12" alt="" style="{img_css}">Facebook
                    </a>
                </td>
                <td style="padding: 0 4px;">
                    <a href="https://wa.me/34625541513" target="_blank" style="{btn_css}background-color:#25D366;">
                        <img src="https://cdn-icons-png.flaticon.com/24/733/733585.png" width="12" height="12" alt="" style="{img_css}">WhatsApp
                    </a>
                </td>
            </tr>
        </table>
        <div style="margin-top: 10px; font-size: 10.5px; line-height: 1.45; color: #94A3B8;">
            <strong>Protección de Datos (RGPD / LOPDGDD):</strong> Responsable: Román Illescas Quiroga · ANyD Nutricionistas (Col. MAD00274). Finalidad: gestión de citas y asistencia nutricional. Derechos de acceso, rectificación, supresión y demás derechos en <a href="mailto:info@anyd.es" style="color:#64748B;">info@anyd.es</a>. Más info en <a href="https://anyd.es/politica-de-privacidad/" target="_blank" style="color:#64748B;">anyd.es/politica-de-privacidad</a>.
        </div>
    </div>
    """


def _format_spanish_appt_parts(appointment_date: str, appointment_time: str, duration_minutes: int):
    dias = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    dur = int(duration_minutes or 30)
    raw_time = str(appointment_time or "10:00").strip()
    time_hhmm = raw_time[:5] if len(raw_time) >= 5 else raw_time
    try:
        dt_start = datetime.strptime(f"{str(appointment_date).strip()[:10]} {time_hhmm}", "%Y-%m-%d %H:%M")
        dt_end = dt_start + timedelta(minutes=dur)
        fecha_larga = f"{dias[dt_start.weekday()]}, {dt_start.day} de {meses[dt_start.month - 1]} de {dt_start.year}"
        horario_str = f"{dt_start.strftime('%H:%M')} – {dt_end.strftime('%H:%M')} ({dur} min)"
        return fecha_larga, horario_str, f"{fecha_larga} · {horario_str}"
    except Exception:
        fecha_larga = str(appointment_date or "").strip()
        horario_str = f"{time_hhmm} ({dur} min)" if time_hhmm else f"{dur} min"
        return fecha_larga, horario_str, f"{fecha_larga} · {horario_str}"


def _format_spanish_appt_date(appointment_date: str, appointment_time: str, duration_minutes: int) -> str:
    return _format_spanish_appt_parts(appointment_date, appointment_time, duration_minutes)[2]


def _format_booked_at_es(booked_at=None) -> str:
    dt = None
    raw = str(booked_at or "").strip()
    if raw:
        norm = raw.replace("T", " ").replace("Z", "")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(norm[:19] if "%S" in fmt else norm[:16] if "%M" in fmt else norm[:10], fmt)
                dt = dt.replace(tzinfo=timezone.utc)
                break
            except Exception:
                continue
    if dt is None:
        dt_local = datetime.now().astimezone()
    else:
        try:
            dt_local = dt.astimezone(_MADRID_TZ) if _MADRID_TZ is not None else dt.astimezone()
        except Exception:
            dt_local = dt.astimezone()
    return dt_local.strftime("%d/%m/%Y a las %H:%M")


def build_invite_ics(appt_id, client_name, appointment_date, appointment_time, duration_minutes=30, service="Anyd Nutrición Deportiva", modality="Presencial"):
    raw_time = str(appointment_time or "10:00").strip()
    time_hhmm = raw_time[:5] if len(raw_time) >= 5 else raw_time
    try:
        dt_start = datetime.strptime(f"{str(appointment_date).strip()[:10]} {time_hhmm}", "%Y-%m-%d %H:%M")
    except Exception:
        dt_start = datetime.now()
    dt_end = dt_start + timedelta(minutes=int(duration_minutes or 30))
    location = "Online (Videollamada)" if "online" in str(modality or "").lower() else "Calle Industrias 39, Alcorcón"
    uid = f"anyd-appt-{appt_id}-{dt_start.strftime('%Y%m%d%H%M')}@anyd.es"
    now_str = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return "\r\n".join([
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ANyD Nutricionistas//Agenda//ES",
        "METHOD:REQUEST",
        "BEGIN:VTIMEZONE",
        "TZID:Europe/Madrid",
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
        "END:VTIMEZONE",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{now_str}",
        f"DTSTART;TZID=Europe/Madrid:{dt_start.strftime('%Y%m%dT%H%M%S')}",
        f"DTEND;TZID=Europe/Madrid:{dt_end.strftime('%Y%m%dT%H%M%S')}",
        "ORGANIZER;CN=ANyD Nutricionistas:mailto:info@anyd.es",
        f"SUMMARY:{service} - ANyD Nutricionistas",
        f"DESCRIPTION:Cita de {service} para {client_name}. Horario: {dt_start.strftime('%H:%M')} - {dt_end.strftime('%H:%M')}. Contacto: anyd.es / +34625541513",
        f"LOCATION:{location}",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ])


def send_appointment_reservio_style_email(
    to_email: str,
    client_name: str,
    appointment_date: str,
    appointment_time: str,
    duration_minutes: int = 30,
    service: str = "Anyd Nutrición Deportiva",
    modality: str = "Presencial",
    action: str = "confirm",
    appt_id: int = 0,
    force_live: bool = True,
    booked_at: str = "",
):
    fecha_larga, horario_str, _ = _format_spanish_appt_parts(appointment_date, appointment_time, duration_minutes)
    booked_at_txt = _format_booked_at_es(booked_at)
    title_map = {
        "confirm": "Cita confirmada",
        "reschedule": "Cita modificada",
        "cancel": "Cita cancelada",
    }
    heading = title_map.get(action, "Cita confirmada")
    subject = f"{heading}: {service} · {fecha_larga} ({horario_str}) - ANyD Nutricionistas"
    safe_service = _html.escape(str(service or "Anyd Nutrición Deportiva"))
    loc_line = "Consulta Online" if "online" in str(modality or "").lower() else "Calle Industrias 39<br>Alcorcón"
    body = f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; max-width: 560px; margin: 0 auto; border: 1px solid #CBD5E1; background: #FFFFFF; color: #0F172A;">
        <div style="padding: 18px 24px; border-bottom: 1px solid #E2E8F0; text-align: center;">
            <h2 style="margin: 0; font-size: 20px; font-weight: 600; color: #0F172A;">{heading}</h2>
        </div>
        <div style="padding: 24px; font-size: 14px; line-height: 1.6; color: #1E293B;">
            <div style="margin-bottom: 16px;">
                <div style="font-weight: 700; color: #0F172A;">Servicio</div>
                <div>{safe_service}</div>
            </div>
            <div style="margin-bottom: 16px;">
                <div style="font-weight: 700; color: #0F172A;">Fecha de la cita</div>
                <div>{fecha_larga}</div>
            </div>
            <div style="margin-bottom: 16px;">
                <div style="font-weight: 700; color: #0F172A;">Horario</div>
                <div style="font-size: 16px; font-weight: 700; color: #0369A1;">{horario_str}</div>
            </div>
            <div style="margin-bottom: 16px;">
                <div style="font-weight: 700; color: #0F172A;">Reserva registrada el</div>
                <div>{booked_at_txt}</div>
            </div>
            <div style="margin-bottom: 8px;">
                <div style="font-weight: 700; color: #0F172A;">Contacto</div>
                <div><a href="https://anyd.es" style="color: #0369A1;">anyd.es</a></div>
                <div>{loc_line}</div>
                <div><a href="tel:+34625541513" style="color: #0369A1;">+34625541513</a></div>
            </div>
        </div>
        <div style="padding: 14px 24px; border-top: 1px solid #E2E8F0; font-size: 12px; color: #64748B; text-align: center;">
            ANyD Nutricionistas · Román Illescas Quiroga (Col. MAD00274)
            {_email_social_footer()}
        </div>
    </div>
    """
    ics = None if action == "cancel" else build_invite_ics(
        appt_id, client_name, appointment_date, appointment_time, duration_minutes, service, modality
    )
    return send_email(to_email, subject, body, force_live=force_live, ics_content=ics)

def send_purchase_confirmation(to_email, client_name, order_id, tipo_bono, sessions_count):
    cfg = load_config()
    booking_link = cfg.get("booking_url", "https://anyd.es/reservar")
    
    safe_name = _html.escape(str(client_name or ""))
    safe_order = _html.escape(str(order_id or ""))
    safe_tipo = _html.escape(str(tipo_bono or ""))
    subject = f"¡Confirmación de tu bono {tipo_bono}! - ANyD Nutricionistas"
    body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px; color: #2C3E50; border: 1px solid #EAEAEA; border-radius: 8px;">
        <h2 style="color: #1A5276; text-align: center;">¡Bienvenido a ANyD Nutricionistas!</h2>
        <p>Hola <strong>{safe_name}</strong>,</p>
        <p>Hemos confirmado la compra de tu bono correctamente:</p>
        <div style="background-color: #F8F9F9; padding: 15px; border-radius: 6px; margin: 20px 0;">
            <p style="margin: 5px 0;"><strong>Nº de Pedido:</strong> #{safe_order}</p>
            <p style="margin: 5px 0;"><strong>Bono adquirido:</strong> {safe_tipo}</p>
            <p style="margin: 5px 0;"><strong>Sesiones incluidas:</strong> {sessions_count} consultas</p>
        </div>
        <p>Ya puedes agendar tu primera consulta directamente a través de nuestro portal de reservas:</p>
        <div style="text-align: center; margin: 30px 0;">
            <a href="{booking_link}" style="background-color: #27AE60; color: white; padding: 12px 25px; text-decoration: none; border-radius: 5px; font-weight: bold; font-size: 16px;">Agendar mi Cita</a>
        </div>
        <p style="font-size: 14px; color: #7F8C8D;">Si tienes cualquier duda con tu planificación deportiva o clínica, puedes responder a este correo.</p>
        <hr style="border: none; border-top: 1px solid #EAEAEA; margin: 25px 0;">
        <p style="font-size: 12px; color: #BDC3C7; text-align: center;">Román Illescas Quiroga - Col. MAD00274 | ANyD Nutricionistas</p>
        {_email_social_footer()}
    </div>
    """
    return send_email(to_email, subject, body)

def send_booking_confirmation(to_email, client_name, appointment_date, appointment_time, modality="Presencial", remaining_sessions=None, duration_minutes=30, booked_at=""):
    fecha_larga, horario_str, _ = _format_spanish_appt_parts(appointment_date, appointment_time, duration_minutes)
    booked_at_txt = _format_booked_at_es(booked_at)
    safe_name = _html.escape(str(client_name or ""))
    safe_mod = _html.escape(str(modality or "Presencial"))
    subject = f"Cita Confirmada ({duration_minutes} min): {fecha_larga} · {horario_str} - ANyD Nutricionistas"
    body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px; color: #2C3E50; border: 1px solid #EAEAEA; border-radius: 8px;">
        <h2 style="color: #1A5276; text-align: center;">Cita Confirmada</h2>
        <p>Hola <strong>{safe_name}</strong>,</p>
        <p>Tu consulta de nutrición ha quedado agendada con éxito:</p>
        <div style="background-color: #EBF5FB; padding: 15px; border-radius: 6px; margin: 20px 0; border-left: 4px solid #2980B9;">
            <p style="margin: 5px 0;"><strong>Fecha de la cita:</strong> {fecha_larga}</p>
            <p style="margin: 5px 0;"><strong>Horario:</strong> <strong>{horario_str}</strong></p>
            <p style="margin: 5px 0;"><strong>Reserva registrada el:</strong> {booked_at_txt}</p>
            <p style="margin: 5px 0;"><strong>Modalidad:</strong> {safe_mod}</p>
            {f'<p style="margin: 5px 0;"><strong>Sesiones restantes tras la cita:</strong> {remaining_sessions}</p>' if remaining_sessions is not None else ''}
        </div>
        <p>Te enviaremos un recordatorio <strong>2 días antes</strong> de la cita con las instrucciones previas (recuerda evitar entrenamientos extenuantes o comidas copiosas justo antes de la bioimpedancia si es presencial).</p>
        <hr style="border: none; border-top: 1px solid #EAEAEA; margin: 25px 0;">
        <p style="font-size: 12px; color: #BDC3C7; text-align: center;">Román Illescas Quiroga | ANyD Nutricionistas</p>
        {_email_social_footer()}
    </div>
    """
    return send_email(to_email, subject, body)

def send_reminder_48h(to_email, client_name, appointment_date, appointment_time, modality="Presencial"):
    """
    Envía el recordatorio automático 2 días antes de la consulta (Reemplazo exacto de Reservio).
    """
    safe_name = _html.escape(str(client_name or ""))
    safe_mod = _html.escape(str(modality or "Presencial"))
    subject = f"Recordatorio: Tu consulta en ANyD es en 2 días ({appointment_date})"
    body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px; color: #2C3E50; border: 1px solid #EAEAEA; border-radius: 8px;">
        <h2 style="color: #E67E22; text-align: center;">Recordatorio de Consulta (en 48h)</h2>
        <p>Hola <strong>{safe_name}</strong>,</p>
        <p>Te recordamos que tienes tu próxima consulta nutricional programada para:</p>
        <div style="background-color: #FEF9E7; padding: 15px; border-radius: 6px; margin: 20px 0; border-left: 4px solid #F39C12;">
            <p style="margin: 5px 0;"><strong>📅 Fecha:</strong> {_html.escape(str(appointment_date or ''))}</p>
            <p style="margin: 5px 0;"><strong>⏰ Hora:</strong> {_html.escape(str(appointment_time or ''))}</p>
            <p style="margin: 5px 0;"><strong>📍 Modalidad:</strong> {safe_mod}</p>
        </div>
        <div style="background-color: #F8F9F9; padding: 12px; border-radius: 6px; font-size: 13px;">
            <strong>Recomendaciones para la consulta:</strong>
            <ul>
                <li>Si es presencial para medición antropométrica / Tanita: acudir en ayunas de 2-3h o habiendo hecho una digestión ligera, y bien hidratado.</li>
                <li>Si necesitas modificar o reprogramar tu cita, por favor avísanos con la mayor antelación posible respondiendo a este mensaje.</li>
            </ul>
        </div>
        <hr style="border: none; border-top: 1px solid #EAEAEA; margin: 25px 0;">
        <p style="font-size: 12px; color: #BDC3C7; text-align: center;">Román Illescas Quiroga - Col. MAD00274 | ANyD Nutricionistas</p>
        {_email_social_footer()}
    </div>
    """
    return send_email(to_email, subject, body)
