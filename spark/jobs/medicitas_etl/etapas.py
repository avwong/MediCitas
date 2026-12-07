"""Las tres etapas que Airflow invoca: transformar, validar y cargar.

Cada una recibe la selección inmutable de lotes que fijó la tarea `extract`
(docs/03-etapa2/06-airflow.md) y deja su trabajo en
`/data/staging/<run_key>/<selección>/`. Ninguna etapa modifica lo visible salvo
`load`, que publica con el protocolo de `publicacion.py`.
"""

import hashlib
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pyspark.sql import Window
from pyspark.sql import functions as F

from scd2_profesional import ESQUEMA_DIM_PROFESIONAL, versiones_solapadas

from . import catalogo, dimensiones, esquemas, hechos, publicacion
from .crudo import leer_entidad, leer_seleccion
from .entorno import guardar_json, leer_json, rutas, sesion

CLASES = ("duplicado", "obsoleto", "nuevo", "actualizado")


class ValidacionFallida(Exception):
    """La preparación no cumple las reglas de integridad: no se publica."""


def sha256(ruta):
    return hashlib.sha256(Path(ruta).read_bytes()).hexdigest()


def carpeta_preparacion(seleccion):
    return rutas().staging / seleccion.run_key / seleccion.sha256[:16]


def id_publicacion(seleccion):
    return "pub_" + seleccion.sha256[:16]


def _ahora():
    return datetime.now(timezone.utc).replace(microsecond=0)


# ---------------------------------------------------------------------------
# transform
# ---------------------------------------------------------------------------


def transformar(ruta_seleccion):
    spark = sesion("medicitas-transform")
    publicacion.inicializar(spark)
    seleccion = leer_seleccion(ruta_seleccion, sha256(ruta_seleccion))
    base = publicacion.vigente()["publicacion"]
    ahora = _ahora()

    completados = {
        f["lote_id"]
        for f in catalogo.tabla(spark, "ctl_lote").filter(F.col("estado") == "COMPLETADO").select("lote_id").collect()
    }
    # En modo automático Airflow reenvía toda la cadena de lotes; los que ya
    # se publicaron no se vuelven a procesar. Pedir un lote o un periodo
    # concreto sí los reprocesa (reproceso explícito, sin efecto por versión).
    if seleccion.modo == "auto":
        lotes = [l for l in seleccion.lotes if l.batch_id not in completados]
    else:
        lotes = list(seleccion.lotes)
    omitidos = [l.batch_id for l in seleccion.lotes if l not in lotes]

    dim_clinica = catalogo.tabla(spark, "dim_clinica_datos")
    dim_servicio = catalogo.tabla(spark, "dim_servicio_datos")
    dim_profesional = catalogo.tabla(spark, "dim_profesional_datos")
    actuales = catalogo.tabla(spark, "fact_cita_datos").select(
        "appointment_id", "version_aplicada", "profesional_sk", "mes_atencion"
    )
    conocidas = actuales.localCheckpoint()

    aplicadas, cuarentenas, metricas_lotes = [], [], []
    for lote in lotes:
        iniciado = _ahora()
        citas = leer_entidad(spark, lote, "appointments")
        clinicas = leer_entidad(spark, lote, "clinics")
        profesionales = leer_entidad(spark, lote, "practitioners")
        servicios = leer_entidad(spark, lote, "services")

        dim_clinica = dimensiones.aplicar_clinicas(dim_clinica, clinicas).localCheckpoint()
        dim_servicio = dimensiones.aplicar_servicios(dim_servicio, servicios).localCheckpoint()
        dim_profesional = dimensiones.aplicar_profesionales(dim_profesional, profesionales).localCheckpoint()

        validas, cuarentena = hechos.separar_invalidas(
            citas, clinicas, profesionales, servicios, lote.batch_id, ahora
        )
        cuarentena = cuarentena.localCheckpoint()
        aplicables, conteos = hechos.clasificar(validas, conocidas)
        filas = hechos.construir_filas(
            aplicables, conocidas, dim_clinica, dim_servicio, dim_profesional, lote.batch_id, ahora
        ).localCheckpoint()

        leidos = citas.count()
        invalidos = cuarentena.count()
        c = {clase: int(conteos.get(clase, 0)) for clase in CLASES}
        metricas_lotes.append({
            "lote_id": lote.batch_id, "tipo": lote.tipo,
            "ventana_desde": lote.ventana_desde, "ventana_hasta": lote.ventana_hasta,
            "leidos": leidos, "invalidos": invalidos,
            "duplicados": c["duplicado"], "obsoletos": c["obsoleto"],
            "nuevos": c["nuevo"], "actualizados": c["actualizado"],
            "aplicados": c["nuevo"] + c["actualizado"],
            "estado": "EN_CURSO", "iniciado_en": iniciado, "terminado_en": None,
        })
        if leidos != invalidos + c["duplicado"] + c["obsoleto"] + c["nuevo"] + c["actualizado"]:
            raise ValidacionFallida(f"{lote.batch_id}: los conteos del lote no cuadran")

        conocidas = (
            conocidas.join(filas.select("appointment_id"), "appointment_id", "left_anti")
            .unionByName(filas.select("appointment_id", "version_aplicada", "profesional_sk", "mes_atencion"))
            .localCheckpoint()
        )
        aplicadas.append(filas)
        cuarentenas.append(cuarentena)

    vacio_hechos = spark.createDataFrame([], publicacion.ESQUEMA_CAMBIOS)
    cambios = vacio_hechos
    for filas in aplicadas:
        cambios = cambios.unionByName(filas)
    # Si varios lotes de la selección tocaron la misma cita, queda la versión
    # más alta. La partición anterior es la del warehouse publicado.
    ultima = Window.partitionBy("appointment_id").orderBy(F.col("version_aplicada").desc())
    cambios = (
        cambios.withColumn("_n", F.row_number().over(ultima)).filter("_n = 1").drop("_n", "mes_anterior")
        .join(actuales.select("appointment_id", F.col("mes_atencion").alias("mes_anterior")), "appointment_id", "left")
    )
    cuarentena = spark.createDataFrame([], esquemas.CTL_CUARENTENA)
    for parte in cuarentenas:
        cuarentena = cuarentena.unionByName(parte)
    ctl_lote = spark.createDataFrame(
        [tuple(m[c] for c in esquemas.CTL_LOTE.fieldNames()) for m in metricas_lotes], esquemas.CTL_LOTE
    )

    destino = carpeta_preparacion(seleccion)
    temporal = destino.with_name(f".{destino.name}.{uuid.uuid4().hex}")
    catalogo.escribir(cambios, temporal / "cambios", publicacion.ESQUEMA_CAMBIOS)
    catalogo.escribir(dim_clinica, temporal / "dim_clinica_datos", esquemas.DIM_CLINICA)
    catalogo.escribir(dim_servicio, temporal / "dim_servicio_datos", esquemas.DIM_SERVICIO)
    catalogo.escribir(dim_profesional, temporal / "dim_profesional_datos", ESQUEMA_DIM_PROFESIONAL)
    catalogo.escribir(cuarentena, temporal / "ctl_cuarentena", esquemas.CTL_CUARENTENA)
    catalogo.escribir(ctl_lote, temporal / "ctl_lote", esquemas.CTL_LOTE)

    totales = {
        "rows_read": sum(m["leidos"] for m in metricas_lotes),
        "rows_rejected": sum(m["invalidos"] for m in metricas_lotes),
    }
    totales["rows_valid"] = totales["rows_read"] - totales["rows_rejected"]
    resumen = {
        "selection_sha256": seleccion.sha256,
        "base_publicacion": base,
        "lotes_procesados": [m["lote_id"] for m in metricas_lotes],
        "lotes_omitidos": omitidos,
        "ultimo_lote_id": metricas_lotes[-1]["lote_id"] if metricas_lotes else None,
        "metricas_por_lote": metricas_lotes,
        **totales,
    }
    guardar_json(temporal / "resumen.json", resumen)
    if destino.exists():
        shutil.rmtree(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    os.replace(temporal, destino)
    return {**totales, "lotes_procesados": resumen["lotes_procesados"], "lotes_omitidos": omitidos,
            "metricas_por_lote": metricas_lotes}


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------


def validar(ruta_seleccion):
    spark = sesion("medicitas-validate")
    seleccion = leer_seleccion(ruta_seleccion, sha256(ruta_seleccion))
    carpeta = carpeta_preparacion(seleccion)
    resumen = leer_json(carpeta / "resumen.json")
    if resumen["selection_sha256"] != seleccion.sha256:
        raise ValidacionFallida("La preparación no corresponde a esta selección")

    cambios = catalogo.leer_carpeta(spark, carpeta / "cambios", publicacion.ESQUEMA_CAMBIOS).cache()
    dim_c = catalogo.leer_carpeta(spark, carpeta / "dim_clinica_datos", esquemas.DIM_CLINICA)
    dim_s = catalogo.leer_carpeta(spark, carpeta / "dim_servicio_datos", esquemas.DIM_SERVICIO)
    dim_p = catalogo.leer_carpeta(spark, carpeta / "dim_profesional_datos", ESQUEMA_DIM_PROFESIONAL)
    ctl_lote = catalogo.leer_carpeta(spark, carpeta / "ctl_lote", esquemas.CTL_LOTE)
    fechas = catalogo.tabla(spark, "dim_fecha").select("fecha_sk")

    obligatorias = [c for c in esquemas.FACT_CITA.fieldNames() if c not in ("cita_original_id", "cerrada_en")]
    reglas = {
        "appointment_id repetido": cambios.groupBy("appointment_id").count().filter("count > 1"),
        "campo obligatorio nulo": cambios.filter(" OR ".join(f"{c} IS NULL" for c in obligatorias)),
        "estado fuera del contrato": cambios.filter(~F.col("estado").isin(*esquemas.ESTADOS)),
        "cita reservada con cierre": cambios.filter((F.col("estado") == "booked") & F.col("cerrada_en").isNotNull()),
        "mes_atencion no coincide con la fecha": cambios.filter(
            F.col("mes_atencion") != F.concat_ws("-", F.substring(F.col("fecha_atencion_sk").cast("string"), 1, 4),
                                                 F.substring(F.col("fecha_atencion_sk").cast("string"), 5, 2))
        ),
        "clinica_sk sin dimensión": cambios.join(dim_c, "clinica_sk", "left_anti"),
        "servicio_sk sin dimensión": cambios.join(dim_s, "servicio_sk", "left_anti"),
        "profesional_sk sin dimensión": cambios.join(dim_p, "profesional_sk", "left_anti"),
        "fecha de creación fuera de dim_fecha": cambios.join(
            fechas, cambios["fecha_creacion_sk"] == fechas["fecha_sk"], "left_anti"),
        "fecha de atención fuera de dim_fecha": cambios.join(
            fechas, cambios["fecha_atencion_sk"] == fechas["fecha_sk"], "left_anti"),
        "dim_clinica con clave repetida": dim_c.groupBy("clinic_id").count().filter("count > 1")
            .unionByName(dim_c.groupBy(F.col("clinica_sk").cast("string").alias("clinic_id")).count().filter("count > 1")),
        "dim_servicio con clave repetida": dim_s.groupBy("service_id").count().filter("count > 1")
            .unionByName(dim_s.groupBy(F.col("servicio_sk").cast("string").alias("service_id")).count().filter("count > 1")),
        "dim_profesional con clave repetida": dim_p.groupBy("profesional_sk").count().filter("count > 1"),
        "dim_profesional con solapes o huecos": versiones_solapadas(dim_p),
        "profesional sin exactamente una versión actual": dim_p.groupBy("practitioner_id")
            .agg(F.sum(F.col("es_actual").cast("int")).alias("actuales")).filter("actuales != 1"),
        "ctl_lote con conteos que no cuadran": ctl_lote.filter(
            "leidos != invalidos + duplicados + obsoletos + aplicados OR aplicados != nuevos + actualizados"),
    }
    fallas = {nombre: df.count() for nombre, df in reglas.items()}
    fallas = {nombre: n for nombre, n in fallas.items() if n}
    validas = cambios.count()
    aplicados = sum(m["aplicados"] for m in resumen["metricas_por_lote"])
    if validas != aplicados:
        fallas["filas preparadas distintas de las aplicadas"] = abs(validas - aplicados)
    rechazadas = sum(fallas.values())
    guardar_json(carpeta / "validacion.json", {
        "selection_sha256": seleccion.sha256, "ok": not fallas, "fallas": fallas,
        "rows_valid": validas if not fallas else 0, "rows_rejected": rechazadas,
    })
    if fallas:
        raise ValidacionFallida("La preparación no pasó la validación: " + ", ".join(sorted(fallas)))
    return {"rows_valid": validas, "rows_rejected": 0}


# ---------------------------------------------------------------------------
# load
# ---------------------------------------------------------------------------


def cargar(ruta_seleccion, interrumpir=None):
    spark = sesion("medicitas-load")
    seleccion = leer_seleccion(ruta_seleccion, sha256(ruta_seleccion))
    carpeta = carpeta_preparacion(seleccion)
    resumen = leer_json(carpeta / "resumen.json")
    validacion = leer_json(carpeta / "validacion.json")
    if not validacion["ok"] or validacion["selection_sha256"] != seleccion.sha256:
        raise ValidacionFallida("No hay una validación aprobada para esta selección")
    if not resumen["lotes_procesados"]:
        # Todos los lotes ya estaban publicados: no hay nada que cambiar.
        publicacion.recuperar(spark)
        vigente = publicacion.vigente()
        return {"rows_applied": 0, "publication_id": vigente["publicacion"] or "sin_publicaciones",
                "sin_cambios": True}
    preparado = {**resumen, "carpeta": str(carpeta)}
    resultado = publicacion.publicar(spark, preparado, id_publicacion(seleccion), interrumpir)
    return {"rows_applied": resultado["rows_applied"], "publication_id": resultado["publication_id"],
            "reconocida": resultado["reconocida"]}


def id_publicacion_de(ruta_seleccion):
    """Identificador de la publicación de una selección (para pruebas y diagnóstico)."""
    return "pub_" + sha256(ruta_seleccion)[:16]
