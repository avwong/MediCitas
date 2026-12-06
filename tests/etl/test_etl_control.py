"""Pruebas del ETL y la publicación contra el conjunto de control (contrato 3).

Cubren E2-4, E2-5, E2-7 y E2-8, y los criterios CA3 (repetición), CA4
(publicación interrumpida) y CA5 (cuarentena y orden por versión). Los
resultados esperados vienen de `datos/control/` (calculados a mano, no por
este código) y se comparan por clave de negocio, nunca por clave sustituta.
"""

import csv
import json

import pytest
from pyspark.sql import functions as F

from conftest import CONTROL, LOTE_1, LOTE_2, escribir_seleccion
from medicitas_etl import etapas, publicacion
from medicitas_etl.crudo import LoteInvalido

ESTADO_LOTES = {
    # leidos, invalidos, duplicados, obsoletos, aplicados, nuevos, actualizados (README §4)
    LOTE_1: (20, 2, 1, 0, 17, 17, 0),
    LOTE_2: (12, 2, 1, 1, 8, 6, 2),
}
CUARENTENA = {("a9a9a9a9-0000-4000-8000-000000000091", "CLINICA_NULA"),
              ("a9a9a9a9-0000-4000-8000-000000000092", "ESTADO_DESCONOCIDO"),
              ("a9a9a9a9-0000-4000-8000-000000000093", "FIN_ANTES_DE_INICIO"),
              ("a9a9a9a9-0000-4000-8000-000000000094", "PROFESIONAL_INEXISTENTE")}


def correr(ruta, interrumpir=None):
    """Las tres etapas en orden, como el DAG."""
    t = etapas.transformar(ruta)
    v = etapas.validar(ruta)
    c = etapas.cargar(ruta, interrumpir)
    return t, v, c


def esperado(nombre):
    with (CONTROL / "esperado" / nombre).open(encoding="utf-8") as archivo:
        return list(csv.DictReader(archivo))


def hechos_publicados(spark):
    """Hechos con los atributos de negocio del profesional, como `esperado/hechos.csv`."""
    filas = spark.sql("""
        SELECT f.appointment_id, f.clinic_id, p.practitioner_id,
               date_format(p.vigente_desde, "yyyy-MM-dd'T'HH:mm:ss'Z'") AS profesional_vigente_desde,
               p.especialidad AS especialidad_profesional, s.service_id, f.estado,
               coalesce(f.cita_original_id, '') AS cita_original_id, f.mes_atencion,
               f.anticipacion_horas, f.version_aplicada
        FROM medicitas_dw.fact_cita f
        JOIN medicitas_dw.dim_profesional p ON p.profesional_sk = f.profesional_sk
        JOIN medicitas_dw.dim_servicio s ON s.servicio_sk = f.servicio_sk
    """).collect()
    return {f["appointment_id"]: f.asDict() for f in filas}


def cargar_dos_lotes():
    correr(escribir_seleccion("corrida-1", [LOTE_1]))
    # Airflow en modo automático reenvía toda la cadena: el lote 1 se omite.
    return correr(escribir_seleccion("corrida-2", [LOTE_1, LOTE_2]))


def instantanea(spark):
    """Todo lo que un consumidor puede ver, para comparar antes y después."""
    tablas = {}
    for nombre in ("fact_cita", "dim_clinica", "dim_servicio", "dim_profesional", "ctl_cuarentena", "ctl_lote"):
        df = spark.table(f"medicitas_dw.{nombre}").drop("cargado_en")
        tablas[nombre] = sorted(json.dumps(f.asDict(), default=str, sort_keys=True) for f in df.collect())
    return tablas


def test_dos_lotes_reproducen_el_resultado_esperado(warehouse_limpio):
    spark = warehouse_limpio
    t, v, c = cargar_dos_lotes()
    assert t["lotes_omitidos"] == [LOTE_1] and t["lotes_procesados"] == [LOTE_2]
    assert (t["rows_read"], t["rows_rejected"], t["rows_valid"]) == (12, 2, 10)
    assert v == {"rows_valid": 8, "rows_rejected": 0}
    assert c["rows_applied"] == 8

    obtenidos = hechos_publicados(spark)
    filas = esperado("hechos.csv")
    assert len(obtenidos) == len(filas) == 23
    for fila in filas:
        real = obtenidos[fila["appointment_id"]]
        for columna in ("clinic_id", "practitioner_id", "profesional_vigente_desde", "especialidad_profesional",
                        "service_id", "estado", "cita_original_id", "mes_atencion"):
            assert real[columna] == fila[columna], (fila["appointment_id"], columna)
        assert real["anticipacion_horas"] == pytest.approx(float(fila["anticipacion_horas"]))
        assert real["version_aplicada"] == int(fila["version_aplicada"])

    particiones = [f[0] for f in spark.sql("SHOW PARTITIONS medicitas_dw.fact_cita_datos").collect()]
    assert particiones == [f"mes_atencion={m}" for m in ("2026-11", "2026-12", "2027-01", "2027-02")]


def test_scd2_y_dimensiones(warehouse_limpio):
    spark = warehouse_limpio
    cargar_dos_lotes()
    dim = {
        (f["practitioner_id"], f["vigente_desde"]): f
        for f in spark.sql("""
            SELECT practitioner_id, especialidad, es_actual,
                   date_format(vigente_desde, "yyyy-MM-dd'T'HH:mm:ss'Z'") AS vigente_desde,
                   date_format(vigente_hasta, "yyyy-MM-dd'T'HH:mm:ss'Z'") AS vigente_hasta
            FROM medicitas_dw.dim_profesional""").collect()
    }
    filas = esperado("dim_profesional.csv")
    assert len(dim) == len(filas) == 7
    for fila in filas:
        real = dim[(fila["practitioner_id"], fila["vigente_desde"])]
        assert real["especialidad"] == fila["especialidad"]
        assert real["vigente_hasta"] == fila["vigente_hasta"]
        assert real["es_actual"] == (fila["es_actual"] == "true")
    assert spark.table("medicitas_dw.dim_clinica").count() == 3
    assert spark.table("medicitas_dw.dim_servicio").count() == 8
    assert spark.table("medicitas_dw.dim_fecha").filter("fecha_sk = 20261130").first()["dia_semana"] == 1


def test_metricas_por_lote_y_cuarentena(warehouse_limpio):
    spark = warehouse_limpio
    cargar_dos_lotes()
    for fila in spark.table("medicitas_dw.ctl_lote").collect():
        obtenido = tuple(fila[c] for c in ("leidos", "invalidos", "duplicados", "obsoletos",
                                           "aplicados", "nuevos", "actualizados"))
        assert obtenido == ESTADO_LOTES[fila["lote_id"]]
        assert fila["estado"] == "COMPLETADO"
    cuarentena = {(f["registro_id"], f["motivo_codigo"]) for f in spark.table("medicitas_dw.ctl_cuarentena").collect()}
    assert cuarentena == CUARENTENA
    estado = spark.table("medicitas_dw.ctl_estado_dw").collect()
    assert len(estado) == 1 and estado[0]["estado"] == "DISPONIBLE" and estado[0]["ultimo_lote_id"] == LOTE_2


def test_version_atrasada_no_revierte_el_estado(warehouse_limpio):
    """#25 llega en el lote 2 con versión 1 (booked) y ya está aplicada la 2 (attended)."""
    cargar_dos_lotes()
    fila = warehouse_limpio.table("medicitas_dw.fact_cita").filter(
        F.col("appointment_id") == "a9a9a9a9-0000-4000-8000-000000000025").first()
    assert (fila["estado"], fila["version_aplicada"]) == ("attended", 2)


def test_repetir_el_lote_2_no_cambia_nada(warehouse_limpio):
    """CA3: reprocesar explícitamente un lote ya aplicado deja hechos e indicadores iguales."""
    spark = warehouse_limpio
    cargar_dos_lotes()
    antes = instantanea(spark)
    t, v, c = correr(escribir_seleccion("repetir-lote-2", [LOTE_2], modo="batch"))
    metricas = t["metricas_por_lote"][0]
    assert (metricas["leidos"], metricas["invalidos"], metricas["duplicados"], metricas["obsoletos"],
            metricas["aplicados"]) == (12, 2, 9, 1, 0)
    assert c["rows_applied"] == 0
    assert instantanea(spark) == antes


def test_reintentar_la_carga_reconoce_la_publicacion(warehouse_limpio):
    """Si Airflow pierde la respuesta de `load` y reintenta, no se publica dos veces."""
    spark = warehouse_limpio
    ruta = escribir_seleccion("reintento", [LOTE_1])
    _, _, primera = correr(ruta)
    antes = instantanea(spark)
    segunda = etapas.cargar(ruta)
    assert segunda["publication_id"] == primera["publication_id"]
    assert segunda["reconocida"] is True
    assert instantanea(spark) == antes


@pytest.mark.parametrize("paso", ["bloqueada", "particion-1", "particion-3", "antes-de-liberar"])
def test_publicacion_interrumpida_queda_bloqueada_y_se_recupera(warehouse_limpio, paso):
    """CA4: si la publicación muere a la mitad, nadie ve resultados parciales y la recuperación la completa."""
    spark = warehouse_limpio
    correr(escribir_seleccion("corrida-1", [LOTE_1]))
    hechos_lote_1 = hechos_publicados(spark)

    class Caida(Exception):
        pass

    def interrumpir(punto):
        if punto == paso:
            raise Caida(punto)

    ruta = escribir_seleccion("corrida-2", [LOTE_1, LOTE_2])
    etapas.transformar(ruta)
    etapas.validar(ruta)
    with pytest.raises(Caida):
        etapas.cargar(ruta, interrumpir)

    assert spark.table("medicitas_dw.ctl_estado_dw").first()["estado"] == "BLOQUEADO"
    with pytest.raises(Exception, match="publicacion o recuperacion en curso"):
        spark.table("medicitas_dw.fact_cita").count()
    with pytest.raises(Exception, match="publicacion o recuperacion en curso"):
        spark.table("medicitas_dw.dim_profesional").count()

    assert publicacion.recuperar(spark) == [etapas.id_publicacion_de(ruta)]
    hechos = hechos_publicados(spark)
    assert len(hechos) == 23
    # Ninguna cita ajena al lote desaparece y las del lote quedan como se esperaba.
    assert set(hechos_lote_1) <= set(hechos)
    assert {f["appointment_id"]: f["estado"] for f in esperado("hechos.csv")} == {
        k: v["estado"] for k, v in hechos.items()}
    assert spark.table("medicitas_dw.ctl_estado_dw").first()["estado"] == "DISPONIBLE"
    # El reintento de la tarea `load` reconoce la publicación ya completada.
    assert etapas.cargar(ruta)["reconocida"] is True


def test_caida_antes_de_bloquear_no_cambia_lo_visible(warehouse_limpio):
    spark = warehouse_limpio
    correr(escribir_seleccion("corrida-1", [LOTE_1]))
    antes = instantanea(spark)

    def interrumpir(punto):
        if punto == "preparada":
            raise RuntimeError("caída simulada")

    ruta = escribir_seleccion("corrida-2", [LOTE_1, LOTE_2])
    etapas.transformar(ruta)
    etapas.validar(ruta)
    with pytest.raises(RuntimeError):
        etapas.cargar(ruta, interrumpir)
    assert instantanea(spark) == antes
    assert etapas.cargar(ruta)["rows_applied"] == 8
    assert len(hechos_publicados(spark)) == 23


def test_lote_sin_manifiesto_completo_no_existe(warehouse_limpio):
    from conftest import DATOS

    (DATOS / "raw" / f"batch_id={LOTE_2}" / "_MANIFEST.json").unlink()
    with pytest.raises(LoteInvalido):
        etapas.transformar(escribir_seleccion("sin-manifiesto", [LOTE_1, LOTE_2]))


def test_conteo_distinto_al_manifiesto_se_rechaza(warehouse_limpio):
    from conftest import DATOS

    manifiesto = DATOS / "raw" / f"batch_id={LOTE_1}" / "_MANIFEST.json"
    datos = json.loads(manifiesto.read_text(encoding="utf-8"))
    datos["entities"]["appointments"]["row_count"] = 999
    manifiesto.write_text(json.dumps(datos), encoding="utf-8")
    with pytest.raises(LoteInvalido, match="999"):
        etapas.transformar(escribir_seleccion("conteo", [LOTE_1]))
