# Gestión de Bonos — Subproyecto ANyD

Subproyecto aislado lógicamente dentro de `Agente anyd` para trabajar sobre bonos, conciliación con Reservio/SQLite y lectura de Excel sin cargar el resto del CRM/nutrición.

## Comandos rápidos
```powershell
$PY = "C:\Users\Roman\AppData\Local\Programs\Python\Python315-arm64\python.exe"
& $PY .\gestion_bonos\bono_cli.py status
& $PY .\gestion_bonos\bono_cli.py list --limit 15
& $PY .\gestion_bonos\smoke_test.py
```
