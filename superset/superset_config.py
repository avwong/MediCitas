"""Configuracion de Superset para MediCitas.

Todo lo sensible llega por variables de entorno (nada de secretos en el repositorio).
"""

import os

SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]

# Metadatos de Superset (dashboards, usuarios, roles) en su propio PostgreSQL con volumen.
SQLALCHEMY_DATABASE_URI = "postgresql+psycopg2://superset:{pw}@superset-db:5432/superset".format(
    pw=os.environ["SUPERSET_DB_PASSWORD"]
)

# --- Cache ---------------------------------------------------------------
# Los resultados de los graficos viven en Redis un tiempo limitado (TTL). No
# hay invalidacion activa: un lote nuevo se refleja cuando expira el cache.
# La tarjeta de "ultima carga" nunca se cachea (cache_timeout = -1 en su dataset).
_REDIS = "redis://superset-redis:6379/{db}"
TTL_INDICADORES = int(os.environ.get("SUPERSET_CACHE_TTL", "60"))


def _cache(prefijo, db, timeout):
    return {
        "CACHE_TYPE": "RedisCache",
        "CACHE_DEFAULT_TIMEOUT": timeout,
        "CACHE_KEY_PREFIX": prefijo,
        "CACHE_REDIS_URL": _REDIS.format(db=db),
    }


CACHE_CONFIG = _cache("superset_meta_", 0, 300)
DATA_CACHE_CONFIG = _cache("superset_datos_", 1, TTL_INDICADORES)
FILTER_STATE_CACHE_CONFIG = _cache("superset_filtros_", 2, 86400)
EXPLORE_FORM_DATA_CACHE_CONFIG = _cache("superset_explore_", 3, 86400)

# --- Seguridad -----------------------------------------------------------
# Cualquier pagina publica queda fuera: solo cuentas con rol.
PUBLIC_ROLE_LIKE = None
WTF_CSRF_ENABLED = True
TALISMAN_ENABLED = False  # entorno local, sin HTTPS
# El dashboard se muestra tambien en un iframe de prueba local.
HTTP_HEADERS = {}

FEATURE_FLAGS = {
    "DASHBOARD_NATIVE_FILTERS": True,
    "ENABLE_TEMPLATE_PROCESSING": False,
}

SQLLAB_TIMEOUT = 60
SUPERSET_WEBSERVER_TIMEOUT = 120
ROW_LIMIT = 5000
