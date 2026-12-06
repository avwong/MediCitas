"""Airflow DAG: la palabra airflow permite su detección por el parser seguro."""
from medicitas_pipeline.dag import build_dag

dag = build_dag()
