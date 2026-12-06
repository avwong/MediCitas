"""Airflow lee este resultado vía SQL_ALCHEMY_CONN_CMD; no registrarlo en logs."""
import os
from urllib.parse import quote_plus

print("postgresql+psycopg2://airflow:" + quote_plus(os.environ["MEDICITAS_AIRFLOW_DB_PASSWORD"]) +
      "@airflow-postgres:5432/airflow", end="")
