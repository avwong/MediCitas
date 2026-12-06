"""Pruebas de extremo a extremo del dashboard de Superset (E2-9, E2-11, CA6).

Necesitan la pila levantada (Superset y un warehouse con el conjunto de control):

    docker compose -f superset/dev/docker-compose.dw-prueba.yml up -d
    docker compose -f docker-compose.superset.yml up --build -d

Variables de entorno: SUPERSET_URL (por defecto http://localhost:8088),
SUPERSET_ADMIN_USER y SUPERSET_ADMIN_PASSWORD (las de .env). Solo usan la
biblioteca estándar.

Consultan a Superset por su API con las mismas métricas y el mismo dataset que
usan los gráficos del dashboard, y comparan con datos/control/esperado/.
"""

import csv
import http.cookiejar
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
URL = os.environ.get("SUPERSET_URL", "http://localhost:8088").rstrip("/")
USUARIO = os.environ.get("SUPERSET_ADMIN_USER", "")
CLAVE = os.environ.get("SUPERSET_ADMIN_PASSWORD", "")

pytestmark = pytest.mark.skipif(not (USUARIO and CLAVE), reason="faltan SUPERSET_ADMIN_USER y SUPERSET_ADMIN_PASSWORD")


class Cliente:
    """Cliente mínimo de la API de Superset (JWT + CSRF + cookie de sesión)."""

    def __init__(self, usuario, clave):
        self.cookies = http.cookiejar.CookieJar()
        self.abridor = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))
        resp = self._pedir("POST", "/api/v1/security/login", {"username": usuario, "password": clave, "provider": "db", "refresh": True}, auth=False)
        self.token = resp["access_token"]
        self.csrf = self._pedir("GET", "/api/v1/security/csrf_token/")["result"]

    def _pedir(self, metodo, ruta, cuerpo=None, auth=True):
        cabeceras = {"Content-Type": "application/json", "Referer": URL}
        if auth:
            cabeceras["Authorization"] = f"Bearer {self.token}"
            if getattr(self, "csrf", None):
                cabeceras["X-CSRFToken"] = self.csrf
        datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
        peticion = urllib.request.Request(URL + ruta, data=datos, headers=cabeceras, method=metodo)
        with self.abridor.open(peticion, timeout=180) as r:
            return json.loads(r.read().decode())

    def get(self, ruta):
        return self._pedir("GET", ruta)

    def post(self, ruta, cuerpo):
        return self._pedir("POST", ruta, cuerpo)

    def dataset_id(self, nombre):
        q = urllib.parse.quote(f"(filters:!((col:table_name,opr:eq,value:{nombre})))")
        res = self.get(f"/api/v1/dataset/?q={q}")["result"]
        assert len(res) == 1, f"debe haber exactamente un dataset {nombre}, hay {len(res)}"
        return res[0]["id"]

    def consultar(self, dataset, columnas, metricas, filtros=None):
        contexto = {
            "datasource": {"id": self.dataset_id(dataset), "type": "table"},
            "force": True,
            "queries": [{"columns": columnas, "metrics": metricas, "filters": filtros or [], "row_limit": 1000, "orderby": []}],
            "result_format": "json", "result_type": "full",
        }
        return self.post("/api/v1/chart/data", contexto)["result"][0]["data"]


@pytest.fixture(scope="module")
def api():
    try:
        return Cliente(USUARIO, CLAVE)
    except (urllib.error.URLError, ConnectionError) as e:
        pytest.skip(f"Superset no responde en {URL}: {e}")


def esperados():
    with open(RAIZ / "datos" / "control" / "esperado" / "indicadores.csv", encoding="utf-8", newline="") as f:
        return {(r["clinic_id"], r["mes_atencion"]): r for r in csv.DictReader(f)}


def numero(texto):
    return None if texto == "" else float(texto)


def igual(obtenido, esperado, tolerancia=1e-6):
    if obtenido is None or esperado is None:
        return obtenido is None and esperado is None  # sin datos != cero
    return abs(obtenido - esperado) <= tolerancia


METRICAS = ["sum_booked", "sum_attended", "sum_no_show", "sum_cancelled", "sum_rescheduled",
            "tasa_ausentismo", "tasa_cancelacion", "anticipacion_horas"]
NIVEL_CLINICA = [{"col": "nivel", "op": "==", "val": "clinica"}]


def test_los_objetos_se_importaron_una_sola_vez(api):
    dashboards = api.get("/api/v1/dashboard/")["result"]
    assert [d["dashboard_title"] for d in dashboards].count("MediCitas · Indicadores de citas") == 1
    datasets = {d["table_name"] for d in api.get("/api/v1/dataset/")["result"]}
    assert {"indicadores_citas", "ctl_estado_dw"} <= datasets
    assert len(api.get("/api/v1/chart/")["result"]) == 5


def test_los_indicadores_del_dataset_coinciden_con_el_esperado(api):
    filas = api.consultar("indicadores_citas", ["clinic_id", "mes_atencion"], METRICAS, NIVEL_CLINICA)
    esperado = esperados()
    assert len(filas) == len(esperado) == 8
    for f in filas:
        e = esperado[(f["clinic_id"], f["mes_atencion"])]
        clave = (f["clinic_id"], f["mes_atencion"])
        for estado in ["booked", "attended", "no_show", "cancelled", "rescheduled"]:
            assert f[f"sum_{estado}"] == int(e[estado]), (clave, estado)
        assert igual(f["tasa_ausentismo"], numero(e["ausentismo"])), (clave, "ausentismo")
        assert igual(f["tasa_cancelacion"], numero(e["cancelacion"])), (clave, "cancelacion")
        assert igual(f["anticipacion_horas"], numero(e["anticipacion_promedio_horas"])), (clave, "anticipacion")


def test_denominador_cero_llega_como_sin_datos(api):
    filas = api.consultar("indicadores_citas", ["clinic_id", "mes_atencion"], ["tasa_ausentismo", "tasa_cancelacion", "anticipacion_horas"], NIVEL_CLINICA)
    sur = [f for f in filas if f["mes_atencion"] == "2027-01"][0]
    assert sur["tasa_cancelacion"] is None and sur["anticipacion_horas"] is None and sur["tasa_ausentismo"] is None


def test_el_filtro_por_clinica_no_trae_otras(api):
    demo = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    filas = api.consultar("indicadores_citas", ["clinic_id", "mes_atencion"], ["sum_booked"], NIVEL_CLINICA + [{"col": "clinic_id", "op": "==", "val": demo}])
    assert {f["clinic_id"] for f in filas} == {demo} and len(filas) == 2


def test_el_desglose_por_profesional_no_parte_al_profesional(api):
    filas = api.consultar("indicadores_citas", ["profesional", "mes_atencion"], ["sum_attended"],
                          [{"col": "nivel", "op": "==", "val": "profesional"}, {"col": "profesional", "op": "==", "val": "Dr. Luis Mora"}])
    assert sorted(f["mes_atencion"] for f in filas) == ["2026-11", "2026-12"]


def test_ultima_carga_sale_de_ctl_estado_dw(api):
    filas = api.consultar("ctl_estado_dw", ["estado", "ultimo_lote_id"], [])
    assert filas == [{"estado": "DISPONIBLE", "ultimo_lote_id": "lote_20261202T000000Z"}]


def test_el_dashboard_tiene_sus_filtros_y_cinco_graficos(api):
    d = api.get("/api/v1/dashboard/indicadores-citas")["result"]
    filtros = json.loads(d["json_metadata"])["native_filter_configuration"]
    assert [f["name"] for f in filtros] == ["Clínica", "Mes de atención", "Desglose"]
    assert len(api.get("/api/v1/dashboard/indicadores-citas/charts")["result"]) == 5
