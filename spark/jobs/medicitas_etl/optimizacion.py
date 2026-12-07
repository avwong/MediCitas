"""Experimento de optimización medida (E2-12): poda de particiones por mes de atención.

Pregunta: ¿cuánto ahorra particionar `fact_cita` por `mes_atencion` en la
consulta típica del dashboard, los indicadores de una clínica en un mes?

Variantes, sobre exactamente las mismas filas:

- **A, sin partición:** un solo directorio Parquet; `mes_atencion` es una
  columna común. Spark lee todos los archivos y filtra fila por fila (a lo sumo
  descarta grupos de filas por sus estadísticas).
- **B, particionada:** un directorio por `mes_atencion`, como el warehouse.
  El filtro del mes se vuelve un `PartitionFilters` y Spark ni abre los
  archivos de los demás meses.

Condiciones controladas: mismos datos, misma sesión y misma consulta; Spark
local con la misma configuración; sin caché de Spark entre corridas
(`clearCache`); AQE desactivado para que el plan y sus métricas sean
comparables; corridas intercaladas A, B, A, B... para repartir por igual el
efecto de la caché de disco del sistema operativo. La primera corrida de cada
variante (en frío) se informa aparte y no entra en la estadística.

Uso:

    python -m medicitas_etl.optimizacion --origen sintetico --filas 2000000 --semilla 2026
    python -m medicitas_etl.optimizacion --origen warehouse

Deja el informe en `/data/experimentos/particiones/<marca>/` (JSON con las
mediciones crudas y un resumen en Markdown).
"""

import argparse
import json
import shutil
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from pyspark.sql import functions as F

from . import esquemas
from .entorno import guardar_json, rutas, sesion, uri

CLINICAS = (
    ("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", 5),
    ("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", 3),
    ("cccccccc-cccc-4ccc-8ccc-cccccccccccc", 2),
)

CONSULTA = """
SELECT
    count(*)                                                                  AS citas,
    sum(CASE WHEN estado = 'booked'      THEN 1 ELSE 0 END)                   AS booked,
    sum(CASE WHEN estado = 'attended'    THEN 1 ELSE 0 END)                   AS attended,
    sum(CASE WHEN estado = 'no_show'     THEN 1 ELSE 0 END)                   AS no_show,
    sum(CASE WHEN estado = 'cancelled'   THEN 1 ELSE 0 END)                   AS cancelled,
    sum(CASE WHEN estado = 'rescheduled' THEN 1 ELSE 0 END)                   AS rescheduled,
    sum(CASE WHEN estado = 'no_show' THEN 1 ELSE 0 END)
      / nullif(sum(CASE WHEN estado IN ('attended', 'no_show') THEN 1 ELSE 0 END), 0) AS ausentismo,
    sum(CASE WHEN estado = 'cancelled' THEN 1 ELSE 0 END)
      / nullif(sum(CASE WHEN estado <> 'rescheduled' THEN 1 ELSE 0 END), 0)  AS cancelacion,
    avg(CASE WHEN estado <> 'rescheduled' THEN anticipacion_horas END)        AS anticipacion_promedio_horas
FROM {tabla}
WHERE clinic_id = '{clinica}' AND mes_atencion = '{mes}'
"""


# ---------------------------------------------------------------------------
# Datos
# ---------------------------------------------------------------------------


def generar(spark, filas, semilla, meses=36, inicio="2024-01-01"):
    """Hechos sintéticos y reproducibles con el esquema del contrato 2.

    Misma semilla y misma cantidad de filas dan exactamente los mismos datos.
    Reparte las clínicas 5:3:2, los meses de forma uniforme y los estados como
    el generador de rendimiento (40 % atendidas, 30 % reservadas, 10 % de cada uno de
    los otros tres).
    """
    total = sum(peso for _, peso in CLINICAS)
    base = spark.range(filas).withColumn("_u", F.rand(semilla)).withColumn("_v", F.rand(semilla + 1)) \
        .withColumn("_w", F.rand(semilla + 2))
    clinica = F.lit(CLINICAS[-1][0])
    acumulado = 0
    limites = []
    for clinic_id, peso in CLINICAS:
        acumulado += peso / total
        limites.append((acumulado, clinic_id))
    for limite, clinic_id in reversed(limites):
        clinica = F.when(F.col("_u") < limite, F.lit(clinic_id)).otherwise(clinica)
    estado = (
        F.when(F.col("_v") < 0.40, "attended").when(F.col("_v") < 0.70, "booked")
        .when(F.col("_v") < 0.80, "no_show").when(F.col("_v") < 0.90, "cancelled").otherwise("rescheduled")
    )
    mes = (F.col("id") % meses).cast("int")
    atencion = F.expr(f"timestamp'{inicio} 14:00:00'") + F.make_interval(F.lit(0), mes, F.lit(0),
                                                                         (F.col("id") % 28).cast("int"))
    anticipacion = F.round(F.col("_w") * 720, 1)
    creada = atencion - F.make_interval(F.lit(0), F.lit(0), F.lit(0), F.lit(0),
                                        F.floor(anticipacion).cast("int"))
    return base.select(
        F.sha2(F.concat_ws("-", F.lit(semilla), F.col("id")), 256).substr(1, 32).alias("appointment_id"),
        clinica.alias("clinic_id"),
        (F.col("id") % 3 + 1).alias("clinica_sk"),
        (F.col("id") % 36 + 1).alias("profesional_sk"),
        (F.col("id") % 9 + 1).alias("servicio_sk"),
        F.date_format(creada, "yyyyMMdd").cast("int").alias("fecha_creacion_sk"),
        F.date_format(atencion, "yyyyMMdd").cast("int").alias("fecha_atencion_sk"),
        estado.alias("estado"),
        F.lit(None).cast("string").alias("cita_original_id"),
        creada.alias("creada_en"),
        atencion.alias("atencion_programada"),
        (atencion + F.expr("INTERVAL 30 MINUTES")).alias("atencion_termina"),
        F.lit(None).cast("timestamp").alias("cerrada_en"),
        ((atencion.cast("double") - creada.cast("double")) / 3600.0).alias("anticipacion_horas"),
        F.lit(1).alias("version_aplicada"),
        F.lit("experimento").alias("lote_id"),
        F.current_timestamp().alias("cargado_en"),
        F.date_format(atencion, "yyyy-MM").alias("mes_atencion"),
    )


def preparar_variantes(spark, hechos, carpeta):
    """Escribe las dos variantes con las mismas filas y la misma cantidad de archivos.

    Ambas quedan con un archivo por mes en total. En A cada archivo mezcla
    meses al azar, como una tabla que se va cargando lote a lote; en B cada
    archivo vive en el directorio de su mes.
    """
    if carpeta.exists():
        shutil.rmtree(carpeta)
    meses = hechos.select("mes_atencion").distinct().count()
    hechos = hechos.select(esquemas.FACT_CITA.fieldNames())
    hechos.repartition(meses).write.parquet(uri(carpeta / "sin_particion"))
    hechos.repartition(meses, "mes_atencion").write.partitionBy("mes_atencion").parquet(uri(carpeta / "particionada"))
    return meses


# ---------------------------------------------------------------------------
# Medición
# ---------------------------------------------------------------------------


def _metricas_escaneo(df):
    """Métricas del nodo que lee Parquet en el plan ejecutado."""
    plan = df._jdf.queryExecution().executedPlan()
    hojas = plan.collectLeaves()
    resultado = {}
    for i in range(hojas.size()):
        hoja = hojas.apply(i)
        if "FileSourceScanExec" not in hoja.getClass().getName():
            continue
        metricas = hoja.metrics()
        for clave, nombre in (("numFiles", "archivos_leidos"), ("filesSize", "bytes_leidos"),
                              ("numOutputRows", "filas_leidas"), ("numPartitions", "particiones_leidas")):
            valor = metricas.get(clave)
            if valor.isDefined():
                resultado[nombre] = int(valor.get().value())
    return resultado


def _plan(spark, sql):
    texto = spark.sql(sql)._jdf.queryExecution().executedPlan().toString()
    lineas = [l.strip() for l in texto.splitlines() if "FileScan" in l or "PartitionFilters" in l]
    return lineas


def medir(spark, tablas, clinica, mes, repeticiones):
    consultas = {nombre: CONSULTA.format(tabla=tabla, clinica=clinica, mes=mes) for nombre, tabla in tablas.items()}
    corridas = {nombre: [] for nombre in tablas}
    resultados = {}
    # Ronda 0 en frío y luego `repeticiones` rondas intercaladas.
    for ronda in range(repeticiones + 1):
        orden = list(tablas) if ronda % 2 == 0 else list(reversed(tablas))
        for nombre in orden:
            spark.catalog.clearCache()
            df = spark.sql(consultas[nombre])
            inicio = time.perf_counter()
            filas = df.collect()
            segundos = time.perf_counter() - inicio
            corridas[nombre].append({"ronda": ronda, "segundos": round(segundos, 4), **_metricas_escaneo(df)})
            resultados[nombre] = [f.asDict() for f in filas]
    return consultas, corridas, resultados


def resumir(corridas):
    resumen = {}
    for nombre, lista in corridas.items():
        calientes = [c["segundos"] for c in lista if c["ronda"] > 0]
        resumen[nombre] = {
            "frio_segundos": lista[0]["segundos"],
            "corridas": len(calientes),
            "media": round(statistics.mean(calientes), 4),
            "mediana": round(statistics.median(calientes), 4),
            "desvio": round(statistics.stdev(calientes), 4) if len(calientes) > 1 else 0.0,
            "minimo": min(calientes),
            "maximo": max(calientes),
            "archivos_leidos": lista[-1].get("archivos_leidos"),
            "bytes_leidos": lista[-1].get("bytes_leidos"),
            "filas_leidas": lista[-1].get("filas_leidas"),
            "particiones_leidas": lista[-1].get("particiones_leidas"),
        }
    return resumen


def _markdown(informe):
    r = informe["resumen"]
    a, b = r["A_sin_particion"], r["B_particionada"]
    filas = [
        "| Métrica | A: sin partición | B: particionada |",
        "| --- | --- | --- |",
        f"| Mediana de {a['corridas']} corridas (s) | {a['mediana']} | {b['mediana']} |",
        f"| Media ± desvío (s) | {a['media']} ± {a['desvio']} | {b['media']} ± {b['desvio']} |",
        f"| Mínimo / máximo (s) | {a['minimo']} / {a['maximo']} | {b['minimo']} / {b['maximo']} |",
        f"| Primera corrida, en frío (s) | {a['frio_segundos']} | {b['frio_segundos']} |",
        f"| Archivos leídos | {a['archivos_leidos']} | {b['archivos_leidos']} |",
        f"| Bytes leídos | {a['bytes_leidos']} | {b['bytes_leidos']} |",
        f"| Filas que salen del escaneo | {a['filas_leidas']} | {b['filas_leidas']} |",
    ]
    corridas = ["| Variante | " + " | ".join(f"R{c['ronda']}" for c in informe["corridas"]["A_sin_particion"]) + " |",
                "| --- |" + " --- |" * len(informe["corridas"]["A_sin_particion"])]
    for nombre, lista in informe["corridas"].items():
        corridas.append(f"| {nombre} | " + " | ".join(str(c["segundos"]) for c in lista) + " |")
    return "\n".join([
        "# Experimento E2-12: poda de particiones",
        "",
        f"- Fecha: {informe['fecha']}",
        f"- Datos: {informe['datos']}",
        f"- Consulta: indicadores de la clínica `{informe['clinica']}` en `{informe['mes']}`",
        f"- Resultados equivalentes: **{'sí' if informe['resultados_iguales'] else 'NO'}**",
        f"- Mejora de la mediana: **{informe['aceleracion_mediana']}×**",
        "",
        *filas,
        "",
        "Corridas individuales (R0 = en frío, fuera de la estadística):",
        "",
        *corridas,
        "",
        "Plan de A:", "", *[f"    {l}" for l in informe["plan"]["A_sin_particion"]], "",
        "Plan de B:", "", *[f"    {l}" for l in informe["plan"]["B_particionada"]], "",
    ])


def main(argumentos=None):
    parser = argparse.ArgumentParser(prog="medicitas_etl.optimizacion")
    parser.add_argument("--origen", choices=("sintetico", "warehouse"), default="sintetico")
    parser.add_argument("--filas", type=int, default=2_000_000)
    parser.add_argument("--semilla", type=int, default=2026)
    parser.add_argument("--repeticiones", type=int, default=5)
    parser.add_argument("--clinica")
    parser.add_argument("--mes")
    args = parser.parse_args(argumentos)
    if args.repeticiones < 3:
        parser.error("el enunciado pide al menos tres ejecuciones por variante")

    spark = sesion("medicitas-optimizacion")
    # Plan estable y métricas por nodo: sin AQE ni caché entre corridas.
    spark.conf.set("spark.sql.adaptive.enabled", "false")

    marca = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    carpeta = rutas().datos / "experimentos" / "particiones" / marca
    if args.origen == "warehouse":
        hechos = spark.table(f"{esquemas.BASE}.fact_cita")
        datos = "warehouse publicado (vista fact_cita)"
    else:
        hechos = generar(spark, args.filas, args.semilla)
        datos = f"sintéticos, {args.filas} filas, semilla {args.semilla}, 36 meses, 3 clínicas"
    meses = preparar_variantes(spark, hechos, carpeta / "datos")
    total = spark.read.parquet(uri(carpeta / "datos" / "sin_particion")).count()

    spark.read.parquet(uri(carpeta / "datos" / "sin_particion")).createOrReplaceTempView("hechos_sin_particion")
    spark.read.parquet(uri(carpeta / "datos" / "particionada")).createOrReplaceTempView("hechos_particionada")
    tablas = {"A_sin_particion": "hechos_sin_particion", "B_particionada": "hechos_particionada"}

    if args.clinica and args.mes:
        clinica, mes = args.clinica, args.mes
    else:
        # El mes y la clínica con más citas: el caso que más le cuesta a B.
        fila = spark.table("hechos_particionada").groupBy("clinic_id", "mes_atencion").count() \
            .orderBy(F.desc("count"), "clinic_id", "mes_atencion").first()
        clinica, mes = fila["clinic_id"], fila["mes_atencion"]

    consultas, corridas, resultados = medir(spark, tablas, clinica, mes, args.repeticiones)
    resumen = resumir(corridas)
    iguales = resultados["A_sin_particion"] == resultados["B_particionada"]
    informe = {
        "fecha": marca,
        "datos": f"{datos}; {total} filas, {meses} meses",
        "filas": total,
        "meses": meses,
        "clinica": clinica,
        "mes": mes,
        "repeticiones": args.repeticiones,
        "condiciones": {
            "spark": spark.version,
            "master": spark.sparkContext.master,
            "aqe": False,
            "shuffle_partitions": spark.conf.get("spark.sql.shuffle.partitions"),
        },
        "consulta": consultas["B_particionada"],
        "resultado": resultados["B_particionada"],
        "resultados_iguales": iguales,
        "plan": {nombre: _plan(spark, sql) for nombre, sql in consultas.items()},
        "corridas": corridas,
        "resumen": resumen,
        "aceleracion_mediana": round(resumen["A_sin_particion"]["mediana"] / resumen["B_particionada"]["mediana"], 2),
    }
    guardar_json(carpeta / "informe.json", informe)
    (carpeta / "informe.md").write_text(_markdown(informe), encoding="utf-8")
    shutil.rmtree(carpeta / "datos", ignore_errors=True)
    print(_markdown(informe))
    print(f"\nInforme: {carpeta}")
    return (0 if iguales else 1), carpeta


if __name__ == "__main__":
    sys.exit(main()[0])
