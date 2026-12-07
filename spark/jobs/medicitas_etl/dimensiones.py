"""Dimensiones del warehouse: fecha (estática), clínica y servicio (SCD1) y profesional (SCD2).

Las claves sustitutas son estables (contrato 2, sección 3): una clave de
negocio conserva su clave para siempre y las nuevas reciben max + 1, + 2, ...
en orden determinista. Así, reprocesar un lote no cambia ninguna clave.
"""

from datetime import date

from pyspark.sql import Window
from pyspark.sql import functions as F
from pyspark.sql.types import LongType

from scd2_profesional import aplicar_instantanea

from . import esquemas

FECHA_INICIO = date(2020, 1, 1)
FECHA_FIN = date(2035, 12, 31)


def dim_fecha(spark):
    """Calendario 2020-2035; la fecha es la local de la clínica, no la UTC."""
    dias = spark.sql(
        f"SELECT explode(sequence(DATE'{FECHA_INICIO}', DATE'{FECHA_FIN}', INTERVAL 1 DAY)) AS fecha"
    )
    return dias.select(
        F.date_format("fecha", "yyyyMMdd").cast("int").alias("fecha_sk"),
        "fecha",
        F.year("fecha").alias("anio"),
        F.month("fecha").alias("mes"),
        F.dayofmonth("fecha").alias("dia"),
        # dayofweek: 1 = domingo ... 7 = sábado. El contrato pide 1 = lunes ... 7 = domingo.
        (((F.dayofweek("fecha") + 5) % 7) + 1).alias("dia_semana"),
        F.date_format("fecha", "yyyy-MM").alias("anio_mes"),
    )


def _scd1(actual, nuevas, clave_negocio, clave_sustituta, columnas):
    """Sobrescribe atributos conservando la clave sustituta de cada clave de negocio.

    Las claves de negocio que dejan de venir en la foto se conservan: un hecho
    viejo puede seguir apuntando a ellas.
    """
    claves = actual.select(clave_negocio, clave_sustituta)
    conocidas = nuevas.join(claves, clave_negocio, "inner")
    desconocidas = nuevas.join(claves, clave_negocio, "left_anti")
    ausentes = actual.join(nuevas.select(clave_negocio), clave_negocio, "left_anti")

    maximo = actual.agg(F.coalesce(F.max(clave_sustituta), F.lit(0)).alias("m")).first()["m"]
    orden = Window.orderBy(clave_negocio)
    nuevas_claves = desconocidas.withColumn(
        clave_sustituta, (F.row_number().over(orden) + F.lit(maximo)).cast(LongType())
    )
    return (
        conocidas.select(columnas)
        .unionByName(nuevas_claves.select(columnas))
        .unionByName(ausentes.select(columnas))
    )


def aplicar_clinicas(actual, foto):
    nuevas = foto.filter(F.col("id").isNotNull()).select(
        F.col("id").alias("clinic_id"),
        F.col("name").alias("nombre"),
        F.col("timezone").alias("zona_horaria"),
    )
    return _scd1(actual, nuevas, "clinic_id", "clinica_sk", esquemas.DIM_CLINICA.fieldNames())


def aplicar_servicios(actual, foto):
    nuevas = foto.filter(F.col("id").isNotNull()).select(
        F.col("id").alias("service_id"),
        "clinic_id",
        F.col("name").alias("nombre"),
        F.col("duration_minutes").alias("duracion_minutos"),
        F.col("specialty").alias("especialidad"),
        F.col("active").alias("activo"),
    )
    return _scd1(actual, nuevas, "service_id", "servicio_sk", esquemas.DIM_SERVICIO.fieldNames())


def aplicar_profesionales(actual, foto):
    """Delegado al SCD2 de profesional (`spark/jobs/scd2_profesional.py`)."""
    return aplicar_instantanea(actual, foto.filter(F.col("id").isNotNull()))


def profesional_vigente(citas, dim_profesional):
    """Versión del profesional vigente en `creada_en` (instante de negocio del contrato).

    Intervalos semiabiertos [vigente_desde, vigente_hasta): una cita creada
    justo en el instante del cambio toma la versión nueva.
    """
    d = dim_profesional.select(
        F.col("practitioner_id").alias("_pid"),
        F.col("profesional_sk").alias("_profesional_sk"),
        "vigente_desde",
        "vigente_hasta",
    )
    condicion = (
        (citas["practitioner_id"] == d["_pid"])
        & (citas["creada_en"] >= d["vigente_desde"])
        & (citas["creada_en"] < d["vigente_hasta"])
    )
    return citas.join(d, condicion, "left").drop("_pid", "vigente_desde", "vigente_hasta")
