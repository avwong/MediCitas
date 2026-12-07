"""Selección recuperable de crudo y enlace explícito con los jobs del ETL."""

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import signal
import subprocess
import time
import uuid

LOG = logging.getLogger(__name__)
BATCH = r"lote_\d{8}T\d{6}(?:\.\d{6})?Z"
SELECTOR_SCHEMA = {
    "type": "object",
    "oneOf": [
        {"properties": {"mode": {"const": "auto"}}, "required": ["mode"], "additionalProperties": False},
        {"properties": {"mode": {"const": "batch"}, "batch_id": {"type": "string", "pattern": "^" + BATCH + "$"}},
         "required": ["mode", "batch_id"], "additionalProperties": False},
        {"properties": {"mode": {"const": "period"},
                        "from": {"type": "string", "format": "date-time", "pattern": "Z$"},
                        "to": {"type": "string", "format": "date-time", "pattern": "Z$"}},
         "required": ["mode", "from", "to"], "additionalProperties": False},
    ],
}


class PendingIntegration(Exception):
    """Falta una implementación/configuración real de los compañeros."""


class InvalidSelection(Exception):
    """Solicitud o referencia inválida: no debe reintentarse sin corregirla."""


def utc(value):
    if not isinstance(value, str) or not value.endswith("Z"):
        raise InvalidSelection("Los límites deben ser timestamps UTC terminados en Z")
    try:
        result = datetime.fromisoformat(value[:-1] + "+00:00")
        if result.tzinfo is None:
            raise ValueError
        return result
    except ValueError as exc:
        raise InvalidSelection("Timestamp inválido") from exc


def validate_selector(value):
    from jsonschema import Draft202012Validator, FormatChecker
    if not Draft202012Validator(SELECTOR_SCHEMA, format_checker=FormatChecker()).is_valid(value):
        raise InvalidSelection("Selector inválido; usar auto, batch o period con sus campos exactos")
    if value["mode"] == "period" and utc(value["from"]) >= utc(value["to"]):
        raise InvalidSelection("El inicio del periodo debe ser anterior al fin")
    return value


def run_directory(dag_id, run_id):
    key = hashlib.sha256((dag_id + "\n" + run_id).encode()).hexdigest()
    root = Path(os.environ.get("MEDICITAS_RUNS_DIR", "/opt/airflow/pipeline_runs"))
    directory = root / key
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def sync_dir(directory):
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def save(path, value):
    temp = path.with_name("." + path.name + "." + uuid.uuid4().hex)
    with temp.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)
    sync_dir(path.parent)


def read(path):
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


@contextmanager
def run_lock(directory):
    with (directory / ".lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("La misma ejecución ya tiene una tarea activa") from exc
        yield


def extractor(*arguments):
    python = os.environ.get("MEDICITAS_EXTRACT_PYTHON", "/opt/extractor/bin/python")
    data = os.environ.get("MEDICITAS_DATA_DIR", "/data")
    result = run_command([python, "-m", "extract", "--data", data, *arguments], timeout=180, capture=True)
    if result.returncode:
        # No propaga filas, DSN ni un traceback potencialmente sensible al log.
        raise RuntimeError("El extractor falló; conserva el lote/estado previo y se puede reintentar")
    return json.loads(result.stdout)


def run_command(command, *, timeout, capture=False):
    """Al abortar una tarea, detener también los descendientes locales del job."""
    process = subprocess.Popen(command, text=True, start_new_session=True,
                               stdout=subprocess.PIPE if capture else None,
                               stderr=subprocess.PIPE if capture else None)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    except BaseException:
        # Incluye timeout de la tarea Airflow. No deja un spark-submit local
        # ejecutándose mientras el scheduler inicia el siguiente intento.
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except (ProcessLookupError, subprocess.TimeoutExpired):
            pass
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
        raise
    finally:
        if process.stdout:
            process.stdout.close()
        if process.stderr:
            process.stderr.close()


def catalog():
    root = Path(os.environ.get("MEDICITAS_DATA_DIR", "/data")) / "raw"
    result = []
    previous = None
    for path in sorted(root.glob("batch_id=*")):
        batch_id = path.name.removeprefix("batch_id=")
        if not re.fullmatch(BATCH, batch_id) or path.is_symlink():
            raise InvalidSelection("Directorio de lote inválido")
        manifest = extractor("validate", batch_id)
        if manifest["previous_batch_id"] != (previous["batch_id"] if previous else None):
            raise InvalidSelection("Cadena publicada discontinua")
        if manifest["window_from"] != (previous["window_to"] if previous else None):
            raise InvalidSelection("Ventanas publicadas discontinuas")
        result.append(manifest)
        previous = manifest
    return result


def select_batches(directory, selector):
    """Fija la selección antes de XCom; los reintentos conservan los mismos lotes."""
    validate_selector(selector)
    destination = directory / "selection.json"
    with run_lock(directory):
        if destination.exists():
            saved = read(destination)
            if saved["selector"] != selector:
                raise InvalidSelection("No se pueden cambiar parámetros de una ejecución ya seleccionada")
            for batch_id in saved["batch_ids"]:
                extractor("validate", batch_id)
            return selection_reference(directory)
        intent_path = directory / "intent.json"
        batches = catalog()
        if intent_path.exists():
            intent = read(intent_path)
            if intent["selector"] != selector:
                raise InvalidSelection("El reintento debe conservar los parámetros originales")
        else:
            intent = {"selector": selector, "baseline": batches[-1]["batch_id"] if batches else None}
            save(intent_path, intent)
        extraction_metrics = None
        if selector["mode"] == "auto":
            # Si el proceso murió después de publicar y antes de guardar selection,
            # reutiliza el primer lote posterior al baseline en lugar de extraer otro.
            baseline = intent["baseline"]
            if baseline is not None and baseline not in {b["batch_id"] for b in batches}:
                raise InvalidSelection("Desapareció el lote base de la ejecución")
            after = [b for b in batches if baseline is None or b["batch_id"] > baseline]
            if after:
                target = after[0]["batch_id"]
            else:
                extraction_metrics = extractor("run")
                target = extraction_metrics["batch_id"]
                batches = catalog()
            # Hasta acordar el estado de aplicación del publicador, reenviar toda
            # la cadena evita abandonar lotes cuya transformación/carga falló.
            chosen = [b for b in batches if b["batch_id"] <= target]
        elif selector["mode"] == "batch":
            chosen = [b for b in batches if b["batch_id"] == selector["batch_id"]]
        else:
            chosen = [b for b in batches if utc(selector["from"]) < utc(b["window_to"]) <= utc(selector["to"])]
        if not chosen:
            raise InvalidSelection("La selección no contiene lotes completos")
        selection = {
            "run_key": directory.name, "selector": selector,
            "batch_ids": [b["batch_id"] for b in chosen],
            "manifests": [str(Path(os.environ.get("MEDICITAS_DATA_DIR", "/data")) / "raw" /
                              ("batch_id=" + b["batch_id"]) / "_MANIFEST.json") for b in chosen],
            "rows_read": sum(b["entities"]["appointments"]["row_count"] for b in chosen),
            "extraction_metrics": extraction_metrics,
        }
        save(destination, selection)
        return selection_reference(directory)


def selection_reference(directory):
    path = directory / "selection.json"
    return {"run_key": directory.name, "selection_path": str(path),
            "selection_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def verify_reference(directory, reference):
    if reference != selection_reference(directory):
        raise InvalidSelection("La referencia no corresponde a la selección inmutable de esta ejecución")
    return read(directory / "selection.json")


def external_stage(directory, stage, reference):
    """Enlace CLI propuesto; no sustituye ningún job de Spark ni publica tablas."""
    verify_reference(directory, reference)
    value = os.environ.get("MEDICITAS_" + stage.upper() + "_COMMAND", "")
    if not value:
        raise PendingIntegration(f"Falta configurar el comando de {stage} (MEDICITAS_{stage.upper()}_COMMAND); no se produjo warehouse")
    try:
        command = json.loads(value)
    except ValueError as exc:
        raise InvalidSelection("El comando del job debe ser un arreglo JSON de argumentos") from exc
    if not isinstance(command, list) or not command or any(not isinstance(item, str) or not item for item in command):
        raise InvalidSelection("Comando externo inválido")
    report = directory / (stage + "-" + uuid.uuid4().hex + ".json")
    # Se pasa una lista sin shell; ningún parámetro del usuario define ejecutables.
    result = run_command(command + ["--selection", reference["selection_path"], "--result", str(report)],
                         timeout=int(os.environ.get("MEDICITAS_JOB_TIMEOUT_SECONDS", "1800")))
    if result.returncode:
        raise RuntimeError(f"El job de {stage} terminó con código {result.returncode}")
    if not report.exists():
        raise RuntimeError("El job no entregó evidencia de finalización")
    payload = read(report)
    required = {"rows_read", "rows_valid", "rows_rejected"} if stage == "transform" else {"rows_valid", "rows_rejected"} if stage == "validate" else {"rows_applied"}
    if not isinstance(payload, dict) or payload.get("status") != "COMPLETE" or payload.get("stage") != stage or payload.get("selection_sha256") != reference["selection_sha256"]:
        raise RuntimeError("El reporte no corresponde al trabajo solicitado")
    if any(type(payload.get(key)) is not int or payload[key] < 0 for key in required):
        raise RuntimeError("El job no entregó sus cantidades reales")
    if stage == "load" and (not isinstance(payload.get("publication_id"), str) or not payload["publication_id"]):
        raise RuntimeError("Falta la referencia de publicación confirmada del warehouse")
    save(directory / (stage + ".json"), payload)
    return {key: payload[key] for key in required}


def execute_stage(stage, context, reference=None):
    """Las métricas describen el trabajo; Airflow mantiene el estado real de la TI."""
    directory = run_directory(context["dag"].dag_id, context["run_id"])
    started = time.monotonic()
    metric = {"run_key": directory.name, "dag_id": context["dag"].dag_id, "run_id": context["run_id"],
              "stage": stage, "try_number": context["ti"].try_number,
              "started_at": datetime.now(timezone.utc).isoformat(),
              "rows_read": None, "rows_valid": None, "rows_rejected": None, "rows_applied": None}
    try:
        if stage == "extract":
            result = select_batches(directory, context["params"]["selector"])
            metric["rows_read"] = read(directory / "selection.json")["rows_read"]
        else:
            with run_lock(directory):
                metric.update(external_stage(directory, stage, reference))
            result = reference
        metric["work_status"] = "completed"
        return result
    except BaseException as exc:
        metric["work_status"] = "failed"
        metric["error_type"] = type(exc).__name__
        raise
    finally:
        metric["elapsed_seconds"] = time.monotonic() - started
        save(directory / f"{stage}-attempt-{metric['try_number']}.json", metric)
        LOG.info("medicitas_metrics %s", json.dumps(metric, sort_keys=True))
