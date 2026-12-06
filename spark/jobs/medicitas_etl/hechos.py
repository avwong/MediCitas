"""Calidad, deduplicación y control de versiones de las citas (E2-5, E2-8).

Reglas del contrato 2, sección 3.1: un registro entrante cambia el hecho solo
si su `version` es mayor que `version_aplicada`. Igual es un duplicado y menor
es obsoleto; en ambos casos no cambia nada. Así da lo mismo cuántas veces
llegue una cita, en qué lote o en qué orden.
"""

from pyspark.sql import Window
from pyspark.sql import functions as F

from . import esquemas
from .dimensiones import profesional_vigente

# Orden de evaluación de la cuarentena (contrato 4, sección 1.4): se registra el
# primer código que incumple el registro.
REGLAS = (
    ("ID_NULO", "id vacío"),
    ("CLINICA_NULA", "clinic_id vacío"),
    ("ESTADO_DESCONOCIDO", "status fuera de los cinco estados"),
    ("FECHA_INVALIDA", "starts_at, ends_at o created_at ausente o ilegible"),
    ("FIN_ANTES_DE_INICIO", "ends_at no es posterior a starts_at"),
    ("VERSION_INVALIDA", "version ausente o menor que 1"),
    ("CLINICA_INEXISTENTE", "la clínica no está en clinics del lote"),
    ("PROFESIONAL_INEXISTENTE", "el profesional no está en practitioners del lote"),
    ("SERVICIO_INEXISTENTE", "el servicio no está en services del lote"),
)


def _vacio(columna):
    return F.col(columna).isNull() | (F.trim(F.col(columna)) == "")


def separar_invalidas(citas, clinicas, profesionales, servicios, lote_id, ahora):
    """Devuelve (válidas, cuarentena). Ningún registro se descarta sin dejar rastro."""
    def ids(df, nombre):
        return df.filter(F.col("id").isNotNull()).select(F.col("id").alias(nombre)).distinct()

    marcadas = (
        citas.join(ids(clinicas, "_clinica"), citas["clinic_id"] == F.col("_clinica"), "left")
        .join(ids(profesionales, "_profesional"), citas["practitioner_id"] == F.col("_profesional"), "left")
        .join(ids(servicios, "_servicio"), citas["service_id"] == F.col("_servicio"), "left")
    )
    condiciones = {
        "ID_NULO": _vacio("id"),
        "CLINICA_NULA": _vacio("clinic_id"),
        "ESTADO_DESCONOCIDO": F.col("status").isNull() | ~F.col("status").isin(*esquemas.ESTADOS),
        "FECHA_INVALIDA": F.col("starts_at").isNull() | F.col("ends_at").isNull() | F.col("created_at").isNull(),
        "FIN_ANTES_DE_INICIO": F.col("ends_at") <= F.col("starts_at"),
        "VERSION_INVALIDA": F.col("version").isNull() | (F.col("version") < 1),
        "CLINICA_INEXISTENTE": F.col("_clinica").isNull(),
        "PROFESIONAL_INEXISTENTE": F.col("_profesional").isNull(),
        "SERVICIO_INEXISTENTE": F.col("_servicio").isNull(),
    }
    codigo = F.lit(None).cast("string")
    detalle = F.lit(None).cast("string")
    # Se arma de atrás hacia adelante para que gane la primera regla incumplida.
    for nombre, texto in reversed(REGLAS):
        codigo = F.when(condiciones[nombre], F.lit(nombre)).otherwise(codigo)
        detalle = F.when(condiciones[nombre], F.lit(texto)).otherwise(detalle)

    columnas = esquemas.CRUDO["appointments"].fieldNames()
    marcadas = marcadas.withColumn("_motivo", codigo).withColumn("_detalle", detalle)

    validas = marcadas.filter(F.col("_motivo").isNull()).select(columnas)
    cuarentena = marcadas.filter(F.col("_motivo").isNotNull()).select(
        F.lit(lote_id).alias("lote_id"),
        F.lit("appointments").alias("entidad"),
        F.col("id").alias("registro_id"),
        F.col("_motivo").alias("motivo_codigo"),
        F.col("_detalle").alias("motivo_detalle"),
        F.to_json(F.struct(*columnas), {"timestampFormat": "yyyy-MM-dd'T'HH:mm:ss.SSSSSSXXX"}).alias("registro"),
        F.lit(ahora).cast("timestamp").alias("registrado_en"),
    )
    return validas, cuarentena


def clasificar(validas, conocidas):
    """Clasifica cada registro válido: nuevo, actualizado, duplicado u obsoleto.

    `conocidas` tiene (appointment_id, version_aplicada) del warehouse y de los
    lotes anteriores de la misma selección. Dentro del lote gana la versión más
    alta de cada cita; las copias con la misma versión son duplicados y las de
    versión menor, obsoletas.
    """
    orden = Window.partitionBy("id").orderBy(F.col("version").desc(), F.col("updated_at").desc())
    con_rango = (
        validas.withColumn("_rango", F.row_number().over(orden))
        .withColumn("_maxima", F.max("version").over(Window.partitionBy("id")))
    )
    perdedoras = con_rango.filter(F.col("_rango") > 1).select(
        F.when(F.col("version") == F.col("_maxima"), F.lit("duplicado")).otherwise(F.lit("obsoleto")).alias("clase")
    )
    candidatas = con_rango.filter(F.col("_rango") == 1).drop("_rango", "_maxima")
    con_previa = candidatas.join(
        conocidas.select(F.col("appointment_id").alias("id"), "version_aplicada"), "id", "left"
    )
    clase = (
        F.when(F.col("version_aplicada").isNull(), F.lit("nuevo"))
        .when(F.col("version") > F.col("version_aplicada"), F.lit("actualizado"))
        .when(F.col("version") == F.col("version_aplicada"), F.lit("duplicado"))
        .otherwise(F.lit("obsoleto"))
    )
    clasificadas = con_previa.withColumn("clase", clase)
    conteos = {
        fila["clase"]: fila["n"]
        for fila in clasificadas.select("clase").unionByName(perdedoras).groupBy("clase").agg(F.count("*").alias("n")).collect()
    }
    aplicables = clasificadas.filter(F.col("clase").isin("nuevo", "actualizado")).drop("version_aplicada")
    return aplicables, conteos


def construir_filas(aplicables, previas, dim_clinica, dim_servicio, dim_profesional, lote_id, ahora):
    """Convierte las citas aplicables en filas de `fact_cita`.

    Una cita ya conocida conserva su `profesional_sk` (contrato 2, regla 4):
    cambiar de estado no la mueve a la versión actual del profesional. Una
    cita nueva toma la versión vigente en `creada_en`.
    """
    zonas = dim_clinica.select("clinic_id", "clinica_sk", "zona_horaria")
    citas = (
        aplicables.select(
            F.col("id").alias("appointment_id"),
            "clinic_id",
            "practitioner_id",
            "service_id",
            F.col("status").alias("estado"),
            F.col("rescheduled_from_id").alias("cita_original_id"),
            F.col("created_at").alias("creada_en"),
            F.col("starts_at").alias("atencion_programada"),
            F.col("ends_at").alias("atencion_termina"),
            F.col("closed_at").alias("cerrada_en"),
            F.col("version").alias("version_aplicada"),
        )
        .join(zonas, "clinic_id", "left")
        .join(dim_servicio.select("service_id", "servicio_sk"), "service_id", "left")
        .join(
            previas.select(
                "appointment_id",
                F.col("profesional_sk").alias("_sk_previo"),
                F.col("mes_atencion").alias("mes_anterior"),
            ),
            "appointment_id",
            "left",
        )
    )
    citas = profesional_vigente(citas, dim_profesional)
    local_creacion = F.from_utc_timestamp("creada_en", F.col("zona_horaria"))
    local_atencion = F.from_utc_timestamp("atencion_programada", F.col("zona_horaria"))
    horas = (F.col("atencion_programada").cast("double") - F.col("creada_en").cast("double")) / 3600.0
    filas = citas.select(
        "appointment_id",
        "clinic_id",
        "clinica_sk",
        F.coalesce("_sk_previo", "_profesional_sk").alias("profesional_sk"),
        "servicio_sk",
        F.date_format(local_creacion, "yyyyMMdd").cast("int").alias("fecha_creacion_sk"),
        F.date_format(local_atencion, "yyyyMMdd").cast("int").alias("fecha_atencion_sk"),
        "estado",
        "cita_original_id",
        "creada_en",
        "atencion_programada",
        "atencion_termina",
        "cerrada_en",
        F.round(horas, 6).alias("anticipacion_horas"),
        "version_aplicada",
        F.lit(lote_id).alias("lote_id"),
        F.lit(ahora).cast("timestamp").alias("cargado_en"),
        F.date_format(local_atencion, "yyyy-MM").alias("mes_atencion"),
        "mes_anterior",
    )
    return filas
