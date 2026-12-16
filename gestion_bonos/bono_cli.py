"""CLI ligero para diagnóstico y operación rápida de bonos sin cargar main.py."""

import argparse
import os
import sqlite3
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

DB_PATH = ROOT_DIR / "anyd_booking.db"


def cmd_status() -> int:
    import excel_manager

    with sqlite3.connect(DB_PATH) as conn:
        tables = [
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
        ]
        total_bonos = conn.execute("SELECT COUNT(*) FROM bonos").fetchone()[0]
        activos = conn.execute(
            "SELECT COUNT(*) FROM bonos WHERE COALESCE(used_sessions, 0) < COALESCE(total_sessions, 0)"
        ).fetchone()[0]
        citas = conn.execute("SELECT COUNT(*) FROM appointments").fetchone()[0]

    print(f"DB: {DB_PATH}")
    print(f"Tablas: {', '.join(tables)}")
    print(f"Bonos totales: {total_bonos} | Con sesiones disponibles: {activos} | Citas: {citas}")
    print(f"EXCEL_READ_ONLY: {excel_manager.EXCEL_READ_ONLY} ({os.path.basename(excel_manager.EXCEL_PATH)})")
    return 0


def cmd_list(limit: int, only_active: bool) -> int:
    where = "WHERE COALESCE(used_sessions, 0) < COALESCE(total_sessions, 0)" if only_active else ""
    query = (
        f"SELECT id, client_name, order_id, tipo_bono, used_sessions, total_sessions, status "
        f"FROM bonos {where} ORDER BY id DESC LIMIT ?"
    )
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(query, (limit,)).fetchall()
    for r in rows:
        print(f"#{r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]}/{r[5]} | {r[6]}")
    return 0


def cmd_reconcile() -> int:
    import bono_sync_engine

    res = bono_sync_engine.reconcile_appointments_to_bonos(db_path=str(DB_PATH), sync_to_excel=False)
    print(res)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="CLI Gestión de Bonos ANyD")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="Resumen de DB y modo Excel")
    p_list = sub.add_parser("list", help="Listar bonos recientes")
    p_list.add_argument("--limit", type=int, default=15)
    p_list.add_argument("--active", action="store_true")
    sub.add_parser("reconcile", help="Conciliar citas con bonos (sin escribir en Excel)")

    args = parser.parse_args()
    if args.cmd == "status":
        return cmd_status()
    if args.cmd == "list":
        return cmd_list(args.limit, args.active)
    return cmd_reconcile()


if __name__ == "__main__":
    raise SystemExit(main())
