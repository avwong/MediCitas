"""Inicialización local idempotente: metadatos Airflow y autenticación de desarrollo."""
import json
import os
from pathlib import Path
import subprocess

subprocess.run(["airflow", "db", "migrate"], check=True)
password_file = Path("/opt/airflow/auth/passwords.json")
password = os.environ["MEDICITAS_AIRFLOW_ADMIN_PASSWORD"]
if not password:
    raise SystemExit("Configurar MEDICITAS_AIRFLOW_ADMIN_PASSWORD")
password_file.write_text(json.dumps({"airflow": password}), encoding="utf-8")
password_file.chmod(0o600)
