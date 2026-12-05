"""Airflow DAG del mismo pipeline real; intervalo corto solo en pruebas."""
from datetime import timedelta
from medicitas_pipeline.dag import build_dag

dag = build_dag("medicitas_scheduled_check", schedule=timedelta(seconds=10))
