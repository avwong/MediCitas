"""Aislamiento entre clínicas en Superset (E2-10, CA7).

Usan cuentas RESTRINGIDAS de clínica, no la administradora: comprobar solo con
la administradora no demostraría nada. Cubren gráficos (datos del dataset),
consultas de datasets con parámetros manipulados, respuestas cacheadas, SQL Lab,
edición de objetos y acceso a otros dashboards.

Necesitan la pila levantada y estas variables (las de .env): SUPERSET_ADMIN_USER,
SUPERSET_ADMIN_PASSWORD y SUPERSET_CLINICA_{DEMO,NORTE,SUR}_PASSWORD.
"""

import csv
import os
import urllib.error
from pathlib import Path

import pytest

from cliente_superset import URL, Cliente

RAIZ = Path(__file__).resolve().parents[2]

CLINICAS = {
    "demo": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    "norte": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
    "sur": "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
}
VARIABLES = ["SUPERSET_ADMIN_USER", "SUPERSET_ADMIN_PASSWORD"] + [f"SUPERSET_CLINICA_{c.upper()}_PASSWORD" for c in CLINICAS]

pytestmark = pytest.mark.skipif(
    any(not os.environ.get(v) for v in VARIABLES), reason="faltan variables de entorno de Superset (ver .env)"
)

METRICAS = ["sum_booked", "sum_attended", "sum_no_show", "sum_cancelled", "sum_rescheduled",
            "tasa_ausentismo", "tasa_cancelacion", "anticipacion_horas"]
NIVEL_CLINICA = [{"col": "nivel", "op": "==", "val": "clinica"}]


@pytest.fixture(scope="module")
def admin():
    try:
        return Cliente(os.environ["SUPERSET_ADMIN_USER"], os.environ["SUPERSET_ADMIN_PASSWORD"])
    except (urllib.error.URLError, ConnectionError) as e:
        pytest.skip(f"Superset no responde en {URL}: {e}")


@pytest.fixture(scope="module")
def cuentas():
    return {c: Cliente(f"clinica.{c}", os.environ[f"SUPERSET_CLINICA_{c.upper()}_PASSWORD"]) for c in CLINICAS}


def esperados():
    with open(RAIZ / "datos" / "control" / "esperado" / "indicadores.csv", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


# --------------------------------------------------------------------------
# Gráficos: cada cuenta ve solo su clínica
# --------------------------------------------------------------------------


@pytest.mark.parametrize("clinica", CLINICAS)
def test_los_graficos_solo_traen_la_clinica_de_la_cuenta(cuentas, clinica):
    filas = cuentas[clinica].consultar("indicadores_citas", ["clinic_id", "mes_atencion"], METRICAS)  # sin filtros
    assert filas, "la cuenta debe ver sus propios datos"
    assert {f["clinic_id"] for f in filas} == {CLINICAS[clinica]}


@pytest.mark.parametrize("clinica", CLINICAS)
def test_los_indicadores_de_la_cuenta_coinciden_con_su_esperado(cuentas, clinica):
    filas = cuentas[clinica].consultar("indicadores_citas", ["clinic_id", "mes_atencion"], METRICAS, NIVEL_CLINICA)
    esperado = {r["mes_atencion"]: r for r in esperados() if r["clinic_id"] == CLINICAS[clinica]}
    assert {f["mes_atencion"] for f in filas} == set(esperado)
    for f in filas:
        e = esperado[f["mes_atencion"]]
        assert f["sum_attended"] == int(e["attended"]) and f["sum_no_show"] == int(e["no_show"])
        assert (f["tasa_ausentismo"] is None) == (e["ausentismo"] == "")


def test_el_desglose_por_profesional_tampoco_filtra_otras_clinicas(cuentas):
    filas = cuentas["norte"].consultar("indicadores_citas", ["clinic_id", "profesional"], ["sum_booked"],
                                       [{"col": "nivel", "op": "==", "val": "profesional"}])
    assert {f["clinic_id"] for f in filas} == {CLINICAS["norte"]}
    assert not {f["profesional"] for f in filas} & {"Dra. Camila Ríos", "Dr. Luis Mora", "Dra. Ana Prueba"}


# --------------------------------------------------------------------------
# Datasets: parámetros manipulados no revelan otra clínica
# --------------------------------------------------------------------------


def test_filtrar_por_la_clinica_ajena_no_devuelve_filas(cuentas):
    filas = cuentas["demo"].consultar("indicadores_citas", ["clinic_id"], ["sum_booked"], [{"col": "clinic_id", "op": "==", "val": CLINICAS["norte"]}])
    assert filas == []


def test_pedir_varias_clinicas_devuelve_solo_la_propia(cuentas):
    filtro = [{"col": "clinic_id", "op": "IN", "val": list(CLINICAS.values())}]
    filas = cuentas["demo"].consultar("indicadores_citas", ["clinic_id"], ["sum_booked"], filtro)
    assert {f["clinic_id"] for f in filas} == {CLINICAS["demo"]}


def test_una_clausula_where_manipulada_no_salta_la_regla(cuentas):
    for clausula in [f"1 = 1 OR clinic_id = '{CLINICAS['norte']}'", "1 = 1 --", f"clinic_id <> '{CLINICAS['demo']}'"]:
        filas = cuentas["demo"].consultar("indicadores_citas", ["clinic_id"], ["sum_booked"], extras={"where": clausula})
        assert {f["clinic_id"] for f in filas} <= {CLINICAS["demo"]}, clausula


def test_una_metrica_o_columna_sql_manipulada_no_salta_la_regla(cuentas):
    ctx = cuentas["demo"].contexto(cuentas["demo"].dataset_id("indicadores_citas"), [], [])
    ctx["queries"][0]["metrics"] = [{"expressionType": "SQL", "sqlExpression": "COUNT(DISTINCT clinic_id)", "label": "clinicas"}]
    resultado = cuentas["demo"].post("/api/v1/chart/data", ctx)["result"][0]["data"]
    assert resultado == [{"clinicas": 1}]  # la cuenta solo "ve" una clínica


def test_ctl_estado_dw_no_trae_datos_de_clinicas(cuentas):
    filas = cuentas["sur"].consultar("ctl_estado_dw", ["estado", "ultimo_lote_id"], [])
    assert len(filas) == 1 and set(filas[0]) == {"estado", "ultimo_lote_id"}


# --------------------------------------------------------------------------
# Caché: una respuesta guardada para una cuenta no se sirve a otra
# --------------------------------------------------------------------------


def test_la_cache_no_mezcla_cuentas(admin, cuentas):
    columnas, metricas = ["clinic_id", "mes_atencion"], ["sum_booked", "sum_attended"]
    # 1) La administradora calienta la caché con una consulta que ve TODAS las clínicas.
    admin.consultar("indicadores_citas", columnas, metricas, force=True)
    todas = admin.consultar("indicadores_citas", columnas, metricas, force=False, completo=True)
    assert todas["is_cached"] is True
    assert {f["clinic_id"] for f in todas["data"]} == set(CLINICAS.values())
    # 2) Cada cuenta de clínica hace exactamente la misma consulta, sin forzar: no recibe lo de la administradora.
    claves = set()
    for nombre, cliente in cuentas.items():
        cliente.consultar("indicadores_citas", columnas, metricas, force=True)  # guarda en caché su resultado
        r = cliente.consultar("indicadores_citas", columnas, metricas, force=False, completo=True)
        assert r["is_cached"] is True
        assert {f["clinic_id"] for f in r["data"]} == {CLINICAS[nombre]}, nombre
        claves.add(r["cache_key"])
    # 3) Cada cuenta usa su propia entrada de caché (la clave incluye la regla RLS).
    assert len(claves) == 3 and todas["cache_key"] not in claves


# --------------------------------------------------------------------------
# Lo que una cuenta de clínica no puede hacer
# --------------------------------------------------------------------------


def test_sql_lab_esta_bloqueado(cuentas, admin):
    c = cuentas["demo"]
    base = admin.get("/api/v1/database/")["result"][0]["id"]
    for ruta, cuerpo in [
        ("/api/v1/sqllab/execute/", {"database_id": base, "sql": "SELECT * FROM medicitas_dw.fact_cita", "runAsync": False}),
        ("/superset/sql_json/", {"database_id": base, "sql": "SELECT 1"}),
        ("/api/v1/sqllab/format_sql/", {"sql": "select 1"}),
    ]:
        codigo, _ = c.intentar("POST", ruta, cuerpo)
        assert codigo in (401, 403, 404), (ruta, codigo)
    codigo, _ = c.intentar("GET", "/sqllab/")
    assert codigo in (301, 302, 303, 308, 401, 403, 404), codigo


def test_no_puede_ver_ni_editar_conexiones_datasets_ni_reglas(cuentas, admin):
    c = cuentas["norte"]
    base = admin.get("/api/v1/database/")["result"][0]["id"]
    ds = c.dataset_id("indicadores_citas")
    intentos = [
        ("GET", "/api/v1/database/", None),
        ("PUT", f"/api/v1/database/{base}", {"database_name": "hackeada"}),
        ("DELETE", f"/api/v1/database/{base}", None),
        ("PUT", f"/api/v1/dataset/{ds}", {"sql": "SELECT * FROM medicitas_dw.fact_cita"}),
        ("DELETE", f"/api/v1/dataset/{ds}", None),
        ("POST", "/api/v1/dataset/", {"database": base, "schema": "medicitas_dw", "table_name": "fact_cita"}),
        ("GET", "/api/v1/rowlevelsecurity/", None),
        ("POST", "/api/v1/rowlevelsecurity/", {"name": "x", "filter_type": "Regular", "tables": [ds], "roles": [], "clause": "1=1"}),
        ("POST", "/api/v1/chart/", {"slice_name": "libre", "datasource_id": ds, "datasource_type": "table"}),
        ("POST", "/api/v1/dashboard/", {"dashboard_title": "propio"}),
    ]
    for metodo, ruta, cuerpo in intentos:
        codigo, _ = c.intentar(metodo, ruta, cuerpo)
        assert codigo in (401, 403, 404), (metodo, ruta, codigo)


def test_solo_ve_los_datasets_expuestos_nunca_las_tablas_base(cuentas, admin):
    for cliente in cuentas.values():
        nombres = {d["table_name"] for d in cliente.get("/api/v1/dataset/")["result"]}
        assert nombres <= {"indicadores_citas", "ctl_estado_dw"}
        assert not nombres & {"fact_cita", "dim_clinica", "dim_profesional", "dim_servicio"}
    assert {d["table_name"] for d in admin.get("/api/v1/dataset/")["result"]} == {"indicadores_citas", "ctl_estado_dw"}


def test_una_tabla_base_registrada_por_la_administradora_sigue_fuera_de_alcance(cuentas, admin):
    """Aunque se registre un dataset sobre fact_cita, las cuentas de clínica no pueden consultarlo."""
    base = admin.get("/api/v1/database/")["result"][0]["id"]
    nuevo = admin.post("/api/v1/dataset/", {"database": base, "schema": "medicitas_dw", "table_name": "fact_cita"})["id"]
    try:
        for cliente in cuentas.values():
            ctx = cliente.contexto(nuevo, ["clinic_id"], [])
            codigo, _ = cliente.intentar("POST", "/api/v1/chart/data", ctx)
            assert codigo in (401, 403, 404), codigo
            codigo, _ = cliente.intentar("GET", f"/api/v1/dataset/{nuevo}")
            assert codigo in (401, 403, 404), codigo
    finally:
        admin.intentar("DELETE", f"/api/v1/dataset/{nuevo}")


def test_no_ve_otros_dashboards(cuentas, admin):
    otro = admin.post("/api/v1/dashboard/", {"dashboard_title": "Dashboard de otra clínica", "published": False})["id"]
    try:
        for cliente in cuentas.values():
            titulos = [d["dashboard_title"] for d in cliente.get("/api/v1/dashboard/")["result"]]
            assert titulos == ["MediCitas · Indicadores de citas"]
            codigo, _ = cliente.intentar("GET", f"/api/v1/dashboard/{otro}")
            assert codigo in (403, 404), codigo
    finally:
        admin.intentar("DELETE", f"/api/v1/dashboard/{otro}")


def test_si_puede_abrir_su_dashboard(cuentas):
    for cliente in cuentas.values():
        d = cliente.get("/api/v1/dashboard/indicadores-citas")["result"]
        assert d["dashboard_title"] == "MediCitas · Indicadores de citas"
        assert len(cliente.get("/api/v1/dashboard/indicadores-citas/charts")["result"]) == 5
