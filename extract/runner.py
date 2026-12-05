"""Corte estable en PostgreSQL 17 y escritura cruda con memoria acotada."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import time

import psycopg
from psycopg.rows import dict_row

from .parquet import write_entity
from .schema import APPOINTMENTS, DIMENSIONS
from .storage import (ExtractionError, checkpoint, exclusive, instant, recover,
                      stamp, sync_dir, validate_batch, write_json)


@dataclass(frozen=True)
class Config:
    host: str = "postgres"
    port: int = 5432
    agenda_password: str = field(default="", repr=False)
    tenancy_password: str = field(default="", repr=False)
    chunk_rows: int = 8192
    lock_timeout_ms: int = 10000
    transaction_timeout_ms: int = 120000

    @classmethod
    def environment(cls):
        return cls(
            host=os.environ.get("EXTRACT_DB_HOST", "postgres"),
            port=int(os.environ.get("EXTRACT_DB_PORT", "5432")),
            agenda_password=os.environ["AGENDA_ETL_DB_PASSWORD"],
            tenancy_password=os.environ["TENANCY_ETL_DB_PASSWORD"],
            chunk_rows=int(os.environ.get("EXTRACT_CHUNK_ROWS", "8192")),
            lock_timeout_ms=int(os.environ.get("EXTRACT_LOCK_TIMEOUT_MS", "10000")),
            transaction_timeout_ms=int(os.environ.get("EXTRACT_TRANSACTION_TIMEOUT_MS", "120000")),
        )

    def connect(self, service):
        if not 1 <= self.chunk_rows <= 100000 or not 1 <= self.lock_timeout_ms < self.transaction_timeout_ms:
            raise ExtractionError("Límites de extracción inválidos")
        return psycopg.connect(
            host=self.host, port=self.port, dbname=service + "_db", user=service + "_etl",
            password=getattr(self, service + "_password"), connect_timeout=10,
            application_name="medicitas-extract", row_factory=dict_row,
            options="-c timezone=UTC -c default_transaction_isolation=read\\ committed "
                    f"-c lock_timeout={self.lock_timeout_ms} "
                    f"-c statement_timeout={self.transaction_timeout_ms} "
                    f"-c transaction_timeout={self.transaction_timeout_ms}",
        )


def chunks(connection, name, query, params, size):
    with connection.cursor(name=name) as cursor:
        cursor.execute(query, params)
        while rows := cursor.fetchmany(size):
            yield rows


def extract(data=Path("/data"), config=None, mode="auto", *, observe=lambda event: None):
    """observe es un punto de instrumentación para probar caídas con procesos reales."""
    data = Path(data)
    config = config or Config.environment()
    if mode not in {"auto", "initial", "incremental"}:
        raise ExtractionError("Modo desconocido")
    started = time.monotonic()
    with exclusive(data):
        (data / "raw/_tmp").mkdir(parents=True, exist_ok=True)
        sync_dir(data)  # Hace durables las entradas raw/ y state/ recién creadas.
        recovery_started = time.monotonic()
        prior, recovered = recover(data)
        recovery_seconds = time.monotonic() - recovery_started
        if recovered:
            return {"batch_id": prior["batch_id"], "recovered": True,
                    "row_counts": {k: v["row_count"] for k, v in prior["entities"].items()},
                    "recovery_seconds": recovery_seconds, "elapsed_seconds": time.monotonic() - started}
        if (mode == "initial" and prior) or (mode == "incremental" and not prior):
            raise ExtractionError("Modo incompatible con la cadena publicada")
        lower = instant(prior["window_to"]) if prior else None
        # READ COMMITTED: el SELECT posterior a LOCK ve los commits que esperó.
        # Ambas bases permanecen inmóviles hasta terminar todas las lecturas.
        with config.connect("tenancy") as tenancy, config.connect("agenda") as agenda:
            wait_started = time.monotonic()
            tenancy.execute("SELECT public.etl_lock_source()")
            pause_started = time.monotonic()
            observe("tenancy_locked")
            agenda.execute("SELECT public.etl_lock_source()")
            lock_wait = time.monotonic() - wait_started
            observe("sources_locked")
            upper = agenda.execute("SELECT clock_timestamp() AS cut").fetchone()["cut"]
            if lower is not None and upper <= lower:
                raise ExtractionError("El reloj de origen no avanzó respecto al checkpoint")
            batch_id = "lote_" + upper.strftime("%Y%m%dT%H%M%S.%fZ")
            directory = data / "raw/_tmp" / batch_id
            directory.mkdir()  # Nunca sobrescribe un intento previo.
            entities = {}
            entities["appointments"] = write_entity(directory, "appointments", chunks(
                agenda, "appointments", APPOINTMENTS, {"start": lower, "end": upper}, config.chunk_rows), observe)
            names = {row["id"]: row["name"] for row in tenancy.execute("SELECT id::text, name FROM public.clinics")}

            def clinics():
                for rows in chunks(agenda, "clinics", "SELECT id::text, timezone FROM public.clinics ORDER BY id", None, config.chunk_rows):
                    for row in rows:
                        if row["id"] not in names:
                            raise ExtractionError("Clínica de Agenda sin nombre en Tenancy")
                        row["name"] = names[row["id"]]
                    yield rows

            entities["clinics"] = write_entity(directory, "clinics", clinics(), observe)
            for entity, query in DIMENSIONS.items():
                entities[entity] = write_entity(directory, entity, chunks(
                    agenda, entity, query, None, config.chunk_rows), observe)
            # Un timeout de cualquiera de las transacciones invalida el lote.
            tenancy.execute("SELECT 1")
            written_at = agenda.execute("SELECT clock_timestamp() AS finished").fetchone()["finished"]
        pause_seconds = time.monotonic() - pause_started
        manifest = {
            "batch_id": batch_id, "kind": "incremental" if prior else "initial",
            "window_from": prior["window_to"] if prior else None, "window_to": stamp(upper),
            "extracted_at": stamp(written_at), "schema_version": "1",
            "previous_batch_id": prior["batch_id"] if prior else None,
            "entities": entities, "status": "COMPLETE",
        }
        # Validación completa fuera de la pausa de escrituras. El manifiesto es lo último.
        validation_started = time.monotonic()
        validate_batch(directory, manifest)
        validation_seconds = time.monotonic() - validation_started
        publication_started = time.monotonic()
        for entity in entities:
            for name in entities[entity]["files"]:
                with (directory / name).open("rb") as stream:
                    os.fsync(stream.fileno())
            sync_dir(directory / entity)
        write_json(directory / "_MANIFEST.json", manifest)
        sync_dir(directory)
        observe("before_publish")
        published = data / "raw" / ("batch_id=" + batch_id)
        if published.exists():
            raise ExtractionError("El lote ya existe; no se sobrescribe")
        os.rename(directory, published)
        observe("after_rename")
        sync_dir(data / "raw")
        sync_dir(data / "raw/_tmp")
        observe("after_publish")
        checkpoint(data, manifest)
        return {"batch_id": batch_id, "recovered": False,
                "row_counts": {k: v["row_count"] for k, v in entities.items()},
                "lock_wait_seconds": lock_wait, "source_pause_seconds": pause_seconds,
                "recovery_seconds": recovery_seconds, "validation_seconds": validation_seconds,
                "publication_seconds": time.monotonic() - publication_started,
                "elapsed_seconds": time.monotonic() - started}
