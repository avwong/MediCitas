"""Catálogo del warehouse en Hive Metastore: creación, ubicaciones y lectura.

Las tablas se crean con el DDL versionado de `warehouse/ddl/`. Publicar no
reescribe archivos: escribe carpetas nuevas y cambia en el metastore la
ubicación de la tabla o de la partición (ver `publicacion.py`).
"""

import os
import shutil
from pathlib import Path

from scd2_profesional import ESQUEMA_DIM_PROFESIONAL

from . import esquemas
from .entorno import rutas, uri

BASE = esquemas.BASE
INICIAL = "v=inicial"

# Tabla física -> carpeta dentro del warehouse.
CARPETAS = {
    "fact_cita_datos": "fact_cita",
    "dim_clinica_datos": "dim_clinica",
    "dim_servicio_datos": "dim_servicio",
    "dim_profesional_datos": "dim_profesional",
    "dim_fecha": "dim_fecha",
    "ctl_lote": "ctl_lote",
    "ctl_cuarentena": "ctl_cuarentena",
    "ctl_publicacion": "ctl_publicacion",
    "ctl_estado_dw": "ctl_estado_dw",
}

ESQUEMAS = {
    "fact_cita_datos": esquemas.FACT_CITA,
    "dim_clinica_datos": esquemas.DIM_CLINICA,
    "dim_servicio_datos": esquemas.DIM_SERVICIO,
    "dim_profesional_datos": ESQUEMA_DIM_PROFESIONAL,
    "dim_fecha": esquemas.DIM_FECHA,
    "ctl_lote": esquemas.CTL_LOTE,
    "ctl_cuarentena": esquemas.CTL_CUARENTENA,
    "ctl_publicacion": esquemas.CTL_PUBLICACION,
    "ctl_estado_dw": esquemas.CTL_ESTADO_DW,
}


def _carpeta_ddl():
    configurada = os.environ.get("MEDICITAS_DDL_DIR")
    if configurada:
        return Path(configurada)
    return Path(__file__).resolve().parents[3] / "warehouse" / "ddl"


def sentencias(nombre_archivo):
    raiz = uri(rutas().warehouse)
    texto = (_carpeta_ddl() / nombre_archivo).read_text(encoding="utf-8")
    lineas = [l for l in texto.splitlines() if not l.strip().startswith("--")]
    cuerpo = "\n".join(lineas).replace("{raiz}", raiz).replace("{inicial}", INICIAL)
    return [s.strip() for s in cuerpo.split(";") if s.strip()]


def carpeta_version(tabla, version):
    return rutas().warehouse / CARPETAS[tabla] / f"v={version}"


def crear(spark):
    """Crea base, tablas y vistas si no existen. Idempotente."""
    for tabla in CARPETAS:
        carpeta_version(tabla, "inicial").mkdir(parents=True, exist_ok=True)
    for sentencia in sentencias("01_tablas.sql") + sentencias("02_vistas.sql"):
        spark.sql(sentencia)


def tabla(spark, nombre):
    return spark.table(f"{BASE}.{nombre}")


def ubicacion(spark, nombre, mes=None):
    """Ubicación vigente de una tabla o de una partición de `fact_cita_datos`."""
    objetivo = f"{BASE}.{nombre}"
    if mes is not None:
        objetivo += f" PARTITION (mes_atencion='{mes}')"
    for fila in spark.sql(f"DESCRIBE TABLE EXTENDED {objetivo}").collect():
        if fila["col_name"] == "Location":
            return fila["data_type"]
    raise RuntimeError(f"El metastore no informa la ubicación de {objetivo}")


def particiones(spark):
    filas = spark.sql(f"SHOW PARTITIONS {BASE}.fact_cita_datos").collect()
    return sorted(f[0].split("=", 1)[1] for f in filas)


def cambiar_tabla(spark, nombre, carpeta):
    spark.sql(f"ALTER TABLE {BASE}.{nombre} SET LOCATION '{uri(carpeta)}'")
    spark.sql(f"REFRESH TABLE {BASE}.{nombre}")


def cambiar_particion(spark, mes, carpeta):
    destino = uri(carpeta)
    spark.sql(
        f"ALTER TABLE {BASE}.fact_cita_datos ADD IF NOT EXISTS "
        f"PARTITION (mes_atencion='{mes}') LOCATION '{destino}'"
    )
    spark.sql(f"ALTER TABLE {BASE}.fact_cita_datos PARTITION (mes_atencion='{mes}') SET LOCATION '{destino}'")


def refrescar(spark):
    for nombre in CARPETAS:
        spark.sql(f"REFRESH TABLE {BASE}.{nombre}")


def escribir(df, carpeta, esquema):
    """Escribe una carpeta nueva con el esquema del contrato.

    Si quedó una carpeta a medias de un intento anterior de la MISMA
    publicación, se borra antes: nunca es una carpeta visible, porque solo se
    apunta a ella después de escribirla completa.
    """
    carpeta = Path(carpeta)
    if carpeta.exists():
        shutil.rmtree(carpeta)
    carpeta.parent.mkdir(parents=True, exist_ok=True)
    df.select([c.name for c in esquema.fields]).write.mode("errorifexists").parquet(uri(carpeta))
    return carpeta


def leer_carpeta(spark, carpeta, esquema):
    return spark.read.schema(esquema).parquet(uri(carpeta))
