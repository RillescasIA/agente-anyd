"""CLI ligero de solo lectura para Copiloto IA y Analítica."""

import sqlite3
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = ROOT_DIR / "anyd_booking.db"


def main() -> int:
    today = datetime.now().strftime("%Y-%m-%d")
    with sqlite3.connect(DB_PATH) as conn:
        today_n = conn.execute(
            "SELECT COUNT(*) FROM appointments WHERE appointment_date=? AND status!='Cancelada'",
            (today,),
        ).fetchone()[0]
        low_bonos = conn.execute(
            "SELECT COUNT(*) FROM bonos WHERE status='Activo' AND (total_sessions - used_sessions) <= 1"
        ).fetchone()[0]
        clients_n = conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
    print(f"Resumen {today} -> Citas hoy: {today_n} | Bonos alerta (<=1): {low_bonos} | Deportistas: {clients_n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
