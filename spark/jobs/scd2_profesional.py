"""Dimensión de profesional con SCD tipo 2 (módulo adicional de la Etapa 2).

Contrato: docs/03-etapa2/01-contratos.md, sección 3.2 (`dim_profesional`).

Qué hace
--------
Recibe la dimensión que ya existe (`dim_actual`, vacía en la primera carga) y
la foto completa de `practitioners` de un lote (`instantanea`), y devuelve la
dimensión nueva. Es una función pura sobre DataFrames: no lee ni escribe
archivos. Quien la use (el ETL de Andrés o las pruebas) decide dónde guardar
el Parquet y cómo registrarlo en Hive Metastore.

Reglas (todas tomadas del contrato)
-----------------------------------
* Una fila por **versión** de un profesional, con su propia clave sustituta.
* Intervalos semiabiertos [vigente_desde, vigente_hasta): sin solapes ni
  huecos. La versión nueva empieza exactamente donde termina la anterior.
* Primera versión: vigente_desde = 1900-01-01. Versión vigente:
  vigente_hasta = 9999-12-31T23:59:59Z y es_actual = true (una sola por
  profesional).
* Solo el cambio de `especialidad` crea una versión nueva. El `nombre` se
  sobrescribe en la versión vigente (no genera historia).
* La versión nueva empieza en `practitioners.updated_at` (el instante real
  del cambio, no la fecha del lote que lo detectó).
* Idempotencia: repetir el mismo cambio, o reprocesar un lote, no crea otra
  versión y deja iguales las claves sustitutas.
* Límite declarado: no se resuelven correcciones retroactivas. Un cambio de
  especialidad con `updated_at` menor o igual al inicio de la versión
  vigente se ignora.
* Las claves sustitutas son estables: nunca se reasignan ni se reutilizan.
  Las versiones nuevas reciben max(sk) + 1, + 2, ... en orden determinista.
"""

from datetime import datetime, timezone

from pyspark.sql import DataFrame, SparkSession, Window
from pyspark.sql import functions as F
from pyspark.sql.types import (
    BooleanType,
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

# Marcas de tiempo fijas del contrato (UTC).
INICIO_HISTORIA = datetime(1900, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
FIN_VIGENTE = datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)

# Esquema explícito de la dimensión (E2-5: nada de inferir tipos).
ESQUEMA_DIM_PROFESIONAL = StructType(
    [
        StructField("profesional_sk", LongType(), False),
        StructField("practitioner_id", StringType(), False),
        StructField("clinic_id", StringType(), False),
        StructField("nombre", StringType(), False),
        StructField("especialidad", StringType(), False),
        StructField("vigente_desde", TimestampType(), False),
        StructField("vigente_hasta", TimestampType(), False),
        StructField("es_actual", BooleanType(), False),
    ]
)

# Esquema de la foto de `practitioners` del lote crudo (contrato 1, sección 2.3).
ESQUEMA_PRACTITIONERS = StructType(
    [
        StructField("id", StringType(), False),
        StructField("clinic_id", StringType(), False),
        StructField("display_name", StringType(), False),
        StructField("specialty", StringType(), False),
        StructField("active", BooleanType(), False),
        StructField("updated_at", TimestampType(), False),
    ]
)

COLUMNAS = [c.name for c in ESQUEMA_DIM_PROFESIONAL.fields]


def dimension_vacia(spark: SparkSession) -> DataFrame:
    """Dimensión sin filas, con el esquema del contrato (primera carga)."""
    return spark.createDataFrame([], ESQUEMA_DIM_PROFESIONAL)


def _fila_nueva(df: DataFrame, desde) -> DataFrame:
    """Convierte filas de la foto en versiones vigentes sin clave todavía."""
    return df.select(
        F.lit(None).cast(LongType()).alias("profesional_sk"),
        "practitioner_id",
        "clinic_id",
        "nombre",
        "especialidad",
        desde.alias("vigente_desde"),
        F.lit(FIN_VIGENTE).cast(TimestampType()).alias("vigente_hasta"),
        F.lit(True).alias("es_actual"),
    )


def aplicar_instantanea(dim_actual: DataFrame, instantanea: DataFrame) -> DataFrame:
    """Aplica la foto de `practitioners` de un lote y devuelve la dimensión nueva.

    `dim_actual` debe tener ESQUEMA_DIM_PROFESIONAL y `instantanea` debe tener
    ESQUEMA_PRACTITIONERS (la foto completa del lote, sin filtrar).
    """
    # Foto con los nombres de la dimensión. `cambio` es el instante de negocio.
    foto = instantanea.select(
        F.col("id").alias("practitioner_id"),
        F.col("clinic_id").alias("f_clinic_id"),
        F.col("display_name").alias("f_nombre"),
        F.col("specialty").alias("f_especialidad"),
        F.col("updated_at").alias("cambio"),
    )

    historicas = dim_actual.filter(~F.col("es_actual"))
    vigentes = dim_actual.filter(F.col("es_actual"))

    # 1) Profesionales que la dimensión no conoce: primera versión.
    desconocidos = foto.join(vigentes.select("practitioner_id"), "practitioner_id", "left_anti")
    primeras = _fila_nueva(
        desconocidos.select(
            "practitioner_id",
            F.col("f_clinic_id").alias("clinic_id"),
            F.col("f_nombre").alias("nombre"),
            F.col("f_especialidad").alias("especialidad"),
        ),
        F.lit(INICIO_HISTORIA).cast(TimestampType()),
    )

    # 2) Profesionales con versión vigente que no vienen en la foto: sin cambios.
    sin_foto = vigentes.join(foto.select("practitioner_id"), "practitioner_id", "left_anti")

    # 3) Profesionales presentes en ambos lados.
    cruce = vigentes.join(foto, "practitioner_id", "inner")
    mismo_valor = F.col("especialidad").eqNullSafe(F.col("f_especialidad"))
    cambia = (~mismo_valor) & (F.col("cambio") > F.col("vigente_desde"))

    # 3a) Misma especialidad: se sobrescriben nombre y clínica (tipo 1), sin versión nueva.
    # 3b) Distinta especialidad pero con instante no posterior: corrección retroactiva,
    #     se ignora (límite declarado), la versión vigente queda tal cual.
    sin_version = cruce.filter(~cambia).select(
        "profesional_sk",
        "practitioner_id",
        F.when(mismo_valor, F.col("f_clinic_id")).otherwise(F.col("clinic_id")).alias("clinic_id"),
        F.when(mismo_valor, F.col("f_nombre")).otherwise(F.col("nombre")).alias("nombre"),
        "especialidad",
        "vigente_desde",
        "vigente_hasta",
        "es_actual",
    )

    # 3c) Cambio real de especialidad: se cierra la versión vigente y se abre otra.
    con_cambio = cruce.filter(cambia)
    cerradas = con_cambio.select(
        "profesional_sk",
        "practitioner_id",
        "clinic_id",
        "nombre",
        "especialidad",
        "vigente_desde",
        F.col("cambio").alias("vigente_hasta"),
        F.lit(False).alias("es_actual"),
    )
    abiertas = _fila_nueva(
        con_cambio.select(
            "practitioner_id",
            F.col("f_clinic_id").alias("clinic_id"),
            F.col("f_nombre").alias("nombre"),
            F.col("f_especialidad").alias("especialidad"),
            "cambio",
        ),
        F.col("cambio"),
    )

    columnas = COLUMNAS
    existentes = (
        historicas.select(columnas)
        .unionByName(sin_foto.select(columnas))
        .unionByName(sin_version.select(columnas))
        .unionByName(cerradas.select(columnas))
    )
    nuevas = primeras.select(columnas).unionByName(abiertas.select(columnas))

    return _asignar_claves(existentes, nuevas)


def _asignar_claves(existentes: DataFrame, nuevas: DataFrame) -> DataFrame:
    """Da clave sustituta a las versiones nuevas: max(sk) + 1, + 2, ...

    El orden (practitioner_id, vigente_desde) es determinista, así que el
    mismo lote produce siempre las mismas claves. La ventana sin partición
    junta las filas en una sola tarea; es aceptable porque solo recorre las
    versiones NUEVAS de una dimensión pequeña.
    """
    maximo = existentes.agg(F.coalesce(F.max("profesional_sk"), F.lit(0)).alias("m")).first()["m"]
    orden = Window.orderBy("practitioner_id", "vigente_desde")
    con_clave = nuevas.withColumn(
        "profesional_sk", (F.row_number().over(orden) + F.lit(maximo)).cast(LongType())
    )
    return existentes.unionByName(con_clave).select(COLUMNAS)


def versiones_solapadas(dim: DataFrame) -> DataFrame:
    """Devuelve pares de versiones de un mismo profesional que se solapan o dejan hueco.

    Una dimensión correcta devuelve cero filas. Sirve para validar en el ETL
    (E2-7) y para las pruebas.
    """
    orden = Window.partitionBy("practitioner_id").orderBy("vigente_desde")
    return (
        dim.withColumn("hasta_anterior", F.lag("vigente_hasta").over(orden))
        .filter(F.col("hasta_anterior").isNotNull() & (F.col("hasta_anterior") != F.col("vigente_desde")))
        .select("practitioner_id", "hasta_anterior", "vigente_desde")
    )
