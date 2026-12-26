"""CLI ligero para diagnóstico rápido de Tanita MC-580."""

import sqlite3
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = ROOT_DIR / "anyd_booking.db"


def main() -> int:
    with sqlite3.connect(DB_PATH) as conn:
        total = conn.execute("SELECT COUNT(*) FROM tanita_measurements").fetchone()[0]
        rows = conn.execute(
            "SELECT client_name, measurement_date, weight, fat_percent "
            "FROM tanita_measurements ORDER BY id DESC LIMIT 5"
        ).fetchall()
    print(f"Mediciones Tanita: {total}")
    for r in rows:
        print(f"  {r[1]} | {r[0]} | {r[2]} kg | {r[3]}% grasa")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
