"""CLI ligero para diagnóstico rápido de Clínica 360°."""

import argparse
import sqlite3
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DB_PATH = ROOT_DIR / "anyd_booking.db"


def cmd_status() -> int:
    tables = ("clients", "athlete_profiles", "clinical_notes", "lab_tests", "rgpd_consents")
    with sqlite3.connect(DB_PATH) as conn:
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
    print(" | ".join(f"{k}: {v}" for k, v in counts.items()))
    return 0


def cmd_search(q: str) -> int:
    like = f"%{q}%"
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT id, fullname, email, phone FROM clients "
            "WHERE fullname LIKE ? OR email LIKE ? OR phone LIKE ? ORDER BY id DESC LIMIT 15",
            (like, like, like),
        ).fetchall()
    if not rows:
        print(f"Sin resultados para '{q}'.")
        return 0
    for r in rows:
        print(f"#{r[0]} | {r[1]} | {r[2] or '-'} | {r[3] or '-'}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="CLI Clínica 360° ANyD")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("status")
    sp = sub.add_parser("search")
    sp.add_argument("query")
    args = p.parse_args()
    return cmd_search(args.query) if args.cmd == "search" else cmd_status()


if __name__ == "__main__":
    raise SystemExit(main())
