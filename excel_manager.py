# -*- coding: utf-8 -*-
import openpyxl
import os
import shutil
from datetime import datetime
import threading

EXCEL_PATH = os.environ.get("EXCEL_PATH", r"G:\Mi unidad\1.- ANyD\Bonos activos_claude.xlsx")
BACKUP_DIR = os.environ.get("BACKUP_DIR", r"G:\Mi unidad\1.- IA\IA Gemini\Agente anyd\backups")
EXCEL_READ_ONLY = os.environ.get("EXCEL_READ_ONLY", "1") != "0"  # Excel solo lectura por defecto

excel_lock = threading.Lock()

def normalize_order_id(val):
    """Normaliza un número de pedido para comparaciones idempotentes (sin #, espacios ni .0)."""
    if val is None:
        return ""
    s = str(val).strip()
    if s.startswith("#"):
        s = s[1:].strip()
    if s.endswith(".0") and s[:-2].isdigit():
        s = s[:-2]
    return s


def get_all_excel_order_ids(excel_path=None):
    """
    Lee en modo solo lectura todos los números de pedido presentes en todas las hojas
    de bonos del Excel ('Bonos activos', 'Bonos agotados', 'Bonos caducados', 'CF La Catedral').
    Garantiza que ningún pedido ya existente en Excel vuelva a considerarse nuevo.
    """
    target_path = excel_path or EXCEL_PATH
    found = set()
    if not target_path or not os.path.exists(target_path):
        return found

    wb = None
    try:
        wb = openpyxl.load_workbook(target_path, data_only=True, read_only=True)
        sheet_col_map = {
            "Bonos activos": 4,     # índice 0-based -> col 5 (Nº Pedido)
            "Bonos agotados": 4,
            "Bonos caducados": 4,
            "CF La Catedral": 5,    # col 6 (Nº Pedido)
        }
        for sh_name, col_idx in sheet_col_map.items():
            if sh_name not in wb.sheetnames:
                continue
            sh = wb[sh_name]
            for r in sh.iter_rows(min_row=2, max_col=col_idx + 1, values_only=True):
                if r and len(r) > col_idx and r[col_idx] is not None:
                    oid = normalize_order_id(r[col_idx])
                    if oid and oid != "--":
                        found.add(oid)
    except Exception as e:
        print(f"[AVISO EXCEL] Error leyendo pedidos existentes en Excel: {e}")
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass
    return found


def determine_num_sessions(tipo_bono):
    """
    Calcula las sesiones exactas según el tipo de bono ANyD:
    - Sesión individual / Consulta suelta = 1 única consulta
    - Bono Deportiva / Clínica = 3 o 5 sesiones
    - Competición y Oposiciones = 4 consultas
    """
    tipo = str(tipo_bono or "").upper()
    if any(k in tipo for k in ("COMPET", "OPOSIT", "OPOSIC")):
        return 4
    elif any(k in tipo for k in ("SUELTA", "INDIVIDUAL", "REVISION", "REVISIÓN", "1ª", "1 CONSULTA", "1 SESI", "MENSUAL", "SEGUIMIENTO")):
        return 1
    elif "CONSULTA" in tipo and not any(d in tipo for d in ("3", "4", "5", "6")):
        return 1
    elif "6" in tipo:
        return 6
    elif "5" in tipo:
        return 5
    elif "4" in tipo:
        return 4
    elif "3" in tipo or "TRIMESTR" in tipo:
        return 3
    elif "1" in tipo:
        return 1
    return 3

def make_backup():
    try:
        if not os.path.exists(EXCEL_PATH):
            return None
        os.makedirs(BACKUP_DIR, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_file = os.path.join(BACKUP_DIR, f"Bonos_activos_backup_{timestamp}.xlsx")
        shutil.copy2(EXCEL_PATH, backup_file)
        return backup_file
    except Exception as e:
        print(f"Error creando backup: {e}")
        return None

def delete_purchase_from_excel(n_pedido):
    """
    Elimina la fila del pedido indicado en la hoja 'Bonos activos' o 'Bonos agotados'.
    Retorna True si se borró, False si no se encontró o el archivo está bloqueado/no disponible.
    """
    if EXCEL_READ_ONLY:
        return False
    if not n_pedido or not os.path.exists(EXCEL_PATH):
        return False
    with excel_lock:
        make_backup()
        wb = None
        try:
            wb = openpyxl.load_workbook(EXCEL_PATH)
            deleted = False
            for sheet_name in ["Bonos activos", "Bonos agotados"]:
                if sheet_name not in wb.sheetnames:
                    continue
                sh = wb[sheet_name]
                for r in range(sh.max_row, 1, -1):
                    if str(sh.cell(row=r, column=5).value or "").strip() == str(n_pedido).strip():
                        sh.delete_rows(r)
                        deleted = True
            if deleted:
                wb.save(EXCEL_PATH)
            return deleted
        except PermissionError as e:
            print(f"[EXCEL BLOQUEADO] No se pudo borrar #{n_pedido} porque Excel está abierto: {e}")
            return False
        except Exception as e:
            print(f"[EXCEL ERROR] Error en delete_purchase_from_excel: {e}")
            return False
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass

def add_purchase_to_excel(centro, nombre, tipo_bono, fecha_compra, n_pedido, importe, forma_pago, nutri="Román", num_sesiones=None):
    """
    Inserta una nueva compra en la hoja 'Bonos activos' de Excel
    y crea las celdas de consultas en blanco (' ') según el tipo de bono.
    Maneja PermissionError de forma segura si el archivo está abierto en Excel.
    """
    if EXCEL_READ_ONLY:
        return False
    if not os.path.exists(EXCEL_PATH):
        print(f"[AVISO EXCEL] Archivo '{EXCEL_PATH}' no encontrado en este entorno. Se omite escritura en disco.")
        return False

    if not num_sesiones:
        num_sesiones = determine_num_sessions(tipo_bono)

    with excel_lock:
        make_backup()
        wb = None
        try:
            wb = openpyxl.load_workbook(EXCEL_PATH)
            sheet = wb["Bonos activos"]

            if not sheet.cell(row=1, column=14).value:
                sheet.cell(row=1, column=14, value="Consulta 5")
            if not sheet.cell(row=1, column=15).value:
                sheet.cell(row=1, column=15, value="Consulta 6")

            # Comprobar idempotencia: si ya existe el n_pedido en cualquier hoja de bonos, no duplicar fila
            clean_req_pedido = normalize_order_id(n_pedido)
            if clean_req_pedido and clean_req_pedido not in ["", "--"]:
                for sh_check_name in ["Bonos activos", "Bonos agotados", "Bonos caducados"]:
                    if sh_check_name not in wb.sheetnames:
                        continue
                    sh_check = wb[sh_check_name]
                    for r in range(2, sh_check.max_row + 1):
                        if normalize_order_id(sh_check.cell(row=r, column=5).value) == clean_req_pedido:
                            return True

            sheet.insert_rows(2)
            sheet.cell(row=2, column=1, value=centro or "ANYD")
            sheet.cell(row=2, column=2, value=nombre)
            sheet.cell(row=2, column=3, value=tipo_bono)

            if isinstance(fecha_compra, str):
                try:
                    dt = datetime.strptime(fecha_compra[:10], "%Y-%m-%d")
                    sheet.cell(row=2, column=4, value=dt)
                except Exception:
                    sheet.cell(row=2, column=4, value=fecha_compra)
            else:
                sheet.cell(row=2, column=4, value=fecha_compra or datetime.now())

            sheet.cell(row=2, column=5, value=str(n_pedido))
            sheet.cell(row=2, column=6, value=float(importe) if importe else 0.0)
            sheet.cell(row=2, column=7, value="Activo")
            sheet.cell(row=2, column=8, value=forma_pago or "Online")
            sheet.cell(row=2, column=9, value=nutri or "Román")

            for c in range(num_sesiones):
                sheet.cell(row=2, column=10 + c, value=" ")

            wb.save(EXCEL_PATH)
            print(f"[EXCEL OK] Compra registrada en Excel: {nombre} - {tipo_bono} (Pedido: {n_pedido}) -> {num_sesiones} celdas creadas.")
            return True
        except PermissionError as e:
            print(f"[EXCEL BLOQUEADO] No se pudo añadir pedido #{n_pedido} (archivo abierto en Excel): {e}")
            return False
        except Exception as e:
            print(f"[EXCEL ERROR] Error en add_purchase_to_excel: {e}")
            return False
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass

def record_consultations_batch_in_excel(records):
    """
    Registra múltiples consultas en el archivo Excel abriéndolo y guardándolo UNA SOLA VEZ
    (con 1 solo backup), evitando latencias en Google Drive cuando se sincronizan muchas citas.
    records: lista de dicts {"n_pedido", "nombre", "date_str", "nutri"}.
    Retorna número de consultas firmadas con éxito en Excel.
    """
    if EXCEL_READ_ONLY:
        return 0
    if not records or not os.path.exists(EXCEL_PATH):
        return 0

    signed_count = 0
    with excel_lock:
        make_backup()
        wb = None
        try:
            wb = openpyxl.load_workbook(EXCEL_PATH)
            if "Bonos activos" not in wb.sheetnames or "Bonos agotados" not in wb.sheetnames:
                return 0
            sheet_activos = wb["Bonos activos"]
            sheet_agotados = wb["Bonos agotados"]

            for rec in records:
                n_pedido = rec.get("n_pedido")
                nombre = rec.get("nombre")
                date_str = rec.get("date_str") or datetime.now().strftime("%d/%m/%Y")
                nutri = rec.get("nutri") or "Román"

                target_row = None
                clean_pedido_norm = normalize_order_id(n_pedido)
                clean_nombre = str(nombre or "").strip().lower()

                if clean_pedido_norm and not clean_pedido_norm.startswith("MANUAL_") and clean_pedido_norm != "--":
                    for r in range(2, sheet_activos.max_row + 1):
                        if normalize_order_id(sheet_activos.cell(row=r, column=5).value) == clean_pedido_norm:
                            target_row = r
                            break

                if not target_row and clean_nombre:
                    for r in range(2, sheet_activos.max_row + 1):
                        if str(sheet_activos.cell(row=r, column=2).value or "").strip().lower() == clean_nombre:
                            target_row = r
                            break

                if not target_row and len(clean_nombre) >= 6:
                    for r in range(2, sheet_activos.max_row + 1):
                        cell_n = str(sheet_activos.cell(row=r, column=2).value or "").strip().lower()
                        if cell_n and len(cell_n) >= 6 and (clean_nombre in cell_n or cell_n in clean_nombre):
                            target_row = r
                            break

                if not target_row:
                    continue

                tipo_bono = str(sheet_activos.cell(row=target_row, column=3).value or "").upper()
                max_sesiones = determine_num_sessions(tipo_bono)

                # Idempotencia por fecha
                already_has_date = False
                for i in range(max_sesiones):
                    val = str(sheet_activos.cell(row=target_row, column=10 + i).value or "").strip()
                    if val and date_str in val:
                        already_has_date = True
                        break
                if already_has_date:
                    continue

                assigned = False
                consultas_hechas = 0
                for i in range(max_sesiones):
                    col = 10 + i
                    val = sheet_activos.cell(row=target_row, column=col).value
                    if val and str(val).strip():
                        consultas_hechas += 1
                    elif not assigned:
                        sheet_activos.cell(row=target_row, column=col, value=f"{nutri} {date_str}")
                        assigned = True
                        consultas_hechas += 1

                if assigned:
                    signed_count += 1
                    if consultas_hechas >= max_sesiones:
                        sheet_activos.cell(row=target_row, column=7, value="Agotado")
                        row_values = [sheet_activos.cell(row=target_row, column=c).value for c in range(1, max(16, sheet_activos.max_column + 1))]
                        sheet_agotados.insert_rows(2)
                        for c_idx, val in enumerate(row_values):
                            sheet_agotados.cell(row=2, column=c_idx + 1, value=val)
                        sheet_activos.delete_rows(target_row)

            if signed_count > 0:
                wb.save(EXCEL_PATH)
                print(f"[EXCEL BATCH OK] {signed_count} consulta(s) firmada(s) en un único guardado.")
            return signed_count
        except PermissionError as e:
            print(f"[EXCEL BLOQUEADO] No se pudo guardar lote de consultas (archivo abierto): {e}")
            return 0
        except Exception as e:
            print(f"[EXCEL ERROR] Error en record_consultations_batch_in_excel: {e}")
            return 0
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass


def record_consultation_in_excel(n_pedido=None, nombre=None, date_str=None, nutri="Román"):
    """
    Registra la asistencia 'Román DD/MM/AAAA' en la primera consulta disponible.
    Si se completan todas las consultas, traslada la fila a 'Bonos agotados'.
    Maneja PermissionError de forma segura si el archivo está abierto.
    """
    if EXCEL_READ_ONLY:
        return False, False
    if not os.path.exists(EXCEL_PATH):
        print(f"[AVISO EXCEL] Archivo '{EXCEL_PATH}' no encontrado en este entorno. Se omite firma de consulta.")
        return False, False

    if not date_str:
        date_str = datetime.now().strftime("%d/%m/%Y")

    with excel_lock:
        make_backup()
        wb = None
        try:
            wb = openpyxl.load_workbook(EXCEL_PATH)
            sheet_activos = wb["Bonos activos"]
            sheet_agotados = wb["Bonos agotados"]

            target_row = None
            clean_pedido = str(n_pedido or "").strip()
            clean_nombre = str(nombre or "").strip().lower()

            # 1. Buscar primero por número de pedido exacto (si no es MANUAL_ ni vacío)
            clean_pedido_norm = normalize_order_id(clean_pedido)
            if clean_pedido_norm and not clean_pedido_norm.startswith("MANUAL_") and clean_pedido_norm != "--":
                for r in range(2, sheet_activos.max_row + 1):
                    cell_pedido = normalize_order_id(sheet_activos.cell(row=r, column=5).value)
                    if cell_pedido == clean_pedido_norm:
                        target_row = r
                        break

            # 2. Fallback por coincidencia exacta de nombre completo
            if not target_row and clean_nombre:
                for r in range(2, sheet_activos.max_row + 1):
                    cell_nombre = str(sheet_activos.cell(row=r, column=2).value or "").strip().lower()
                    if cell_nombre and cell_nombre == clean_nombre:
                        target_row = r
                        break

            # 3. Fallback por subcadena de nombre (solo si el nombre tiene >= 6 caracteres)
            if not target_row and len(clean_nombre) >= 6:
                for r in range(2, sheet_activos.max_row + 1):
                    cell_nombre = str(sheet_activos.cell(row=r, column=2).value or "").strip().lower()
                    if cell_nombre and len(cell_nombre) >= 6 and (clean_nombre in cell_nombre or cell_nombre in clean_nombre):
                        target_row = r
                        break

            if not target_row:
                print(f"[EXCEL] No se encontró el bono activo en Excel para: Pedido={n_pedido}, Nombre={nombre}")
                return False, False

            tipo_bono = str(sheet_activos.cell(row=target_row, column=3).value or "").upper()
            max_sesiones = determine_num_sessions(tipo_bono)

            # Idempotencia por fecha: si la fecha ya está anotada en esta fila, no duplicarla
            for i in range(max_sesiones):
                col = 10 + i
                val = str(sheet_activos.cell(row=target_row, column=col).value or "").strip()
                if val and date_str in val:
                    return True, False

            assigned = False
            consultas_hechas = 0
            for i in range(max_sesiones):
                col = 10 + i
                val = sheet_activos.cell(row=target_row, column=col).value
                if val and str(val).strip():
                    consultas_hechas += 1
                elif not assigned:
                    sheet_activos.cell(row=target_row, column=col, value=f"{nutri} {date_str}")
                    assigned = True
                    consultas_hechas += 1

            is_exhausted = (consultas_hechas >= max_sesiones)

            if is_exhausted:
                sheet_activos.cell(row=target_row, column=7, value="Agotado")
                row_values = [sheet_activos.cell(row=target_row, column=c).value for c in range(1, max(16, sheet_activos.max_column + 1))]
                sheet_agotados.insert_rows(2)
                for c_idx, val in enumerate(row_values):
                    sheet_agotados.cell(row=2, column=c_idx + 1, value=val)
                sheet_activos.delete_rows(target_row)
                print(f"[EXCEL OK] Bono de {nombre or n_pedido} agotado ({max_sesiones}/{max_sesiones}). Movido a 'Bonos agotados'.")
            else:
                print(f"[EXCEL OK] Consulta registrada para {nombre or n_pedido}: '{nutri} {date_str}'. Sesiones: {consultas_hechas}/{max_sesiones}")

            wb.save(EXCEL_PATH)
            return True, is_exhausted
        except PermissionError as e:
            print(f"[EXCEL BLOQUEADO] No se pudo firmar consulta en Excel (archivo abierto): {e}")
            return False, False
        except Exception as e:
            print(f"[EXCEL ERROR] Error en record_consultation_in_excel: {e}")
            return False, False
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass

def update_bono_in_excel(old_order_id, new_order_id, client_name, tipo_bono, price, forma_pago, centro, used_sessions, total_sessions, nutri="Román"):
    """
    Sincroniza cambios manuales de un bono (edición de pedido, importe, sesiones consumidas)
    con la fila correspondiente en 'Bonos activos'.
    """
    if EXCEL_READ_ONLY:
        return False
    if not os.path.exists(EXCEL_PATH):
        return False

    with excel_lock:
        make_backup()
        wb = None
        try:
            wb = openpyxl.load_workbook(EXCEL_PATH)
            if "Bonos activos" not in wb.sheetnames:
                return False
            sheet = wb["Bonos activos"]
            target_row = None

            for candidate_id in [str(old_order_id or "").strip(), str(new_order_id or "").strip()]:
                if candidate_id and not candidate_id.startswith("MANUAL_") and candidate_id != "--":
                    for r in range(2, sheet.max_row + 1):
                        if str(sheet.cell(row=r, column=5).value or "").strip() == candidate_id:
                            target_row = r
                            break
                if target_row:
                    break

            if not target_row and client_name:
                cname_l = client_name.strip().lower()
                for r in range(2, sheet.max_row + 1):
                    cell_n = str(sheet.cell(row=r, column=2).value or "").strip().lower()
                    if cell_n == cname_l:
                        target_row = r
                        break

            if not target_row:
                return False

            sheet.cell(row=target_row, column=1, value=centro or "ANYD")
            sheet.cell(row=target_row, column=2, value=client_name)
            sheet.cell(row=target_row, column=3, value=tipo_bono)
            sheet.cell(row=target_row, column=5, value=str(new_order_id))
            sheet.cell(row=target_row, column=6, value=float(price or 0.0))
            sheet.cell(row=target_row, column=8, value=forma_pago or "Online")

            # Ajustar casillas de consultas (columnas 10 a 15) según used_sessions
            today_str = datetime.now().strftime("%d/%m/%Y")
            for i in range(6):
                col = 10 + i
                curr_val = str(sheet.cell(row=target_row, column=col).value or "").strip()
                if i < used_sessions:
                    if not curr_val:
                        sheet.cell(row=target_row, column=col, value=f"{nutri} {today_str}")
                elif i < total_sessions:
                    sheet.cell(row=target_row, column=col, value=" ")
                else:
                    sheet.cell(row=target_row, column=col, value=None)

            wb.save(EXCEL_PATH)
            return True
        except PermissionError as e:
            print(f"[EXCEL BLOQUEADO] No se pudo editar bono #{new_order_id} en Excel: {e}")
            return False
        except Exception as e:
            print(f"[EXCEL ERROR] Error en update_bono_in_excel: {e}")
            return False
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass
