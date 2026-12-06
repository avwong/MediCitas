"""Lectura de la selección de Airflow y de los lotes crudos (contrato 1).

Un lote existe para el ETL solo si su `_MANIFEST.json` dice `COMPLETE`. Antes
de usarlo se comprueba que los archivos declarados existan y que la cantidad de
filas leída coincida con la del manifiesto: un lote incompleto o alterado
detiene el job en lugar de cargarse a medias.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import esquemas
from .entorno import leer_json, rutas, uri

LOTE = re.compile(r"lote_\d{8}T\d{6}(?:\.\d{6})?Z")


class LoteInvalido(Exception):
    """El lote o la selección no cumplen el contrato; reintentar no lo arregla."""


@dataclass(frozen=True)
class Lote:
    batch_id: str
    tipo: str
    ventana_desde: datetime | None
    ventana_hasta: datetime
    carpeta: Path
    manifiesto: dict


@dataclass(frozen=True)
class Seleccion:
    run_key: str
    modo: str
    lotes: tuple
    sha256: str


def _instante(valor):
    if valor is None:
        return None
    return datetime.fromisoformat(valor.replace("Z", "+00:00"))


def leer_seleccion(ruta, sha256):
    """Lee la selección inmutable que fija Airflow y sus manifiestos, en orden."""
    datos = leer_json(ruta)
    ids = datos.get("batch_ids")
    if not ids or not all(isinstance(i, str) and LOTE.fullmatch(i) for i in ids):
        raise LoteInvalido("La selección no trae identificadores de lote válidos")
    if ids != sorted(ids) or len(set(ids)) != len(ids):
        raise LoteInvalido("Los lotes de la selección deben venir ordenados y sin repetir")
    lotes = tuple(leer_lote(i) for i in ids)
    return Seleccion(
        run_key=datos.get("run_key") or Path(ruta).parent.name,
        modo=(datos.get("selector") or {}).get("mode", "auto"),
        lotes=lotes,
        sha256=sha256,
    )


def leer_lote(batch_id):
    carpeta = rutas().crudo / f"batch_id={batch_id}"
    manifiesto_ruta = carpeta / "_MANIFEST.json"
    if not manifiesto_ruta.is_file():
        raise LoteInvalido(f"{batch_id}: no tiene manifiesto; para el ETL no existe")
    manifiesto = leer_json(manifiesto_ruta)
    if manifiesto.get("status") != "COMPLETE" or manifiesto.get("batch_id") != batch_id:
        raise LoteInvalido(f"{batch_id}: el manifiesto no está COMPLETE o no corresponde al lote")
    if manifiesto.get("schema_version") != "1":
        raise LoteInvalido(f"{batch_id}: versión de esquema no soportada")
    if manifiesto.get("kind") not in ("initial", "incremental"):
        raise LoteInvalido(f"{batch_id}: tipo de lote desconocido")
    for entidad in esquemas.ENTIDADES:
        datos = manifiesto.get("entities", {}).get(entidad)
        if not datos:
            raise LoteInvalido(f"{batch_id}: falta la entidad {entidad} en el manifiesto")
        for archivo in datos["files"]:
            ruta = (carpeta / archivo).resolve()
            if carpeta.resolve() not in ruta.parents or not ruta.is_file():
                raise LoteInvalido(f"{batch_id}: archivo declarado inexistente o fuera del lote")
    return Lote(
        batch_id=batch_id,
        tipo=manifiesto["kind"],
        ventana_desde=_instante(manifiesto.get("window_from")),
        ventana_hasta=_instante(manifiesto["window_to"]),
        carpeta=carpeta,
        manifiesto=manifiesto,
    )


def leer_entidad(spark, lote, entidad):
    """Lee una entidad con su esquema explícito y comprueba el conteo del manifiesto."""
    declarado = lote.manifiesto["entities"][entidad]
    esquema = esquemas.CRUDO[entidad]
    if declarado["files"]:
        df = spark.read.schema(esquema).parquet(*[uri(lote.carpeta / f) for f in declarado["files"]])
    else:
        df = spark.createDataFrame([], esquema)
    leidas = df.count()
    if leidas != declarado["row_count"]:
        raise LoteInvalido(
            f"{lote.batch_id}: {entidad} tiene {leidas} filas y el manifiesto declara {declarado['row_count']}"
        )
    return df
