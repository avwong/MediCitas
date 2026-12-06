"""Cliente mínimo de la API de Superset para las pruebas e2e (solo biblioteca estándar).

Maneja JWT, token CSRF y la cookie de sesión. `intentar` devuelve el código HTTP
en lugar de lanzar una excepción: las pruebas de seguridad necesitan ver el 403.
"""

import http.cookiejar
import json
import os
import urllib.error
import urllib.parse
import urllib.request

URL = os.environ.get("SUPERSET_URL", "http://localhost:8088").rstrip("/")


class _SinRedireccion(urllib.request.HTTPRedirectHandler):
    """No sigue redirecciones: una 302 hacia /login o /welcome es una negativa, no un acceso."""

    def redirect_request(self, *args, **kwargs):
        return None


class Cliente:
    def __init__(self, usuario, clave):
        self.usuario = usuario
        self.cookies = http.cookiejar.CookieJar()
        self.abridor = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))
        self.directo = urllib.request.build_opener(_SinRedireccion, urllib.request.HTTPCookieProcessor(self.cookies))
        self.token = None
        self.csrf = None
        resp = self._pedir("POST", "/api/v1/security/login", {"username": usuario, "password": clave, "provider": "db", "refresh": True})
        self.token = resp["access_token"]
        self.csrf = self._pedir("GET", "/api/v1/security/csrf_token/")["result"]

    def _pedir(self, metodo, ruta, cuerpo=None, abridor=None):
        cabeceras = {"Content-Type": "application/json", "Referer": URL}
        if self.token:
            cabeceras["Authorization"] = f"Bearer {self.token}"
        if self.csrf:
            cabeceras["X-CSRFToken"] = self.csrf
        datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
        peticion = urllib.request.Request(URL + ruta, data=datos, headers=cabeceras, method=metodo)
        with (abridor or self.abridor).open(peticion, timeout=180) as r:
            texto = r.read().decode()
            try:
                return json.loads(texto) if texto else {}
            except json.JSONDecodeError:
                return texto  # pagina HTML

    def intentar(self, metodo, ruta, cuerpo=None):
        """Devuelve (codigo_http, cuerpo) sin lanzar excepción por 3xx/4xx/5xx."""
        try:
            return 200, self._pedir(metodo, ruta, cuerpo, abridor=self.directo)
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode(errors="replace")[:300]

    def get(self, ruta):
        return self._pedir("GET", ruta)

    def post(self, ruta, cuerpo):
        return self._pedir("POST", ruta, cuerpo)

    def dataset_id(self, nombre):
        q = urllib.parse.quote(f"(filters:!((col:table_name,opr:eq,value:{nombre})))")
        res = self.get(f"/api/v1/dataset/?q={q}")["result"]
        assert len(res) == 1, f"debe haber exactamente un dataset {nombre}, hay {len(res)}"
        return res[0]["id"]

    def contexto(self, dataset_id, columnas, metricas, filtros=None, force=True, extras=None):
        consulta = {"columns": columnas, "metrics": metricas, "filters": filtros or [], "row_limit": 1000, "orderby": []}
        if extras:
            consulta["extras"] = extras
        return {
            "datasource": {"id": dataset_id, "type": "table"},
            "force": force,
            "queries": [consulta],
            "result_format": "json", "result_type": "full",
        }

    def consultar(self, dataset, columnas, metricas, filtros=None, force=True, extras=None, completo=False):
        ctx = self.contexto(self.dataset_id(dataset), columnas, metricas, filtros, force, extras)
        resultado = self.post("/api/v1/chart/data", ctx)["result"][0]
        return resultado if completo else resultado["data"]
