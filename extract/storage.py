"""Validación, publicación atómica y checkpoint independiente del warehouse."""

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
import re
import uuid

import pyarrow as pa
import pyarrow.parquet as pq

from .schema import SCHEMAS

UTC = timezone.utc
ID = re.compile(r"lote_\d{8}T\d{6}(?:\.\d{6})?Z\Z")


class ExtractionError(Exception):
    """Error operativo sin incluir filas, contraseñas ni cadenas de conexión."""


def stamp(value):
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def instant(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value):
        raise ExtractionError("Timestamp del manifiesto no es UTC")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ExtractionError("Timestamp inválido") from exc


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ExtractionError("JSON ausente o ilegible; no se avanza el checkpoint") from exc


@contextmanager
def exclusive(data):
    (data / "state").mkdir(parents=True, exist_ok=True)
    with (data / "state/extraction.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ExtractionError("Ya existe una extracción activa en este volumen") from exc
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def validate_batch(path, manifest=None):
    reading = manifest is None
    if reading:
        manifest = read_json(path / "_MANIFEST.json")
    required = {"batch_id", "kind", "window_from", "window_to", "extracted_at",
                "schema_version", "previous_batch_id", "entities", "status"}
    if not isinstance(manifest, dict) or set(manifest) != required:
        raise ExtractionError("Campos de manifiesto incompatibles con contrato 1")
    batch_id = manifest["batch_id"]
    if not isinstance(batch_id, str) or not ID.fullmatch(batch_id):
        raise ExtractionError("Identificador de lote inválido")
    if path.name not in (batch_id, "batch_id=" + batch_id):
        raise ExtractionError("El manifiesto no corresponde a su directorio")
    end = instant(manifest["window_to"])
    try:
        id_cut = datetime.strptime(batch_id[5:], "%Y%m%dT%H%M%S.%fZ" if "." in batch_id else "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError as exc:
        raise ExtractionError("Identificador de lote con fecha inválida") from exc
    if id_cut != end:
        raise ExtractionError("El identificador no corresponde al corte")
    start = manifest["window_from"]
    if manifest["kind"] == "initial":
        if start is not None or manifest["previous_batch_id"] is not None:
            raise ExtractionError("Lote inicial con predecesor")
    elif manifest["kind"] == "incremental":
        if instant(start) >= end or not isinstance(manifest["previous_batch_id"], str) or not ID.fullmatch(manifest["previous_batch_id"]):
            raise ExtractionError("Ventana o predecesor inválido")
    else:
        raise ExtractionError("Tipo de lote desconocido")
    if instant(manifest["extracted_at"]) < end or manifest["status"] != "COMPLETE" or manifest["schema_version"] != "1":
        raise ExtractionError("Lote incompleto o versión incompatible")
    entities = manifest["entities"]
    if not isinstance(entities, dict) or set(entities) != set(SCHEMAS):
        raise ExtractionError("Entidades incompatibles con contrato 1")
    expected_paths = {"_MANIFEST.json"} if reading else set()
    lower = instant(start) if start is not None else None
    for entity, schema in SCHEMAS.items():
        meta = entities[entity]
        if not isinstance(meta, dict) or set(meta) != {"row_count", "files"} or type(meta["row_count"]) is not int or meta["row_count"] < 0:
            raise ExtractionError("Conteo inválido")
        files = meta["files"]
        if not isinstance(files, list) or not files or any(not isinstance(f, str) or not re.fullmatch(entity + r"/part-\d{5}\.parquet", f) for f in files) or len(files) != len(set(files)):
            raise ExtractionError("Lista de archivos inválida")
        count = 0
        for name in files:
            file = path / name
            if file.is_symlink() or file.parent.is_symlink():
                raise ExtractionError("El lote no admite enlaces simbólicos")
            try:
                parquet = pq.ParquetFile(file)
                if not parquet.schema_arrow.equals(schema, check_metadata=False):
                    raise ExtractionError("Esquema Parquet incompatible")
                for batch in parquet.iter_batches(batch_size=8192):
                    for field, column in zip(schema, batch.columns):
                        if not field.nullable and column.null_count:
                            raise ExtractionError("Nulo en columna obligatoria")
                    for row in batch.to_pylist():
                        if entity == "appointments" and not ((lower is None or lower < row["updated_at"]) and row["updated_at"] <= end):
                            raise ExtractionError("Cita fuera de la ventana")
                    count += batch.num_rows
            except (OSError, pa.ArrowException) as exc:
                raise ExtractionError("Parquet ausente o ilegible") from exc
            expected_paths.add(name)
        if count != meta["row_count"]:
            raise ExtractionError("El conteo no coincide con el manifiesto")
    actual = {p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()}
    if actual != expected_paths:
        raise ExtractionError("Archivos fuera del manifiesto")
    return manifest


def checkpoint(data, manifest):
    # Puede quedar un temporal si se interrumpe antes de replace; nunca se lee.
    target = data / "state/extraction.json"
    temp = target.with_name(".extraction-" + uuid.uuid4().hex + ".tmp")
    write_json(temp, {"batch_id": manifest["batch_id"], "window_to": manifest["window_to"]})
    os.replace(temp, target)
    sync_dir(target.parent)


def recover(data):
    """Valida toda la cadena; recupera publicación sin checkpoint, sin reextraer."""
    target = data / "state/extraction.json"
    current = read_json(target) if target.exists() else None
    if current is not None and (not isinstance(current, dict) or set(current) != {"batch_id", "window_to"}):
        raise ExtractionError("Checkpoint inválido")
    previous = None
    found = current is None
    for path in sorted((data / "raw").glob("batch_id=*")):
        if path.is_symlink() or not path.is_dir():
            raise ExtractionError("Directorio publicado inválido")
        manifest = validate_batch(path)
        if manifest["previous_batch_id"] != (previous["batch_id"] if previous else None) or manifest["window_from"] != (previous["window_to"] if previous else None):
            raise ExtractionError("Cadena de lotes rota o bifurcada")
        if current and current["batch_id"] == manifest["batch_id"]:
            if current["window_to"] != manifest["window_to"]:
                raise ExtractionError("Checkpoint no coincide con lote")
            found = True
        previous = manifest
    if not found:
        raise ExtractionError("Checkpoint sin lote publicado")
    recovered = previous is not None and (current is None or previous["batch_id"] != current["batch_id"])
    if recovered:
        # El proceso anterior pudo morir entre rename y fsync del padre.
        # Persistir esa publicación antes de hacer durable el checkpoint.
        sync_dir(data / "raw")
        sync_dir(data / "raw/_tmp")
        checkpoint(data, previous)
    return previous, recovered
