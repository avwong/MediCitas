"""Carga el conjunto de control como warehouse de prueba para el dashboard.

Sustituye al ETL mientras este no exista: lee datos/control/ y deja en la base
`medicitas_dw` las tablas que consume Superset, con los nombres y columnas del
contrato 2 (fact_cita, dim_clinica, dim_profesional, dim_servicio y
ctl_estado_dw). La dimension de profesional se construye con el modulo SCD2
real (spark/jobs/scd2_profesional.py).

No es parte del pipeline: es solo para levantar el dashboard con datos
conocidos y comprobar sus resultados contra datos/control/esperado/.
"""

import sys
from datetime import datetime, timezone
from pathlib import Path

from pyspark.sql import SparkSession, Window
from pyspark.sql import functions as F
from pyspark.sql.types import (
    BooleanType, DoubleType, IntegerType, LongType, StringType,
    StructField, StructType, TimestampType,
)

RAIZ = Path(__file__).resolve().parents[2]
CONTROL = RAIZ / "datos" / "control"
sys.path.insert(0, str(RAIZ / "spark" / "jobs"))

from scd2_profesional import (  # noqa: E402
    ESQUEMA_PRACTITIONERS, aplicar_instantanea, dimension_vacia,
)

BASE = "medicitas_dw"
FORMATO = "yyyy-MM-dd'T'HH:mm:ssX"

spark = (
    SparkSession.builder.appName("cargar-control")
    .config("spark.sql.session.timeZone", "UTC")
    .config("spark.sql.parquet.outputTimestampType", "TIMESTAMP_MICROS")
    .enableHiveSupport()
    .getOrCreate()
)


def leer(subruta, esquema):
    return spark.read.option("header", True).option("timestampFormat", FORMATO).schema(esquema).csv(str(CONTROL / subruta))


def con_clave(df, nombre, *orden):
    return df.withColumn(nombre, F.row_number().over(Window.orderBy(*orden)).cast(LongType()))


def guardar(df, tabla, particion=None):
    escritor = df.write.mode("overwrite").format("parquet")
    if particion:
        escritor = escritor.partitionBy(particion)
    escritor.saveAsTable(f"{BASE}.{tabla}")
    print(f"tabla {BASE}.{tabla}: {spark.table(f'{BASE}.{tabla}').count()} filas")


spark.sql(f"CREATE DATABASE IF NOT EXISTS {BASE}")

clinicas = con_clave(
    leer("entrada/clinicas.csv", StructType([StructField("id", StringType()), StructField("name", StringType()), StructField("timezone", StringType())]))
    .select(F.col("id").alias("clinic_id"), F.col("name").alias("nombre"), F.col("timezone").alias("zona_horaria")),
    "clinica_sk", "clinic_id",
)
servicios = con_clave(
    leer("entrada/servicios.csv", StructType([
        StructField("id", StringType()), StructField("clinic_id", StringType()), StructField("name", StringType()),
        StructField("duration_minutes", IntegerType()), StructField("specialty", StringType()), StructField("active", BooleanType()),
    ])).select(
        F.col("id").alias("service_id"), "clinic_id", F.col("name").alias("nombre"),
        F.col("duration_minutes").alias("duracion_minutos"), F.col("specialty").alias("especialidad"), F.col("active").alias("activo"),
    ),
    "servicio_sk", "service_id",
)
dim = dimension_vacia(spark)
for lote in ("entrada/profesionales_lote1.csv", "entrada/profesionales_lote2.csv"):
    dim = aplicar_instantanea(dim, leer(lote, ESQUEMA_PRACTITIONERS))
dim = dim.cache()

hechos = leer("esperado/hechos.csv", StructType([
    StructField("appointment_id", StringType()), StructField("clinic_id", StringType()),
    StructField("practitioner_id", StringType()), StructField("profesional_vigente_desde", TimestampType()),
    StructField("especialidad_profesional", StringType()), StructField("service_id", StringType()),
    StructField("estado", StringType()), StructField("cita_original_id", StringType()),
    StructField("mes_atencion", StringType()), StructField("anticipacion_horas", DoubleType()),
    StructField("version_aplicada", IntegerType()),
]))
fact = (
    hechos.join(clinicas.select("clinic_id", "clinica_sk"), "clinic_id")
    .join(servicios.select("service_id", "servicio_sk"), "service_id")
    .join(
        dim.select("practitioner_id", "vigente_desde", "profesional_sk"),
        (hechos["practitioner_id"] == dim["practitioner_id"]) & (hechos["profesional_vigente_desde"] == dim["vigente_desde"]),
    )
    .select(
        hechos["appointment_id"], hechos["clinic_id"], "clinica_sk", "profesional_sk", "servicio_sk",
        hechos["estado"], hechos["cita_original_id"], hechos["anticipacion_horas"],
        hechos["version_aplicada"], hechos["mes_atencion"],
    )
)

ahora = datetime.now(timezone.utc)
estado = spark.createDataFrame(
    [("DISPONIBLE", "lote_20261202T000000Z", ahora, ahora)],
    StructType([
        StructField("estado", StringType()), StructField("ultimo_lote_id", StringType()),
        StructField("ultima_carga_terminada_en", TimestampType()), StructField("actualizado_en", TimestampType()),
    ]),
)

guardar(clinicas, "dim_clinica")
guardar(servicios, "dim_servicio")
guardar(dim, "dim_profesional")
guardar(fact, "fact_cita", particion="mes_atencion")
guardar(estado, "ctl_estado_dw")
assert spark.table(f"{BASE}.fact_cita").count() == 23
print("warehouse de prueba listo")
