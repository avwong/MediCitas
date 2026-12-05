"""Pruebas de los cuatro indicadores (Spark SQL) contra el conjunto de control.

Requisitos que cubre: E2-9 (indicadores, denominador nulo como "sin datos") y CA6.
Resultado esperado: datos/control/esperado/indicadores.csv (calculado a mano).

La tabla de hechos de prueba sale de esperado/hechos.csv: se le agregan las
claves sustitutas con los mismos nombres y relaciones del contrato 2, de modo
que las consultas de superset/consultas/ corren sin cambios sobre el warehouse
real. Las comparaciones usan claves de negocio, nunca claves sustitutas.
"""

from pathlib import Path

import pytest
from pyspark.sql import Window
from pyspark.sql import functions as F
from pyspark.sql.types import (
    BooleanType,
    DoubleType,
    IntegerType,
    LongType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

RAIZ = Path(__file__).resolve().parents[2]
CONSULTAS = RAIZ / "superset" / "consultas"

DEMO = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
SUR = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
MORA = "c1c1c1c1-0000-4000-8000-000000000002"
PEDIATRICA = "d1d1d1d1-0000-4000-8000-000000000003"

ESQUEMA_HECHOS = StructType(
    [
        StructField("appointment_id", StringType()),
        StructField("clinic_id", StringType()),
        StructField("practitioner_id", StringType()),
        StructField("profesional_vigente_desde", TimestampType()),
        StructField("especialidad_profesional", StringType()),
        StructField("service_id", StringType()),
        StructField("estado", StringType()),
        StructField("cita_original_id", StringType()),
        StructField("mes_atencion", StringType()),
        StructField("anticipacion_horas", DoubleType()),
        StructField("version_aplicada", IntegerType()),
    ]
)
ESQUEMA_DIM_PROFESIONAL = StructType(
    [
        StructField("practitioner_id", StringType()),
        StructField("clinic_id", StringType()),
        StructField("nombre", StringType()),
        StructField("especialidad", StringType()),
        StructField("vigente_desde", TimestampType()),
        StructField("vigente_hasta", TimestampType()),
        StructField("es_actual", BooleanType()),
    ]
)
ESQUEMA_CLINICAS = StructType(
    [StructField("id", StringType()), StructField("name", StringType()), StructField("timezone", StringType())]
)
ESQUEMA_SERVICIOS = StructType(
    [
        StructField("id", StringType()),
        StructField("clinic_id", StringType()),
        StructField("name", StringType()),
        StructField("duration_minutes", IntegerType()),
        StructField("specialty", StringType()),
        StructField("active", BooleanType()),
    ]
)
ESQUEMA_ESPERADO = StructType(
    [
        StructField("clinic_id", StringType()),
        StructField("mes_atencion", StringType()),
        StructField("booked", LongType()),
        StructField("attended", LongType()),
        StructField("no_show", LongType()),
        StructField("cancelled", LongType()),
        StructField("rescheduled", LongType()),
        StructField("ausentismo", DoubleType()),
        StructField("cancelacion", DoubleType()),
        StructField("anticipacion_promedio_horas", DoubleType()),
    ]
)


def _con_clave(df, nombre_clave, *orden):
    return df.withColumn(nombre_clave, F.row_number().over(Window.orderBy(*orden)).cast(LongType()))


@pytest.fixture(scope="module")
def tablas(spark, leer_csv):
    """Registra fact_cita y las dimensiones con la forma del contrato 2."""
    clinicas = _con_clave(
        leer_csv("entrada/clinicas.csv", ESQUEMA_CLINICAS).select(
            F.col("id").alias("clinic_id"), F.col("name").alias("nombre"), F.col("timezone").alias("zona_horaria")
        ),
        "clinica_sk",
        "clinic_id",
    )
    servicios = _con_clave(
        leer_csv("entrada/servicios.csv", ESQUEMA_SERVICIOS).select(
            F.col("id").alias("service_id"), "clinic_id", F.col("name").alias("nombre")
        ),
        "servicio_sk",
        "service_id",
    )
    profesionales = _con_clave(
        leer_csv("esperado/dim_profesional.csv", ESQUEMA_DIM_PROFESIONAL),
        "profesional_sk",
        "practitioner_id",
        "vigente_desde",
    )
    hechos = leer_csv("esperado/hechos.csv", ESQUEMA_HECHOS)
    fact = (
        hechos.join(clinicas.select("clinic_id", "clinica_sk"), "clinic_id")
        .join(servicios.select("service_id", "servicio_sk"), "service_id")
        .join(
            profesionales.select("practitioner_id", "vigente_desde", "profesional_sk"),
            (hechos["practitioner_id"] == profesionales["practitioner_id"])
            & (hechos["profesional_vigente_desde"] == profesionales["vigente_desde"]),
        )
        .select(
            hechos["appointment_id"],
            hechos["clinic_id"],
            "clinica_sk",
            "profesional_sk",
            "servicio_sk",
            hechos["estado"],
            hechos["mes_atencion"],
            hechos["anticipacion_horas"],
        )
    )
    assert fact.count() == 23, "la tabla de hechos de prueba debe tener las 23 citas del control"
    for nombre, df in [
        ("fact_cita", fact),
        ("dim_clinica", clinicas),
        ("dim_profesional", profesionales),
        ("dim_servicio", servicios),
    ]:
        df.createOrReplaceTempView(nombre)
    return fact


@pytest.fixture(scope="module")
def esperado(leer_csv):
    return {(r["clinic_id"], r["mes_atencion"]): r.asDict() for r in leer_csv("esperado/indicadores.csv", ESQUEMA_ESPERADO).collect()}


def ejecutar(spark, archivo):
    return spark.sql((CONSULTAS / archivo).read_text(encoding="utf-8"))


def por_nivel(df, nivel):
    return df.filter(F.col("nivel") == nivel)


def igual(obtenido, esperado, tolerancia=1e-6):
    """Compara números con tolerancia; NULL solo es igual a NULL (nunca a 0)."""
    if esperado is None or obtenido is None:
        return esperado is None and obtenido is None
    return abs(obtenido - esperado) <= tolerancia


# --------------------------------------------------------------------------
# a) Citas por estado
# --------------------------------------------------------------------------


def test_citas_por_estado_coincide_con_el_esperado(spark, tablas, esperado):
    filas = por_nivel(ejecutar(spark, "01_citas_por_estado.sql"), "clinica").collect()
    assert len(filas) == len(esperado) == 8
    for f in filas:
        e = esperado[(f["clinic_id"], f["mes_atencion"])]
        for estado in ["booked", "attended", "no_show", "cancelled", "rescheduled"]:
            assert f[estado] == e[estado], (f["clinic_id"], f["mes_atencion"], estado)
        assert f["total"] == sum(e[x] for x in ["booked", "attended", "no_show", "cancelled", "rescheduled"])


def test_reprogramada_es_un_estado_independiente(spark, tablas):
    filas = {(f["clinic_id"], f["mes_atencion"]): f for f in por_nivel(ejecutar(spark, "01_citas_por_estado.sql"), "clinica").collect()}
    assert filas[(DEMO, "2026-11")]["rescheduled"] == 1
    assert filas[(DEMO, "2026-11")]["cancelled"] == 2  # la reprogramada no se suma a las canceladas
    assert filas[(SUR, "2027-01")]["rescheduled"] == 1 and filas[(SUR, "2027-01")]["cancelled"] == 0


# --------------------------------------------------------------------------
# b) Ausentismo
# --------------------------------------------------------------------------


def test_ausentismo_coincide_y_denominador_cero_es_nulo(spark, tablas, esperado):
    filas = por_nivel(ejecutar(spark, "02_ausentismo.sql"), "clinica").collect()
    assert len(filas) == 8
    nulos = 0
    for f in filas:
        e = esperado[(f["clinic_id"], f["mes_atencion"])]
        assert igual(f["ausentismo"], e["ausentismo"]), (f["clinic_id"], f["mes_atencion"])
        if f["denominador"] == 0:
            assert f["ausentismo"] is None  # sin datos, no un cero engañoso
            nulos += 1
    assert nulos == 4  # Demo 2026-12, Norte 2026-12, Sur 2027-01 y Sur 2027-02


# --------------------------------------------------------------------------
# c) Cancelación
# --------------------------------------------------------------------------


def test_cancelacion_coincide_y_excluye_reprogramadas(spark, tablas, esperado):
    filas = por_nivel(ejecutar(spark, "03_cancelacion.sql"), "clinica").collect()
    assert len(filas) == 8
    for f in filas:
        e = esperado[(f["clinic_id"], f["mes_atencion"])]
        assert igual(f["cancelacion"], e["cancelacion"]), (f["clinic_id"], f["mes_atencion"])
    # Sur 2027-01 solo tiene una reprogramada: denominador 0 -> NULL
    sur = [f for f in filas if f["clinic_id"] == SUR and f["mes_atencion"] == "2027-01"][0]
    assert sur["denominador"] == 0 and sur["cancelacion"] is None


# --------------------------------------------------------------------------
# d) Anticipación promedio
# --------------------------------------------------------------------------


def test_anticipacion_coincide_y_sin_citas_es_nulo(spark, tablas, esperado):
    filas = por_nivel(ejecutar(spark, "04_anticipacion.sql"), "clinica").collect()
    assert len(filas) == 8
    for f in filas:
        e = esperado[(f["clinic_id"], f["mes_atencion"])]
        assert igual(f["anticipacion_promedio_horas"], e["anticipacion_promedio_horas"]), (f["clinic_id"], f["mes_atencion"])
    sur = [f for f in filas if f["clinic_id"] == SUR and f["mes_atencion"] == "2027-01"][0]
    assert sur["citas_base"] == 0 and sur["anticipacion_promedio_horas"] is None


def test_la_anticipacion_ignora_las_reprogramadas(spark, tablas):
    # Demo 2026-11: con la reprogramada (#05, 147 h) el promedio no sería 145.0.
    f = [x for x in por_nivel(ejecutar(spark, "04_anticipacion.sql"), "clinica").collect() if x["clinic_id"] == DEMO and x["mes_atencion"] == "2026-11"][0]
    assert f["citas_base"] == 6  # 7 citas del mes menos la reprogramada
    assert igual(f["anticipacion_promedio_horas"], 145.0)


# --------------------------------------------------------------------------
# Desgloses por profesional y por servicio
# --------------------------------------------------------------------------


def test_desglose_por_profesional_calculado_a_mano(spark, tablas):
    """Dr. Mora, Demo 2026-11: #03 attended, #05 rescheduled, #06 attended, #08 cancelled."""
    f = [x for x in por_nivel(ejecutar(spark, "03_cancelacion.sql"), "profesional").collect() if x["practitioner_id"] == MORA and x["mes_atencion"] == "2026-11"][0]
    assert (f["canceladas"], f["denominador"]) == (1, 3)
    assert igual(f["cancelacion"], 1 / 3)
    a = [x for x in por_nivel(ejecutar(spark, "04_anticipacion.sql"), "profesional").collect() if x["practitioner_id"] == MORA and x["mes_atencion"] == "2026-11"][0]
    assert igual(a["anticipacion_promedio_horas"], (50 + 170 + 218) / 3)
    assert a["profesional"] == "Dr. Luis Mora"


def test_desglose_por_servicio_calculado_a_mano(spark, tablas):
    f = [x for x in por_nivel(ejecutar(spark, "02_ausentismo.sql"), "servicio").collect() if x["service_id"] == PEDIATRICA and x["mes_atencion"] == "2026-11"][0]
    assert (f["ausentes"], f["denominador"]) == (0, 2)
    assert igual(f["ausentismo"], 0.0)  # denominador 2: cero real, no "sin datos"
    assert f["servicio"] == "Consulta pediátrica"


@pytest.mark.parametrize("archivo", ["01_citas_por_estado.sql"])
@pytest.mark.parametrize("nivel", ["profesional", "servicio"])
def test_los_desgloses_suman_el_total_de_la_clinica(spark, tablas, archivo, nivel):
    df = ejecutar(spark, archivo)
    total = {(r["clinic_id"], r["mes_atencion"]): r["total"] for r in por_nivel(df, "clinica").collect()}
    suma = {
        (r["clinic_id"], r["mes_atencion"]): r["s"]
        for r in por_nivel(df, nivel).groupBy("clinic_id", "mes_atencion").agg(F.sum("total").alias("s")).collect()
    }
    assert suma == total


def test_un_profesional_con_dos_versiones_aparece_una_sola_vez(spark, tablas):
    filas = [x for x in por_nivel(ejecutar(spark, "01_citas_por_estado.sql"), "profesional").collect() if x["practitioner_id"] == MORA]
    meses = [x["mes_atencion"] for x in filas]
    assert len(meses) == len(set(meses))
    # Sus citas de Pediatría (2026-11) y de Medicina general (2026-12) suman las 5 citas de Mora.
    assert sum(x["total"] for x in filas) == 5


@pytest.mark.parametrize(
    "archivo",
    ["01_citas_por_estado.sql", "02_ausentismo.sql", "03_cancelacion.sql", "04_anticipacion.sql"],
)
def test_cada_nivel_solo_trae_su_propio_nombre(spark, tablas, archivo):
    """En `clinica` no hay profesional ni servicio; en `profesional` no hay servicio; y al revés."""
    df = ejecutar(spark, archivo)
    assert por_nivel(df, "clinica").filter(F.col("profesional").isNotNull() | F.col("servicio").isNotNull()).count() == 0
    assert por_nivel(df, "profesional").filter(F.col("servicio").isNotNull() | F.col("profesional").isNull()).count() == 0
    assert por_nivel(df, "servicio").filter(F.col("profesional").isNotNull() | F.col("servicio").isNull()).count() == 0


# --------------------------------------------------------------------------
# Periodos vacíos y filtros
# --------------------------------------------------------------------------


def test_un_periodo_vacio_no_devuelve_filas(spark, tablas):
    df = por_nivel(ejecutar(spark, "02_ausentismo.sql"), "clinica")
    assert df.filter(F.col("mes_atencion") == "2030-01").count() == 0


def test_filtrar_por_clinica_no_incluye_otras(spark, tablas):
    df = ejecutar(spark, "01_citas_por_estado.sql").filter(F.col("clinic_id") == DEMO)
    assert df.filter(F.col("clinic_id") != DEMO).count() == 0
    assert por_nivel(df, "clinica").agg(F.sum("total")).first()[0] == 9
