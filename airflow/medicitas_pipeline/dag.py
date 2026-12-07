"""Definición ligera: sin conexiones, extracción ni importación de Arrow al parsear."""

from datetime import timedelta
import os

import pendulum
from airflow.sdk import DAG, Param, get_current_context, task

from medicitas_pipeline.runtime import SELECTOR_SCHEMA


def build_dag(dag_id="medicitas_olap", schedule=None):
    if schedule is None:
        configured = os.environ.get("MEDICITAS_SCHEDULE", "0 * * * *")
        schedule = None if configured == "None" else configured
    with DAG(
        dag_id=dag_id,
        description="Extracción por lotes, transformación, validación y publicación del warehouse OLAP",
        start_date=pendulum.datetime(2026, 1, 1, tz="UTC"), schedule=schedule, catchup=False,
        max_active_runs=1, max_active_tasks=1, is_paused_upon_creation=True,
        default_args={"owner": "medicitas", "retries": 2,
                      "retry_delay": timedelta(seconds=int(os.environ.get("MEDICITAS_RETRY_SECONDS", "30"))),
                      "execution_timeout": timedelta(seconds=int(os.environ.get("MEDICITAS_TASK_TIMEOUT_SECONDS", "2100")))},
        params={"selector": Param({"mode": "auto"}, **SELECTOR_SCHEMA)},
        tags=["medicitas", "etapa2"],
    ) as dag:
        @task(task_id="extract", multiple_outputs=False)
        def extraction():
            return coordinate("extract")

        @task(multiple_outputs=False)
        def stage(name, reference):
            return coordinate(name, reference)

        extracted = extraction()
        transformed = stage.override(task_id="transform")("transform", extracted)
        validated = stage.override(task_id="validate")("validate", transformed)
        stage.override(task_id="load")("load", validated)
    return dag


def coordinate(name, reference=None):
    from airflow.sdk.exceptions import AirflowFailException
    from medicitas_pipeline.runtime import InvalidSelection, PendingIntegration, execute_stage
    try:
        return execute_stage(name, get_current_context(), reference)
    except (InvalidSelection, PendingIntegration) as exc:
        raise AirflowFailException(str(exc)) from exc
