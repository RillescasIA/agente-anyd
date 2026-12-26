"""CLI ligero para diagnóstico rápido de Reservas y Agenda."""

import argparse
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = ROOT_DIR / "anyd_booking.db"


def cmd_status() -> int:
    today = datetime.now().strftime("%Y-%m-%d")
    with sqlite3.connect(DB_PATH) as conn:
        total = conn.execute("SELECT COUNT(*) FROM appointments").fetchone()[0]
        today_n = conn.execute(
            "SELECT COUNT(*) FROM appointments WHERE appointment_date=? AND status!='Cancelada'",
            (today,),
        ).fetchone()[0]
        holidays = conn.execute("SELECT COUNT(*) FROM holidays").fetchone()[0]
        schedules = conn.execute("SELECT COUNT(*) FROM booking_schedules").fetchone()[0]
    print(f"Citas: {total} | Hoy ({today}): {today_n} | Festivos: {holidays} | Horarios: {schedules}")
    return 0


def cmd_today() -> int:
    today = datetime.now().strftime("%Y-%m-%d")
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT appointment_date, appointment_time, duration_minutes, client_name, modality, status "
            "FROM appointments WHERE appointment_date IN (?, ?) AND status!='Cancelada' "
            "ORDER BY appointment_date, appointment_time LIMIT 40",
            (today, tomorrow),
        ).fetchall()
    if not rows:
        print(f"Sin citas activas para {today} / {tomorrow}.")
        return 0
    for r in rows:
        print(f"{r[0]} {r[1]} ({r[2] or 30}m) | {r[3]} | {r[4]} | {r[5]}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="CLI Reservas ANyD")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("status")
    sub.add_parser("today")
    args = p.parse_args()
    return cmd_today() if args.cmd == "today" else cmd_status()


if __name__ == "__main__":
    raise SystemExit(main())
