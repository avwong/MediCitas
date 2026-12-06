"""Entorno de las pruebas del ETL: volumen `/data` temporal y lotes de control.

Se ejecutan aparte del resto (`pytest tests/etl`): necesitan una sesión de
Spark con catálogo de Hive (metastore Derby local) y la crean ellas mismas.
"""

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq
import pytest

RAIZ = Path(__file__).resolve().parents[2]
CONTROL = RAIZ / "datos" / "control"
sys.path.insert(0, str(RAIZ / "spark" / "jobs"))

# Un solo volumen por corrida: la sesión de Spark fija su warehouse y su
# metastore al crearse. Entre pruebas se vacía (ver `warehouse_limpio`).
DATOS = Path(tempfile.mkdtemp(prefix="medicitas-etl-"))
os.environ["MEDICITAS_DATA_DIR"] = str(DATOS)
os.environ["MEDICITAS_DERBY_DIR"] = str(DATOS / "_metastore")
os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
# Un solo proceso que refresca su propio catálogo: no hay lectores con caché que esperar.
os.environ["MEDICITAS_ESPERA_CACHE_SEGUNDOS"] = "0"

LOTE_1 = "lote_20261120T000000Z"
LOTE_2 = "lote_20261202T000000Z"

UTC = pa.timestamp("us", tz="UTC")
TIPOS = {
    "appointments": {
        "id": pa.string(), "clinic_id": pa.string(), "practitioner_id": pa.string(), "service_id": pa.string(),
        "starts_at": UTC, "ends_at": UTC, "status": pa.string(), "rescheduled_from_id": pa.string(),
        "created_at": UTC, "closed_at": UTC, "version": pa.int32(), "updated_at": UTC,
    },
    "clinics": {"id": pa.string(), "name": pa.string(), "timezone": pa.string()},
    "practitioners": {
        "id": pa.string(), "clinic_id": pa.string(), "display_name": pa.string(), "specialty": pa.string(),
        "active": pa.bool_(), "updated_at": UTC,
    },
    "services": {
        "id": pa.string(), "clinic_id": pa.string(), "name": pa.string(), "duration_minutes": pa.int32(),
        "specialty": pa.string(), "active": pa.bool_(),
    },
}
ARCHIVOS = {
    LOTE_1: {"appointments": "citas_lote1.csv", "clinics": "clinicas.csv",
             "practitioners": "profesionales_lote1.csv", "services": "servicios.csv"},
    LOTE_2: {"appointments": "citas_lote2.csv", "clinics": "clinicas.csv",
             "practitioners": "profesionales_lote2.csv", "services": "servicios.csv"},
}
VENTANAS = {LOTE_1: (None, "2026-11-20T00:00:00Z", "initial", None),
            LOTE_2: ("2026-11-20T00:00:00Z", "2026-12-02T00:00:00Z", "incremental", LOTE_1)}


def escribir_lote(batch_id):
    """Convierte los CSV de control a un lote crudo con la forma exacta del contrato 1."""
    carpeta = DATOS / "raw" / f"batch_id={batch_id}"
    entidades = {}
    for entidad, archivo in ARCHIVOS[batch_id].items():
        columnas = TIPOS[entidad]
        tabla = pacsv.read_csv(
            CONTROL / "entrada" / archivo,
            convert_options=pacsv.ConvertOptions(column_types=columnas, strings_can_be_null=True),
        ).select(list(columnas))
        destino = carpeta / entidad / "part-00000.parquet"
        destino.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(tabla, destino)
        entidades[entidad] = {"row_count": tabla.num_rows, "files": [f"{entidad}/part-00000.parquet"]}
    desde, hasta, tipo, previo = VENTANAS[batch_id]
    manifiesto = {
        "batch_id": batch_id, "kind": tipo, "window_from": desde, "window_to": hasta,
        "extracted_at": hasta, "schema_version": "1", "previous_batch_id": previo,
        "entities": entidades, "status": "COMPLETE",
    }
    (carpeta / "_MANIFEST.json").write_text(json.dumps(manifiesto), encoding="utf-8")
    return carpeta


def escribir_seleccion(nombre, lotes, modo="auto"):
    """Imita la selección inmutable que Airflow deja para cada ejecución."""
    carpeta = DATOS / "_runs" / nombre
    carpeta.mkdir(parents=True, exist_ok=True)
    selector = {"mode": modo} if modo == "auto" else {"mode": "batch", "batch_id": lotes[-1]}
    ruta = carpeta / "selection.json"
    ruta.write_text(json.dumps({
        "run_key": nombre, "selector": selector, "batch_ids": list(lotes),
        "manifests": [str(DATOS / "raw" / f"batch_id={l}" / "_MANIFEST.json") for l in lotes],
        "rows_read": 0, "extraction_metrics": None,
    }, sort_keys=True), encoding="utf-8")
    return ruta


@pytest.fixture(scope="session")
def spark_dw():
    from medicitas_etl.entorno import sesion

    sesion_spark = sesion("pruebas-etl")
    yield sesion_spark
    sesion_spark.stop()
    shutil.rmtree(DATOS, ignore_errors=True)


@pytest.fixture()
def warehouse_limpio(spark_dw):
    """Cada prueba parte de un warehouse vacío y de los dos lotes de control."""
    spark_dw.sql("DROP DATABASE IF EXISTS medicitas_dw CASCADE")
    for nombre in ("warehouse", "staging", "raw", "_runs"):
        shutil.rmtree(DATOS / nombre, ignore_errors=True)
    escribir_lote(LOTE_1)
    escribir_lote(LOTE_2)
    return spark_dw
