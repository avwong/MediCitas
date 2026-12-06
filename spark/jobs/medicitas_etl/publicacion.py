"""Publicación recuperable del warehouse (E2-8, CA4).

Problema: un lote puede cambiar varias particiones de `fact_cita` y las
dimensiones. Parquet no ofrece transacciones entre archivos y sobrescribir no
es atómico: si el proceso muere a mitad de camino, el warehouse queda mezclado.

Protocolo:

1. **Preparar.** Se escriben carpetas NUEVAS (`v=<publicación>`) para cada
   partición afectada, cada dimensión y cada tabla de control. Lo visible no se
   toca. Se verifica lo escrito. El plan queda en `_control/publicaciones/` con
   estado LISTA.
2. **Bloquear.** El plan pasa a BLOQUEADA (se guarda ANTES de tocar el
   catálogo) y `ctl_estado_dw` pasa a BLOQUEADO. Desde ese momento las vistas
   `fact_cita` y `dim_*` rechazan las consultas.
3. **Cambiar ubicaciones.** En el metastore, cada partición y tabla pasa a
   apuntar a su carpeta nueva. Cada cambio es idempotente.
4. **Liberar.** `ctl_estado_dw` vuelve a DISPONIBLE con el último lote, y el
   plan queda PUBLICADA.

Recuperación: si el proceso muere en 2-4, el plan queda BLOQUEADA y las
consultas siguen rechazadas. Cualquier job posterior (o `python -m
medicitas_etl recover`) repite los pasos 2-4 con el mismo plan: como las
carpetas nuevas ya estaban completas y verificadas antes de bloquear, siempre
se puede completar. Si muere en el paso 1, no cambió nada visible: el plan
queda en PREPARANDO/LISTA y un reintento rehace sus carpetas.
"""

import fcntl
import os
import shutil
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from pyspark.sql import Window
from pyspark.sql import functions as F
from pyspark.sql.types import StringType, StructField, StructType

from . import catalogo, esquemas
from .entorno import guardar_json, leer_json, rutas

ESTADOS_PLAN = ("PREPARANDO", "LISTA", "BLOQUEADA", "PUBLICADA")


class ConflictoDeBase(Exception):
    """La preparación se calculó sobre un warehouse que ya cambió: hay que transformar otra vez."""


def _ahora():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _ruta_plan(publicacion_id):
    return rutas().control / "publicaciones" / f"{publicacion_id}.json"


def _ruta_vigente():
    return rutas().control / "vigente.json"


@contextmanager
def candado():
    """Un solo publicador a la vez, aunque Airflow ya limite a una ejecución activa."""
    rutas().control.mkdir(parents=True, exist_ok=True)
    with (rutas().control / ".lock").open("a") as archivo:
        fcntl.flock(archivo, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(archivo, fcntl.LOCK_UN)


def vigente():
    ruta = _ruta_vigente()
    if not ruta.exists():
        return {"publicacion": None, "ultimo_lote_id": None, "terminada_en": None}
    return leer_json(ruta)


def plan_de(publicacion_id):
    ruta = _ruta_plan(publicacion_id)
    return leer_json(ruta) if ruta.exists() else None


def _guardar_plan(plan):
    guardar_json(_ruta_plan(plan["id"]), plan)


# ---------------------------------------------------------------------------
# Inicialización y recuperación
# ---------------------------------------------------------------------------


def inicializar(spark):
    """Crea el catálogo, completa publicaciones pendientes y carga lo estático."""
    from .dimensiones import dim_fecha

    with candado():
        catalogo.crear(spark)
        recuperados = _recuperar(spark)
        if catalogo.tabla(spark, "dim_fecha").limit(1).count() == 0:
            carpeta = catalogo.escribir(dim_fecha(spark), catalogo.carpeta_version("dim_fecha", "calendario"),
                                        esquemas.DIM_FECHA)
            catalogo.cambiar_tabla(spark, "dim_fecha", carpeta)
        if catalogo.tabla(spark, "ctl_estado_dw").limit(1).count() == 0:
            ahora = _ahora()
            estado = spark.createDataFrame([("DISPONIBLE", None, None, ahora)], esquemas.CTL_ESTADO_DW)
            carpeta = catalogo.escribir(estado, catalogo.carpeta_version("ctl_estado_dw", "inicio"),
                                        esquemas.CTL_ESTADO_DW)
            catalogo.cambiar_tabla(spark, "ctl_estado_dw", carpeta)
        return recuperados


def recuperar(spark):
    with candado():
        catalogo.crear(spark)
        return _recuperar(spark)


def _recuperar(spark):
    carpeta = rutas().control / "publicaciones"
    if not carpeta.exists():
        return []
    pendientes = [leer_json(p) for p in sorted(carpeta.glob("*.json"))]
    recuperados = []
    for plan in pendientes:
        if plan["estado"] == "BLOQUEADA":
            _aplicar(spark, plan)
            recuperados.append(plan["id"])
    return recuperados


# ---------------------------------------------------------------------------
# Publicación
# ---------------------------------------------------------------------------


def publicar(spark, preparado, publicacion_id, interrumpir=None):
    """Publica una preparación validada. Devuelve el reporte de la carga.

    `interrumpir(paso)` existe solo para las pruebas de recuperación: permite
    simular que el proceso muere en un punto concreto.
    """
    with candado():
        _recuperar(spark)
        plan = plan_de(publicacion_id)
        if plan and plan["estado"] == "PUBLICADA":
            # Reintento de una carga que ya se confirmó (p. ej. se perdió la
            # respuesta a Airflow): se reconoce sin volver a publicar.
            return {"publication_id": plan["id"], "rows_applied": plan["filas_aplicadas"], "reconocida": True}

        base = preparado["base_publicacion"]
        if vigente()["publicacion"] != base:
            raise ConflictoDeBase(
                "El warehouse cambió desde la transformación; ejecute una corrida nueva del DAG"
            )

        plan = _preparar(spark, preparado, publicacion_id, base)
        if interrumpir:
            interrumpir("preparada")
        plan["estado"] = "BLOQUEADA"
        _guardar_plan(plan)
        _aplicar(spark, plan, interrumpir)
        _limpiar(spark, plan)
        return {"publication_id": plan["id"], "rows_applied": plan["filas_aplicadas"], "reconocida": False}


def _preparar(spark, preparado, publicacion_id, base):
    ahora = _ahora()
    staging = Path(preparado["carpeta"])
    plan = {
        "id": publicacion_id,
        "estado": "PREPARANDO",
        "base": base,
        "lotes": preparado["lotes_procesados"],
        "ultimo_lote_id": preparado["ultimo_lote_id"],
        "creada_en": ahora.isoformat(),
        "particiones": {},
        "tablas": {},
        "bloqueo": {},
        "cierre": {},
        "filas_aplicadas": 0,
    }
    _guardar_plan(plan)

    def version(tabla, sufijo=""):
        return catalogo.carpeta_version(tabla, publicacion_id + sufijo)

    # --- Hechos: solo las particiones afectadas -----------------------------
    cambios = catalogo.leer_carpeta(spark, staging / "cambios", ESQUEMA_CAMBIOS).cache()
    plan["filas_aplicadas"] = cambios.count()
    nuevas = {f[0] for f in cambios.select("mes_atencion").distinct().collect()}
    anteriores = {
        f[0] for f in cambios.filter(F.col("mes_anterior").isNotNull()).select("mes_anterior").distinct().collect()
    }
    ids = cambios.select("appointment_id")
    actual = catalogo.tabla(spark, "fact_cita_datos")
    columnas = [c for c in esquemas.FACT_CITA.fieldNames() if c != "mes_atencion"]
    sin_particion = StructType([f for f in esquemas.FACT_CITA.fields if f.name != "mes_atencion"])
    for mes in sorted(nuevas | anteriores):
        previas = actual.filter(F.col("mes_atencion") == mes)
        conservadas = previas.join(ids, "appointment_id", "left_anti")
        entrantes = cambios.filter(F.col("mes_atencion") == mes)
        contenido = conservadas.select(columnas).unionByName(entrantes.select(columnas))
        destino = catalogo.escribir(contenido, version("fact_cita_datos") / f"mes_atencion={mes}", sin_particion)
        esperadas = conservadas.count() + entrantes.count()
        escritas = catalogo.leer_carpeta(spark, destino, sin_particion).count()
        if escritas != esperadas:
            raise RuntimeError(f"Partición {mes}: se escribieron {escritas} filas y se esperaban {esperadas}")
        plan["particiones"][mes] = str(destino)

    # --- Dimensiones: completas (son pequeñas), con sus claves estables -----
    for nombre in ("dim_clinica_datos", "dim_servicio_datos", "dim_profesional_datos"):
        esquema = catalogo.ESQUEMAS[nombre]
        df = catalogo.leer_carpeta(spark, staging / nombre, esquema)
        plan["tablas"][nombre] = str(catalogo.escribir(df, version(nombre), esquema))

    # --- Control ------------------------------------------------------------
    lotes_nuevos = catalogo.leer_carpeta(spark, staging / "ctl_lote", esquemas.CTL_LOTE)
    lotes_actuales = catalogo.tabla(spark, "ctl_lote")
    completados = lotes_actuales.filter(F.col("estado") == "COMPLETADO").select("lote_id")
    # Un lote ya COMPLETADO conserva su fila original: reprocesarlo no cambia
    # el warehouse y su métrica queda en el reporte de la ejecución.
    lotes_nuevos = lotes_nuevos.join(completados, "lote_id", "left_anti").withColumn(
        "estado", F.lit("COMPLETADO")
    ).withColumn("terminado_en", F.lit(ahora).cast("timestamp"))
    ctl_lote = lotes_actuales.join(lotes_nuevos.select("lote_id"), "lote_id", "left_anti").unionByName(
        lotes_nuevos.select(esquemas.CTL_LOTE.fieldNames())
    )
    plan["tablas"]["ctl_lote"] = str(catalogo.escribir(ctl_lote, version("ctl_lote"), esquemas.CTL_LOTE))

    clave = ["lote_id", "entidad", "registro_id", "motivo_codigo"]
    cuarentena = catalogo.tabla(spark, "ctl_cuarentena").unionByName(
        catalogo.leer_carpeta(spark, staging / "ctl_cuarentena", esquemas.CTL_CUARENTENA)
    )
    primera = Window.partitionBy(*clave).orderBy("registrado_en")
    cuarentena = cuarentena.withColumn("_n", F.row_number().over(primera)).filter("_n = 1").drop("_n")
    plan["tablas"]["ctl_cuarentena"] = str(
        catalogo.escribir(cuarentena, version("ctl_cuarentena"), esquemas.CTL_CUARENTENA)
    )

    lote = preparado["ultimo_lote_id"]
    afectadas = sorted(plan["particiones"])
    publicaciones = catalogo.tabla(spark, "ctl_publicacion").filter(
        (F.col("lote_id") != lote) | ~F.col("particion").isin(*afectadas) if afectadas else F.lit(True)
    )
    for estado, destino in (("PENDIENTE", plan["bloqueo"]), ("PUBLICADA", plan["cierre"])):
        filas = spark.createDataFrame([(lote, mes, estado, ahora) for mes in afectadas], esquemas.CTL_PUBLICACION)
        destino["ctl_publicacion"] = str(catalogo.escribir(
            publicaciones.unionByName(filas), version("ctl_publicacion", "-" + estado.lower()),
            esquemas.CTL_PUBLICACION,
        ))

    previo = catalogo.tabla(spark, "ctl_estado_dw").collect()
    ultimo_previo = previo[0]["ultimo_lote_id"] if previo else None
    terminado_previo = previo[0]["ultima_carga_terminada_en"] if previo else None
    for estado, fila, destino in (
        ("BLOQUEADO", ("BLOQUEADO", ultimo_previo, terminado_previo, ahora), plan["bloqueo"]),
        ("DISPONIBLE", ("DISPONIBLE", lote, ahora, ahora), plan["cierre"]),
    ):
        destino["ctl_estado_dw"] = str(catalogo.escribir(
            spark.createDataFrame([fila], esquemas.CTL_ESTADO_DW),
            version("ctl_estado_dw", "-" + estado.lower()), esquemas.CTL_ESTADO_DW,
        ))

    cambios.unpersist()
    plan["estado"] = "LISTA"
    _guardar_plan(plan)
    return plan


def _esperar_caches():
    """Espera a que expire la caché de catálogo de los lectores (Spark Thrift Server).

    Thrift Server guarda la ubicación de cada tabla y su lista de archivos hasta
    `spark.sql.metadataCacheTTLSeconds` (2 s, deploy/warehouse/spark-defaults.conf),
    y cada tabla expira por separado. Sin esta espera, un lector podía ver
    particiones nuevas con la compuerta todavía en DISPONIBLE (resultado
    parcial). Se espera más que ese TTL dos veces: después de bloquear, para que
    todos vean el bloqueo antes de tocar datos, y antes de liberar, para que
    nadie combine la compuerta abierta con una ubicación vieja.
    """
    segundos = float(os.environ.get("MEDICITAS_ESPERA_CACHE_SEGUNDOS", "3"))
    if segundos > 0:
        time.sleep(segundos)


def _aplicar(spark, plan, interrumpir=None):
    """Pasos 2-4 del protocolo. Idempotente: repetirlo deja el mismo resultado."""
    for nombre in ("ctl_publicacion", "ctl_estado_dw"):
        catalogo.cambiar_tabla(spark, nombre, plan["bloqueo"][nombre])
    _esperar_caches()
    if interrumpir:
        interrumpir("bloqueada")
    for indice, (mes, carpeta) in enumerate(sorted(plan["particiones"].items()), start=1):
        catalogo.cambiar_particion(spark, mes, carpeta)
        if interrumpir:
            interrumpir(f"particion-{indice}")
    for nombre, carpeta in sorted(plan["tablas"].items()):
        catalogo.cambiar_tabla(spark, nombre, carpeta)
    catalogo.cambiar_tabla(spark, "ctl_publicacion", plan["cierre"]["ctl_publicacion"])
    catalogo.refrescar(spark)
    _esperar_caches()
    if interrumpir:
        interrumpir("antes-de-liberar")
    # Lo último que se cambia es la compuerta: recién aquí vuelven las consultas.
    catalogo.cambiar_tabla(spark, "ctl_estado_dw", plan["cierre"]["ctl_estado_dw"])
    guardar_json(_ruta_vigente(), {
        "publicacion": plan["id"],
        "ultimo_lote_id": plan["ultimo_lote_id"],
        "terminada_en": _ahora().isoformat(),
    })
    plan["estado"] = "PUBLICADA"
    _guardar_plan(plan)


def _limpiar(spark, plan):
    """Borra versiones que ya nadie usa. Conserva la vigente y la anterior."""
    en_uso = {Path(p).resolve() for p in plan["particiones"].values()}
    en_uso |= {Path(p).resolve() for p in plan["tablas"].values()}
    for nombre in catalogo.CARPETAS:
        en_uso.add(Path(catalogo.ubicacion(spark, nombre).removeprefix("file:")).resolve())
    for mes in catalogo.particiones(spark):
        en_uso.add(Path(catalogo.ubicacion(spark, "fact_cita_datos", mes).removeprefix("file:")).resolve())
    anterior = plan.get("base")
    for nombre, carpeta in catalogo.CARPETAS.items():
        raiz = rutas().warehouse / carpeta
        for version in raiz.glob("v=*"):
            etiqueta = version.name.removeprefix("v=")
            if etiqueta in ("inicial", "calendario", "inicio") or etiqueta.startswith(plan["id"]):
                continue
            if anterior and etiqueta.startswith(anterior):
                continue
            usadas = [p for p in en_uso if p == version.resolve() or version.resolve() in p.parents]
            if not usadas:
                shutil.rmtree(version, ignore_errors=True)


# Las filas preparadas llevan además la partición en la que estaba la cita, si ya existía.
ESQUEMA_CAMBIOS = StructType(list(esquemas.FACT_CITA.fields) + [StructField("mes_anterior", StringType(), True)])
