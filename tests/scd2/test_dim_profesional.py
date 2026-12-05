"""Pruebas del SCD2 de `dim_profesional` contra el conjunto de control.

Requisitos que cubre: módulo adicional SCD2 (enunciado, sección 5) y E2-7.
Resultado esperado: datos/control/esperado/dim_profesional.csv (calculado a mano).
Las comparaciones se hacen por clave de negocio (practitioner_id + vigente_desde),
nunca por la clave sustituta, como pide el contrato 3.
"""

from datetime import datetime, timezone

import pytest
from pyspark.sql import functions as F
from pyspark.sql.types import (
    BooleanType,
    IntegerType,
    StringType,
    StructField,
    StructType,
    TimestampType,
)

from scd2_profesional import (
    ESQUEMA_DIM_PROFESIONAL,
    ESQUEMA_PRACTITIONERS,
    aplicar_instantanea,
    dimension_vacia,
    versiones_solapadas,
)

FIN = datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone.utc)
INICIO = datetime(1900, 1, 1, tzinfo=timezone.utc)
CAMBIO_MORA = datetime(2026, 11, 25, 15, 0, 0, tzinfo=timezone.utc)
MORA = "c1c1c1c1-0000-4000-8000-000000000002"

ESQUEMA_ESPERADO = StructType(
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

ESQUEMA_CITAS = StructType(
    [
        StructField("id", StringType()),
        StructField("clinic_id", StringType()),
        StructField("practitioner_id", StringType()),
        StructField("service_id", StringType()),
        StructField("starts_at", TimestampType()),
        StructField("ends_at", TimestampType()),
        StructField("status", StringType()),
        StructField("rescheduled_from_id", StringType()),
        StructField("created_at", TimestampType()),
        StructField("closed_at", TimestampType()),
        StructField("version", IntegerType()),
        StructField("updated_at", TimestampType()),
    ]
)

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
        StructField("anticipacion_horas", StringType()),
        StructField("version_aplicada", IntegerType()),
    ]
)

COLUMNAS_NEGOCIO = [
    "practitioner_id",
    "clinic_id",
    "nombre",
    "especialidad",
    "vigente_desde",
    "vigente_hasta",
    "es_actual",
]


# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------


@pytest.fixture()
def lote1(leer_csv):
    return leer_csv("entrada/profesionales_lote1.csv", ESQUEMA_PRACTITIONERS)


@pytest.fixture()
def lote2(leer_csv):
    return leer_csv("entrada/profesionales_lote2.csv", ESQUEMA_PRACTITIONERS)


@pytest.fixture()
def esperado(leer_csv):
    return leer_csv("esperado/dim_profesional.csv", ESQUEMA_ESPERADO)


def filas_de_negocio(df):
    """Filas sin la clave sustituta, ordenadas por clave de negocio."""
    filas = df.select(COLUMNAS_NEGOCIO).orderBy("practitioner_id", "vigente_desde").collect()
    return [tuple(f) for f in filas]


def filas_con_clave(df):
    """Filas completas (con clave sustituta), para comprobar idempotencia exacta."""
    filas = df.orderBy("practitioner_id", "vigente_desde").collect()
    return [tuple(f) for f in filas]


def cargar_dos_lotes(spark, lote1, lote2):
    d1 = aplicar_instantanea(dimension_vacia(spark), lote1)
    d2 = aplicar_instantanea(d1, lote2)
    return d1, d2


# --------------------------------------------------------------------------
# Carga inicial
# --------------------------------------------------------------------------


def test_carga_inicial_una_version_por_profesional(spark, lote1):
    dim = aplicar_instantanea(dimension_vacia(spark), lote1)
    filas = dim.collect()
    assert len(filas) == 6
    for f in filas:
        assert f["vigente_desde"] == INICIO.replace(tzinfo=None) or f["vigente_desde"] == INICIO
        assert f["vigente_hasta"] == FIN.replace(tzinfo=None) or f["vigente_hasta"] == FIN
        assert f["es_actual"] is True


# --------------------------------------------------------------------------
# Resultado esperado a mano
# --------------------------------------------------------------------------


def test_coincide_con_el_esperado(spark, lote1, lote2, esperado):
    _, d2 = cargar_dos_lotes(spark, lote1, lote2)
    assert filas_de_negocio(d2) == filas_de_negocio(esperado)


def test_mora_tiene_dos_versiones_consecutivas(spark, lote1, lote2):
    _, d2 = cargar_dos_lotes(spark, lote1, lote2)
    v = d2.filter(F.col("practitioner_id") == MORA).orderBy("vigente_desde").collect()
    assert [x["especialidad"] for x in v] == ["Pediatría", "Medicina general"]
    assert [x["es_actual"] for x in v] == [False, True]
    # La versión nueva empieza exactamente donde termina la anterior.
    assert v[0]["vigente_hasta"] == v[1]["vigente_desde"]
    assert v[1]["vigente_desde"].replace(tzinfo=timezone.utc) == CAMBIO_MORA


# --------------------------------------------------------------------------
# Integridad: sin solapes, una sola versión actual, claves sustitutas
# --------------------------------------------------------------------------


def test_sin_solapes_ni_huecos(spark, lote1, lote2):
    _, d2 = cargar_dos_lotes(spark, lote1, lote2)
    assert versiones_solapadas(d2).count() == 0


def test_una_sola_version_actual_por_profesional(spark, lote1, lote2):
    _, d2 = cargar_dos_lotes(spark, lote1, lote2)
    por_profesional = d2.groupBy("practitioner_id").agg(
        F.sum(F.col("es_actual").cast("int")).alias("actuales"),
        F.max("vigente_hasta").alias("ultimo_hasta"),
    )
    assert [r["actuales"] for r in por_profesional.collect()] == [1] * 6
    # La versión actual es la que llega hasta 9999-12-31.
    actual = d2.filter("es_actual")
    assert actual.filter(F.year("vigente_hasta") != 9999).count() == 0


def test_claves_sustitutas_unicas_y_estables(spark, lote1, lote2):
    d1, d2 = cargar_dos_lotes(spark, lote1, lote2)
    # Únicas: una clave por versión.
    assert d2.select("profesional_sk").distinct().count() == d2.count() == 7
    # Estables: las versiones que ya existían conservan su clave tras el cambio.
    claves1 = {(r["practitioner_id"], r["vigente_desde"]): r["profesional_sk"] for r in d1.collect()}
    claves2 = {(r["practitioner_id"], r["vigente_desde"]): r["profesional_sk"] for r in d2.collect()}
    for clave, sk in claves1.items():
        assert claves2[clave] == sk
    # La versión nueva recibe una clave que nunca se había usado.
    nuevas = set(claves2.values()) - set(claves1.values())
    assert len(nuevas) == 1 and min(nuevas) > max(claves1.values())


# --------------------------------------------------------------------------
# Idempotencia y orden
# --------------------------------------------------------------------------


def test_repetir_el_cambio_no_crea_otra_version(spark, lote1, lote2):
    _, d2 = cargar_dos_lotes(spark, lote1, lote2)
    d2_repetida = aplicar_instantanea(d2, lote2)
    assert d2_repetida.count() == 7
    # Idéntica, incluidas las claves sustitutas.
    assert filas_con_clave(d2_repetida) == filas_con_clave(d2)


def test_repetir_varias_veces_el_lote_inicial(spark, lote1):
    d1 = aplicar_instantanea(dimension_vacia(spark), lote1)
    d1b = aplicar_instantanea(aplicar_instantanea(d1, lote1), lote1)
    assert filas_con_clave(d1b) == filas_con_clave(d1)


def test_una_foto_vieja_no_revierte_el_cambio(spark, lote1, lote2):
    """Límite declarado: un cambio con updated_at no posterior a la versión vigente se ignora."""
    _, d2 = cargar_dos_lotes(spark, lote1, lote2)
    # Llega otra vez la foto del lote 1 (Mora = Pediatría, updated_at 2026-10-01).
    d3 = aplicar_instantanea(d2, lote1)
    assert filas_con_clave(d3) == filas_con_clave(d2)


def test_cambio_de_nombre_no_genera_version(spark, lote1):
    d1 = aplicar_instantanea(dimension_vacia(spark), lote1)
    renombrado = lote1.withColumn(
        "display_name",
        F.when(F.col("id") == MORA, F.lit("Dr. Luis Mora Vargas")).otherwise(F.col("display_name")),
    )
    d2 = aplicar_instantanea(d1, renombrado)
    assert d2.count() == 6
    mora = d2.filter(F.col("practitioner_id") == MORA).first()
    assert mora["nombre"] == "Dr. Luis Mora Vargas"
    assert mora["es_actual"] is True


def test_profesional_nuevo_en_un_lote_posterior(spark, lote1):
    d1 = aplicar_instantanea(dimension_vacia(spark), lote1)
    nuevo = lote1.limit(1).withColumn("id", F.lit("c1c1c1c1-0000-4000-8000-0000000000ff"))
    d2 = aplicar_instantanea(d1, lote1.unionByName(nuevo))
    assert d2.count() == 7
    fila = d2.filter(F.col("practitioner_id") == "c1c1c1c1-0000-4000-8000-0000000000ff").first()
    assert fila["vigente_desde"].replace(tzinfo=timezone.utc) == INICIO


def test_profesional_que_no_viene_en_la_foto_se_conserva(spark, lote1, lote2):
    d1 = aplicar_instantanea(dimension_vacia(spark), lote1)
    d2 = aplicar_instantanea(d1, lote2.filter(F.col("id") == MORA))
    assert d2.count() == 7
    assert d2.filter("es_actual").count() == 6


# --------------------------------------------------------------------------
# Persistencia en Parquet (la dimensión se guarda y se retoma desde archivo)
# --------------------------------------------------------------------------


def test_ciclo_completo_con_parquet(spark, lote1, lote2, tmp_path):
    ruta1 = str(tmp_path / "dim_tras_lote1")
    ruta2 = str(tmp_path / "dim_tras_lote2")
    ruta3 = str(tmp_path / "dim_tras_repetir")

    aplicar_instantanea(dimension_vacia(spark), lote1).write.parquet(ruta1)
    leida1 = spark.read.schema(ESQUEMA_DIM_PROFESIONAL).parquet(ruta1)

    aplicar_instantanea(leida1, lote2).write.parquet(ruta2)
    leida2 = spark.read.schema(ESQUEMA_DIM_PROFESIONAL).parquet(ruta2)

    aplicar_instantanea(leida2, lote2).write.parquet(ruta3)
    leida3 = spark.read.schema(ESQUEMA_DIM_PROFESIONAL).parquet(ruta3)

    assert leida2.count() == 7
    assert filas_con_clave(leida3) == filas_con_clave(leida2)


# --------------------------------------------------------------------------
# Instante de negocio: cada cita conserva la versión de su creación
# --------------------------------------------------------------------------


def _citas_finales(leer_csv):
    """Último estado de cada cita válida de ambos lotes (mayor versión gana)."""
    c1 = leer_csv("entrada/citas_lote1.csv", ESQUEMA_CITAS)
    c2 = leer_csv("entrada/citas_lote2.csv", ESQUEMA_CITAS)
    hechos = leer_csv("esperado/hechos.csv", ESQUEMA_HECHOS)
    from pyspark.sql import Window

    orden = Window.partitionBy("id").orderBy(F.col("version").desc())
    finales = (
        c1.unionByName(c2)
        .withColumn("n", F.row_number().over(orden))
        .filter("n = 1")
        .join(hechos.select(F.col("appointment_id").alias("id")), "id", "inner")  # solo las válidas
    )
    return finales, hechos


def asociar(citas, dim):
    """Cruce de referencia: la versión cuyo intervalo [desde, hasta) contiene created_at."""
    return citas.join(
        dim,
        (citas["practitioner_id"] == dim["practitioner_id"])
        & (citas["created_at"] >= dim["vigente_desde"])
        & (citas["created_at"] < dim["vigente_hasta"]),
        "inner",
    ).select(
        citas["id"].alias("appointment_id"),
        dim["especialidad"],
        dim["vigente_desde"],
    )


def test_cada_cita_conserva_su_version_historica(spark, lote1, lote2, leer_csv):
    _, d2 = cargar_dos_lotes(spark, lote1, lote2)
    finales, hechos = _citas_finales(leer_csv)
    asociadas = asociar(finales, d2)

    # Cada cita cae en exactamente una versión (sin solapes, sin huecos).
    assert asociadas.count() == finales.count() == 23

    obtenido = {r["appointment_id"]: (r["especialidad"], r["vigente_desde"]) for r in asociadas.collect()}
    esperado = {
        r["appointment_id"]: (r["especialidad_profesional"], r["profesional_vigente_desde"])
        for r in hechos.collect()
    }
    assert obtenido == esperado


def test_actualizar_el_estado_no_mueve_la_cita_de_version(spark, lote1, lote2, leer_csv):
    """#06 y #08 se actualizan en el lote 2 (después del cambio de Mora) y siguen en Pediatría."""
    _, d2 = cargar_dos_lotes(spark, lote1, lote2)
    finales, _ = _citas_finales(leer_csv)
    asociadas = {r["appointment_id"]: r["especialidad"] for r in asociar(finales, d2).collect()}
    assert asociadas["a9a9a9a9-0000-4000-8000-000000000006"] == "Pediatría"
    assert asociadas["a9a9a9a9-0000-4000-8000-000000000008"] == "Pediatría"
    assert asociadas["a9a9a9a9-0000-4000-8000-000000000009"] == "Medicina general"


def test_frontera_exacta_del_cambio(spark, lote1, lote2):
    """created_at igual al cambio pertenece a la versión nueva (inicio inclusivo, fin exclusivo)."""
    _, d2 = cargar_dos_lotes(spark, lote1, lote2)
    citas = spark.createDataFrame(
        [
            ("justo_antes", MORA, datetime(2026, 11, 25, 14, 59, 59, tzinfo=timezone.utc)),
            ("justo_en_el_cambio", MORA, CAMBIO_MORA),
        ],
        "id string, practitioner_id string, created_at timestamp",
    )
    res = {r["appointment_id"]: r["especialidad"] for r in asociar(citas, d2).collect()}
    assert res == {"justo_antes": "Pediatría", "justo_en_el_cambio": "Medicina general"}
