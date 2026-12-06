#!/bin/sh
# Inicializa Superset de forma automatica y repetible (sin clics en consolas):
# migra los metadatos, crea la cuenta administradora (reservada al evaluador),
# crea los roles base e importa conexion, datasets, graficos y dashboard.
set -eu

echo "[superset-init] migrando metadatos"
superset db upgrade

echo "[superset-init] cuenta administradora"
if ! superset fab list-users 2>/dev/null | grep -q "username:${SUPERSET_ADMIN_USER}"; then
  superset fab create-admin \
    --username "${SUPERSET_ADMIN_USER}" \
    --firstname Evaluador --lastname MediCitas \
    --email "evaluador@medicitas.local" \
    --password "${SUPERSET_ADMIN_PASSWORD}"
fi

echo "[superset-init] roles y permisos base"
superset init

echo "[superset-init] importando dashboard"
python /app/medicitas/empaquetar.py /app/medicitas/exportacion /tmp/medicitas_dashboard.zip
superset import-dashboards -p /tmp/medicitas_dashboard.zip -u "${SUPERSET_ADMIN_USER}"

echo "[superset-init] roles por clinica, cuentas de prueba y RLS"
python /app/medicitas/seguridad.py

echo "[superset-init] listo"
