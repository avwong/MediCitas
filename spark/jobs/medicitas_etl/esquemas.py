"""Esquemas explícitos del lote crudo (contrato 1) y del warehouse (contrato 2).

Ningún job infiere tipos: todo lo que se lee o se escribe pasa por estos
esquemas (E2-5). Los nombres del crudo siguen al OLTP; los del warehouse van
en español, `snake_case` y sin tildes (contrato 4).
"""

from pyspark.sql.types import (
    BooleanType,
    DateType,
    DoubleType,
    IntegerType,
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

BASE = "medicitas_dw"

ESTADOS = ("booked", "attended", "no_show", "cancelled", "rescheduled")


def _esquema(*campos):
    return StructType([StructField(nombre, tipo, nulo) for nombre, tipo, nulo in campos])


# ---------------------------------------------------------------------------
# Contrato 1: lote crudo. Se declaran anulables a propósito: un registro con un
# campo vacío no debe romper la lectura, sino ir a cuarentena con su motivo.
# ---------------------------------------------------------------------------

CRUDO = {
    "appointments": _esquema(
        ("id", StringType(), True),
        ("clinic_id", StringType(), True),
        ("practitioner_id", StringType(), True),
        ("service_id", StringType(), True),
        ("starts_at", TimestampType(), True),
        ("ends_at", TimestampType(), True),
        ("status", StringType(), True),
        ("rescheduled_from_id", StringType(), True),
        ("created_at", TimestampType(), True),
        ("closed_at", TimestampType(), True),
        ("version", IntegerType(), True),
        ("updated_at", TimestampType(), True),
    ),
    "clinics": _esquema(
        ("id", StringType(), True),
        ("name", StringType(), True),
        ("timezone", StringType(), True),
    ),
    "practitioners": _esquema(
        ("id", StringType(), True),
        ("clinic_id", StringType(), True),
        ("display_name", StringType(), True),
        ("specialty", StringType(), True),
        ("active", BooleanType(), True),
        ("updated_at", TimestampType(), True),
    ),
    "services": _esquema(
        ("id", StringType(), True),
        ("clinic_id", StringType(), True),
        ("name", StringType(), True),
        ("duration_minutes", IntegerType(), True),
        ("specialty", StringType(), True),
        ("active", BooleanType(), True),
    ),
}

ENTIDADES = tuple(CRUDO)


# ---------------------------------------------------------------------------
# Contrato 2: warehouse.
# ---------------------------------------------------------------------------

FACT_CITA = _esquema(
    ("appointment_id", StringType(), False),
    ("clinic_id", StringType(), False),
    ("clinica_sk", LongType(), False),
    ("profesional_sk", LongType(), False),
    ("servicio_sk", LongType(), False),
    ("fecha_creacion_sk", IntegerType(), False),
    ("fecha_atencion_sk", IntegerType(), False),
    ("estado", StringType(), False),
    ("cita_original_id", StringType(), True),
    ("creada_en", TimestampType(), False),
    ("atencion_programada", TimestampType(), False),
    ("atencion_termina", TimestampType(), False),
    ("cerrada_en", TimestampType(), True),
    ("anticipacion_horas", DoubleType(), False),
    ("version_aplicada", IntegerType(), False),
    ("lote_id", StringType(), False),
    ("cargado_en", TimestampType(), False),
    # Columna de partición: va al final, como la deja Spark al particionar.
    ("mes_atencion", StringType(), False),
)

DIM_CLINICA = _esquema(
    ("clinica_sk", LongType(), False),
    ("clinic_id", StringType(), False),
    ("nombre", StringType(), False),
    ("zona_horaria", StringType(), False),
)

DIM_SERVICIO = _esquema(
    ("servicio_sk", LongType(), False),
    ("service_id", StringType(), False),
    ("clinic_id", StringType(), False),
    ("nombre", StringType(), False),
    ("duracion_minutos", IntegerType(), False),
    ("especialidad", StringType(), False),
    ("activo", BooleanType(), False),
)

DIM_FECHA = _esquema(
    ("fecha_sk", IntegerType(), False),
    ("fecha", DateType(), False),
    ("anio", IntegerType(), False),
    ("mes", IntegerType(), False),
    ("dia", IntegerType(), False),
    ("dia_semana", IntegerType(), False),
    ("anio_mes", StringType(), False),
)

CTL_LOTE = _esquema(
    ("lote_id", StringType(), False),
    ("tipo", StringType(), False),
    ("ventana_desde", TimestampType(), True),
    ("ventana_hasta", TimestampType(), False),
    ("leidos", LongType(), False),
    ("invalidos", LongType(), False),
    ("duplicados", LongType(), False),
    ("obsoletos", LongType(), False),
    ("nuevos", LongType(), False),
    ("actualizados", LongType(), False),
    ("aplicados", LongType(), False),
    ("estado", StringType(), False),
    ("iniciado_en", TimestampType(), False),
    ("terminado_en", TimestampType(), True),
)

CTL_CUARENTENA = _esquema(
    ("lote_id", StringType(), False),
    ("entidad", StringType(), False),
    ("registro_id", StringType(), True),
    ("motivo_codigo", StringType(), False),
    ("motivo_detalle", StringType(), False),
    ("registro", StringType(), False),
    ("registrado_en", TimestampType(), False),
)

CTL_PUBLICACION = _esquema(
    ("lote_id", StringType(), False),
    ("particion", StringType(), False),
    ("estado", StringType(), False),
    ("actualizado_en", TimestampType(), False),
)

CTL_ESTADO_DW = _esquema(
    ("estado", StringType(), False),
    ("ultimo_lote_id", StringType(), True),
    ("ultima_carga_terminada_en", TimestampType(), True),
    ("actualizado_en", TimestampType(), False),
)
