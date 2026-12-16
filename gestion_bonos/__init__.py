"""Subproyecto Gestión de Bonos (Agente ANyD)."""

from pathlib import Path

SUBPROJECT_DIR = Path(__file__).resolve().parent
ROOT_DIR = SUBPROJECT_DIR.parent
DB_PATH = ROOT_DIR / "anyd_booking.db"
