"""Preparación común de las pruebas del SCD2: sesión de Spark y lectura de los CSV de control."""

import os
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
CONTROL = RAIZ / "datos" / "control"

# El módulo bajo prueba vive en spark/jobs/.
sys.path.insert(0, str(RAIZ / "spark" / "jobs"))

FORMATO_FECHA = "yyyy-MM-dd'T'HH:mm:ssX"


@pytest.fixture(scope="session")
def spark():
    """Spark local, en UTC (contrato 4: todo timestamp va en UTC)."""
    from pyspark.sql import SparkSession  # import diferido: las pruebas e2e no necesitan Spark

    os.environ.setdefault("PYSPARK_PYTHON", sys.executable)
    sesion = (
        SparkSession.builder.master("local[2]")
        .appName("pruebas-scd2")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.sql.parquet.outputTimestampType", "TIMESTAMP_MICROS")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    yield sesion
    sesion.stop()


@pytest.fixture(scope="session")
def leer_csv(spark):
    """Lee un CSV de datos/control con esquema explícito (nunca inferido)."""

    def _leer(subruta, esquema):
        return (
            spark.read.option("header", True)
            .option("timestampFormat", FORMATO_FECHA)
            .schema(esquema)
            .csv(str(CONTROL / subruta))
        )

    return _leer
