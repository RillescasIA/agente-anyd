"""Reglas de negocio compartidas para estados y caducidad de bonos ANyD."""
from datetime import date, datetime, timedelta
import re
from typing import Iterable, Optional, Tuple


SIX_MONTHS_DAYS = 183  # ~6 meses calendario


def parse_any_date(val) -> Optional[date]:
    """Parsea fechas ISO (YYYY-MM-DD) o ES (DD/MM/YYYY) a datetime.date."""
    if not val:
        return None
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            return None
    m_es = re.search(r"(\d{1,2})[\/\-\.](\d{1,2})[\/\-\.](\d{2,4})", s)
    if m_es:
        try:
            y = int(m_es.group(3))
            if y < 100:
                y += 2000
            return date(y, int(m_es.group(2)), int(m_es.group(1)))
        except ValueError:
            return None
    return None


def compute_last_activity(
    purchase_date: Optional[str],
    consultation_dates: Iterable[Optional[str]],
    today_dt: Optional[date] = None,
) -> Tuple[Optional[date], bool]:
    """
    Devuelve (ultima_fecha, tiene_consultas_pasadas).
    Usa la fecha de la última consulta realizada (<= hoy); si no hay ninguna, usa purchase_date.
    """
    ref_today = today_dt or date.today()
    past_dates = []
    for raw in consultation_dates:
        d = parse_any_date(raw)
        if d and d <= ref_today:
            past_dates.append(d)
    if past_dates:
        return max(past_dates), True
    return parse_any_date(purchase_date), False


def evaluate_bono_state(
    db_status: str,
    used_sessions: int,
    total_sessions: int,
    purchase_date: Optional[str],
    consultation_dates: Iterable[Optional[str]],
    grace_until: Optional[str] = None,
    today_dt: Optional[date] = None,
) -> dict:
    """
    Clasifica un bono en uno de los estados operativos:
      - 'completado': Agotado (sin consultas restantes o status Completado)
      - 'caducado': Validado como Caducado
      - 'por_caducar': > 6 meses desde última consulta (requiere validación manual)
      - 'ultima': Activo con 1 consulta restante
      - 'nuevo': Activo sin estrenar (0 usadas)
      - 'en_curso': Activo con consultas disponibles
    """
    ref_today = today_dt or date.today()
    st_norm = (db_status or "Activo").strip().lower()
    rem = max(0, int(total_sessions or 0) - int(used_sessions or 0))
    last_dt, has_consult = compute_last_activity(purchase_date, consultation_dates, ref_today)
    days_since = (ref_today - last_dt).days if last_dt else 0
    grace_dt = parse_any_date(grace_until)
    grace_active = bool(grace_dt and grace_dt >= ref_today)

    if st_norm == "caducado":
        computed = "caducado"
    elif rem == 0 or st_norm in ("completado", "agotado"):
        computed = "completado"
    elif last_dt and days_since >= SIX_MONTHS_DAYS and not grace_active:
        computed = "por_caducar"
    elif rem == 1:
        computed = "ultima"
    elif int(used_sessions or 0) == 0:
        computed = "nuevo"
    else:
        computed = "en_curso"

    return {
        "computed_state": computed,
        "last_activity_date": last_dt.isoformat() if last_dt else "",
        "last_activity_display": last_dt.strftime("%d/%m/%Y") if last_dt else "--",
        "has_consultations": has_consult,
        "days_since_last": max(0, days_since),
        "needs_expiry_validation": computed == "por_caducar",
    }
