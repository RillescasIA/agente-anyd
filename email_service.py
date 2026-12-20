import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from email.utils import formataddr, formatdate, make_msgid
from email.header import Header
from datetime import datetime, timedelta
import os
import json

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
    """Pie común para emails ANyD con iconos y enlaces oficiales de Instagram, Facebook y WhatsApp."""
    return """
    <div style="margin-top: 18px; padding-top: 14px; border-top: 1px solid #E2E8F0; text-align: center;">
        <div style="font-size: 11.5px; color: #64748B; margin-bottom: 10px;">Síguenos o contáctanos directamente</div>
        <table role="presentation" align="center" cellspacing="0" cellpadding="0" border="0" style="margin: 0 auto;">
            <tr>
                <td style="padding: 0 5px;">
                    <a href="https://www.instagram.com/anyd.nutricionistas/" target="_blank" style="display: inline-block; background-color: #E1306C; color: #FFFFFF; text-decoration: none; font-size: 12px; font-weight: 600; padding: 6px 11px; border-radius: 999px;">
                        <img src="https://cdn-icons-png.flaticon.com/24/174/174855.png" width="14" height="14" alt="" style="vertical-align: middle; margin-right: 5px; border: 0;">Instagram
                    </a>
                </td>
                <td style="padding: 0 5px;">
                    <a href="https://www.facebook.com/anydpage/" target="_blank" style="display: inline-block; background-color: #1877F2; color: #FFFFFF; text-decoration: none; font-size: 12px; font-weight: 600; padding: 6px 11px; border-radius: 999px;">
                        <img src="https://cdn-icons-png.flaticon.com/24/733/733547.png" width="14" height="14" alt="" style="vertical-align: middle; margin-right: 5px; border: 0;">Facebook
                    </a>
                </td>
                <td style="padding: 0 5px;">
                    <a href="https://wa.me/34625541513" target="_blank" style="display: inline-block; background-color: #25D366; color: #FFFFFF; text-decoration: none; font-size: 12px; font-weight: 600; padding: 6px 11px; border-radius: 999px;">
                        <img src="https://cdn-icons-png.flaticon.com/24/733/733585.png" width="14" height="14" alt="" style="vertical-align: middle; margin-right: 5px; border: 0;">WhatsApp
                    </a>
                </td>
            </tr>
        </table>
    </div>
    """


def _format_spanish_appt_date(appointment_date: str, appointment_time: str, duration_minutes: int) -> str:
    dias = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"]
    meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    try:
        dt_start = datetime.strptime(f"{appointment_date} {appointment_time}", "%Y-%m-%d %H:%M")
        dt_end = dt_start + timedelta(minutes=int(duration_minutes or 30))
        return f"{dias[dt_start.weekday()]}, {dt_start.day}. {meses[dt_start.month - 1]} {dt_start.year}, {dt_start.strftime('%H:%M')} - {dt_end.strftime('%H:%M')}"
    except Exception:
        return f"{appointment_date}, {appointment_time}"


def build_invite_ics(appt_id, client_name, appointment_date, appointment_time, duration_minutes=30, service="Anyd Nutrición Deportiva", modality="Presencial"):
    try:
        dt_start = datetime.strptime(f"{appointment_date} {appointment_time}", "%Y-%m-%d %H:%M")
    except Exception:
        dt_start = datetime.now()
    dt_end = dt_start + timedelta(minutes=int(duration_minutes or 30))
    location = "Online (Videollamada)" if "online" in str(modality or "").lower() else "Calle Industrias 39, Alcorcón"
    uid = f"anyd-appt-{appt_id}-{dt_start.strftime('%Y%m%d%H%M')}@anyd.es"
    now_str = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    return "\r\n".join([
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ANyD Nutricionistas//Agenda//ES",
        "METHOD:REQUEST",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{now_str}",
        f"DTSTART:{dt_start.strftime('%Y%m%dT%H%M%S')}",
        f"DTEND:{dt_end.strftime('%Y%m%dT%H%M%S')}",
        "ORGANIZER;CN=ANyD Nutricionistas:mailto:info@anyd.es",
        f"SUMMARY:{service} - ANyD Nutricionistas",
        f"DESCRIPTION:Cita de {service} para {client_name}. Contacto: anyd.es / +34625541513",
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
):
    fecha_txt = _format_spanish_appt_date(appointment_date, appointment_time, duration_minutes)
    title_map = {
        "confirm": "Cita confirmada",
        "reschedule": "Cita modificada",
        "cancel": "Cita cancelada",
    }
    heading = title_map.get(action, "Cita confirmada")
    subject = f"{heading}: {service} · {fecha_txt} - ANyD Nutricionistas"
    loc_line = "Consulta Online" if "online" in str(modality or "").lower() else "Calle Industrias 39<br>Alcorcón"
    body = f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif; max-width: 560px; margin: 0 auto; border: 1px solid #CBD5E1; background: #FFFFFF; color: #0F172A;">
        <div style="padding: 18px 24px; border-bottom: 1px solid #E2E8F0; text-align: center;">
            <h2 style="margin: 0; font-size: 20px; font-weight: 500; color: #1E293B;">{heading}</h2>
        </div>
        <div style="padding: 24px; font-size: 14px; line-height: 1.6; color: #1E293B;">
            <div style="margin-bottom: 18px;">
                <div style="font-weight: 700; color: #0F172A;">Servicio</div>
                <div>{service}</div>
            </div>
            <div style="margin-bottom: 18px;">
                <div style="font-weight: 700; color: #0F172A;">Fecha</div>
                <div>{fecha_txt}</div>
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
    
    subject = f"¡Confirmación de tu bono {tipo_bono}! - ANyD Nutricionistas"
    body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px; color: #2C3E50; border: 1px solid #EAEAEA; border-radius: 8px;">
        <h2 style="color: #1A5276; text-align: center;">¡Bienvenido a ANyD Nutricionistas!</h2>
        <p>Hola <strong>{client_name}</strong>,</p>
        <p>Hemos confirmado la compra de tu bono correctamente:</p>
        <div style="background-color: #F8F9F9; padding: 15px; border-radius: 6px; margin: 20px 0;">
            <p style="margin: 5px 0;"><strong>Nº de Pedido:</strong> #{order_id}</p>
            <p style="margin: 5px 0;"><strong>Bono adquirido:</strong> {tipo_bono}</p>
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

def send_booking_confirmation(to_email, client_name, appointment_date, appointment_time, modality="Presencial", remaining_sessions=None, duration_minutes=30):
    subject = f"Cita Confirmada ({duration_minutes} min): {appointment_date} a las {appointment_time} - ANyD Nutricionistas"
    body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px; color: #2C3E50; border: 1px solid #EAEAEA; border-radius: 8px;">
        <h2 style="color: #1A5276; text-align: center;">Cita Confirmada</h2>
        <p>Hola <strong>{client_name}</strong>,</p>
        <p>Tu consulta de nutrición ha quedado agendada con éxito:</p>
        <div style="background-color: #EBF5FB; padding: 15px; border-radius: 6px; margin: 20px 0; border-left: 4px solid #2980B9;">
            <p style="margin: 5px 0;"><strong>📅 Fecha:</strong> {appointment_date}</p>
            <p style="margin: 5px 0;"><strong>⏰ Hora:</strong> {appointment_time}</p>
            <p style="margin: 5px 0;"><strong>⏱️ Duración:</strong> {duration_minutes} minutos</p>
            <p style="margin: 5px 0;"><strong>📍 Modalidad:</strong> {modality}</p>
            {f'<p style="margin: 5px 0;"><strong>🎟️ Sesiones restantes tras la cita:</strong> {remaining_sessions}</p>' if remaining_sessions is not None else ''}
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
    subject = f"Recordatorio: Tu consulta en ANyD es en 2 días ({appointment_date})"
    body = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px; color: #2C3E50; border: 1px solid #EAEAEA; border-radius: 8px;">
        <h2 style="color: #E67E22; text-align: center;">Recordatorio de Consulta (en 48h)</h2>
        <p>Hola <strong>{client_name}</strong>,</p>
        <p>Te recordamos que tienes tu próxima consulta nutricional programada para:</p>
        <div style="background-color: #FEF9E7; padding: 15px; border-radius: 6px; margin: 20px 0; border-left: 4px solid #F39C12;">
            <p style="margin: 5px 0;"><strong>📅 Fecha:</strong> {appointment_date}</p>
            <p style="margin: 5px 0;"><strong>⏰ Hora:</strong> {appointment_time}</p>
            <p style="margin: 5px 0;"><strong>📍 Modalidad:</strong> {modality}</p>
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
