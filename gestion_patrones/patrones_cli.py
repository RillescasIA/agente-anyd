"""CLI ligero para diagnóstico rápido de Patrones Nutricionales."""

import sqlite3
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = ROOT_DIR / "anyd_booking.db"


def main() -> int:
    tables = ("diet_foods", "diet_recipes", "diet_plans")
    with sqlite3.connect(DB_PATH) as conn:
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
    print(" | ".join(f"{k}: {v}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
