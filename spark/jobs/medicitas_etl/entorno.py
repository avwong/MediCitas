"""Rutas del volumen compartido, sesión de Spark y escritura atómica de JSON.

Todo el pipeline monta el mismo volumen en `/data` (contrato 4, sección 1.2).
`MEDICITAS_DATA_DIR` permite apuntar a otra carpeta en las pruebas.
"""

import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Rutas:
    datos: Path

    @property
    def crudo(self):
        return self.datos / "raw"

    @property
    def staging(self):
        return self.datos / "staging"

    @property
    def warehouse(self):
        return self.datos / "warehouse"

    @property
    def control(self):
        """Registro durable del publicador: qué publicación está vigente y cuáles quedaron a medias."""
        return self.warehouse / "_control"


def rutas():
    return Rutas(Path(os.environ.get("MEDICITAS_DATA_DIR", "/data")))


def uri(ruta):
    """Spark necesita el esquema `file:` para no confundir rutas locales con HDFS.

    No se usa `Path.as_uri()`: codifica el `=` de `batch_id=...` y Spark no lo decodifica.
    """
    return "file://" + str(Path(ruta).resolve())


def sesion(nombre):
    """Spark en modo local, en UTC, con el catálogo de Hive.

    Con `MEDICITAS_METASTORE_URI` usa el Hive Metastore compartido con Spark
    Thrift Server; sin ella (pruebas) usa un metastore Derby local.
    """
    from pyspark.sql import SparkSession

    r = rutas()
    constructor = (
        SparkSession.builder.master(os.environ.get("MEDICITAS_SPARK_MASTER", "local[2]"))
        .appName(nombre)
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.parquet.outputTimestampType", "TIMESTAMP_MICROS")
        .config("spark.sql.warehouse.dir", uri(r.warehouse))
        .config("spark.sql.shuffle.partitions", os.environ.get("MEDICITAS_SPARK_SHUFFLE_PARTITIONS", "4"))
        .config("spark.driver.memory", os.environ.get("MEDICITAS_SPARK_DRIVER_MEMORY", "1g"))
        .config("spark.ui.enabled", "false")
        # Se publican archivos que nadie más modifica; los _SUCCESS solo ensucian.
        .config("spark.hadoop.mapreduce.fileoutputcommitter.marksuccessfuljobs", "false")
    )
    metastore = os.environ.get("MEDICITAS_METASTORE_URI")
    if metastore:
        constructor = constructor.config("spark.hadoop.hive.metastore.uris", metastore)
    else:
        derby = os.environ.get("MEDICITAS_DERBY_DIR", str(r.datos / "metastore_local"))
        constructor = constructor.config(
            "spark.hadoop.javax.jdo.option.ConnectionURL",
            f"jdbc:derby:;databaseName={derby}/metastore_db;create=true",
        ).config("spark.driver.extraJavaOptions", f"-Dderby.system.home={derby}")
    return constructor.enableHiveSupport().getOrCreate()


def guardar_json(ruta, valor):
    """Escribe un JSON completo o nada: archivo temporal, fsync y renombre atómico."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f".{ruta.name}.{uuid.uuid4().hex}")
    with temporal.open("x", encoding="utf-8") as archivo:
        json.dump(valor, archivo, ensure_ascii=False, sort_keys=True, indent=2, default=str)
        archivo.write("\n")
        archivo.flush()
        os.fsync(archivo.fileno())
    os.replace(temporal, ruta)
    descriptor = os.open(ruta.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def leer_json(ruta):
    with Path(ruta).open(encoding="utf-8") as archivo:
        return json.load(archivo)
