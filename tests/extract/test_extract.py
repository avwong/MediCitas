"""Pruebas reales: solo ejecutar con tests/extract/docker-compose.yml."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import psycopg
from psycopg.rows import dict_row
import pyarrow as pa
import pyarrow.parquet as pq

from extract.runner import Config, chunks, extract
from extract.schema import APPOINTMENTS, SCHEMAS
from extract.storage import ExtractionError, exclusive, instant, validate_batch


def crash_worker(data, config, stage, reached):
    def observe(event):
        if event == stage:
            reached.set()
            threading.Event().wait(30)
    extract(data, config, observe=observe)


class ExtractionTests(unittest.TestCase):
    sequence = 0

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.config = replace(Config.environment(), chunk_rows=3)

    def db(self, service="agenda"):
        return psycopg.connect(host="postgres", dbname=service + "_db",
                               user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
                               row_factory=dict_row, options="-c timezone=UTC")

    def insert(self, connection, original=None):
        type(self).sequence += 1
        starts = datetime(2080, 1, 1, tzinfo=timezone.utc) + timedelta(days=self.sequence)
        return connection.execute("""
            INSERT INTO appointments (clinic_id, patient_id, practitioner_id, service_id,
                starts_at, ends_at, created_by, rescheduled_from_id)
            SELECT clinic_id, patient_id, practitioner_id, service_id, %s, %s, 'synthetic-extract', %s
            FROM appointments ORDER BY id LIMIT 1
            RETURNING id::text, updated_at
        """, (starts, starts, original)).fetchone()

    def new(self):
        with self.db() as connection:
            return self.insert(connection)

    def run_batch(self, **kwargs):
        return extract(self.data, self.config, **kwargs)

    def path(self, result):
        return self.data / "raw" / ("batch_id=" + result["batch_id"])

    def rows(self, result, entity="appointments"):
        return [row for file in sorted((self.path(result) / entity).glob("*.parquet"))
                for row in pq.ParquetFile(file).read().to_pylist()]

    def hashes(self):
        return {p.relative_to(self.data).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in (self.data / "raw").glob("batch_id=*/**/*") if p.is_file()}

    def checkpoint_bytes(self):
        target = self.data / "state/extraction.json"
        return target.read_bytes() if target.exists() else None

    def wait_for_lock(self):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            with self.db() as connection:
                if connection.execute("""SELECT count(*) AS n FROM pg_stat_activity
                    WHERE application_name='medicitas-extract' AND wait_event_type='Lock'""").fetchone()["n"]:
                    return
            time.sleep(0.02)
        self.fail("No se observó al extractor esperando el COMMIT real")

    def test_historical_schema_privacy_and_full_dimensions(self):
        result = self.run_batch(mode="initial")
        manifest = validate_batch(self.path(result))
        self.assertIsNone(manifest["window_from"])
        self.assertEqual(manifest["kind"], "initial")
        with self.db() as connection:
            count = connection.execute("SELECT count(*) AS n FROM appointments").fetchone()["n"]
        self.assertEqual(result["row_counts"]["appointments"], count)
        rows = self.rows(result)
        self.assertEqual({r["status"] for r in rows}, {"booked", "attended", "no_show", "cancelled", "rescheduled"})
        self.assertTrue(any(r["rescheduled_from_id"] is not None for r in rows))
        for entity, schema in SCHEMAS.items():
            for file in (self.path(result) / entity).glob("*.parquet"):
                self.assertEqual(pq.ParquetFile(file).schema_arrow, schema)
                self.assertFalse(set(schema.names) & {"patient_id", "created_by", "closed_by", "cancellation_reason", "user_id", "user_subject"})
        with self.db("tenancy") as connection:
            names = {str(r["id"]): r["name"] for r in connection.execute("SELECT id,name FROM clinics")}
        for row in self.rows(result, "clinics"):
            self.assertEqual(row["name"], names[row["id"]])
            self.assertIn("/", row["timezone"])
        for entity in ("practitioners", "services"):
            self.assertTrue(all(r["specialty"] for r in self.rows(result, entity)))
        for metric in ("lock_wait_seconds", "source_pause_seconds", "elapsed_seconds"):
            self.assertGreaterEqual(result[metric], 0)
        print("MEASUREMENT " + json.dumps(result))

    def test_empty_incremental_keeps_full_dimension_snapshots(self):
        initial = self.run_batch()
        before = self.hashes()
        second = self.run_batch(mode="incremental")
        manifest = validate_batch(self.path(second))
        self.assertEqual(manifest["previous_batch_id"], initial["batch_id"])
        self.assertEqual(manifest["window_from"], validate_batch(self.path(initial))["window_to"])
        self.assertEqual(self.rows(second), [])
        self.assertEqual(len(list((self.path(second) / "appointments").glob("*.parquet"))), 1)
        for entity in ("clinics", "practitioners", "services"):
            self.assertEqual(self.rows(initial, entity), self.rows(second, entity))
        self.assertTrue(before.items() <= self.hashes().items())
        print("MEASUREMENT " + json.dumps(second))

    def test_new_modified_rescheduled_and_rollback(self):
        original = self.new()
        self.run_batch()
        with self.db() as connection:
            connection.execute("UPDATE appointments SET status='rescheduled',closed_at=clock_timestamp(),closed_by='synthetic' WHERE id=%s", (original["id"],))
            replacement = self.insert(connection, original["id"])
        cancelled = self.new()
        with self.db() as connection:
            connection.execute("UPDATE appointments SET status='cancelled',closed_at=clock_timestamp(),closed_by='synthetic',cancellation_reason='synthetic' WHERE id=%s", (cancelled["id"],))
        with self.db() as connection:
            rolled_back = self.insert(connection)
            connection.rollback()
        result = self.run_batch()
        rows = {r["id"]: r for r in self.rows(result)}
        self.assertEqual(set(rows), {original["id"], replacement["id"], cancelled["id"]})
        self.assertEqual((rows[original["id"]]["status"], rows[original["id"]]["version"]), ("rescheduled", 2))
        self.assertEqual((rows[replacement["id"]]["rescheduled_from_id"], rows[replacement["id"]]["version"]), (original["id"], 1))
        self.assertEqual(rows[cancelled["id"]]["version"], 2)
        self.assertNotIn(rolled_back["id"], rows)
        self.assertEqual(self.rows(self.run_batch()), [])

    def test_timestamp_ties_across_chunks_and_exclusive_lower_bound(self):
        initial = self.run_batch()
        lower = instant(validate_batch(self.path(initial))["window_to"])
        with self.db() as connection:
            created = [self.insert(connection)["id"] for _ in range(8)]
            tied = connection.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
            # SOLO fixture administrativo en la BD efímera; revierte al cerrar la Tx.
            connection.execute("SET LOCAL session_replication_role=replica")
            connection.execute("UPDATE appointments SET updated_at=%s WHERE id=ANY(%s::uuid[])", (tied, created))
            connection.execute("UPDATE appointments SET updated_at=%s WHERE id=%s", (lower, created[0]))
        # Corte exactamente igual al timestamp empatado: el límite superior incluye todas.
        with self.config.connect("agenda") as connection:
            boundary_rows = [row for group in chunks(connection, "boundary", APPOINTMENTS,
                {"start": lower, "end": tied}, 3) for row in group]
        self.assertEqual({r["id"] for r in boundary_rows}, set(created[1:]))
        result = self.run_batch()
        rows = self.rows(result)
        self.assertEqual({r["id"] for r in rows}, set(created[1:]))
        self.assertEqual({r["updated_at"] for r in rows}, {tied})
        self.assertEqual(self.rows(self.run_batch()), [])

    def test_late_commit_and_late_rollback(self):
        existing = self.new()
        self.run_batch()
        for commit in (True, False):
            with self.subTest(commit=commit), self.db() as writer, ThreadPoolExecutor(max_workers=1) as pool:
                pending = self.insert(writer)
                future = pool.submit(self.run_batch)
                self.wait_for_lock()
                self.assertFalse(future.done())
                writer.commit() if commit else writer.rollback()
                result = future.result(timeout=15)
                ids = {r["id"] for r in self.rows(result)}
                self.assertEqual(pending["id"] in ids, commit)
                self.assertLess(pending["updated_at"], instant(validate_batch(self.path(result))["window_to"]))
        with self.db() as writer, ThreadPoolExecutor(max_workers=1) as pool:
            writer.execute("UPDATE appointments SET status='cancelled',closed_at=clock_timestamp(),closed_by='synthetic',cancellation_reason='synthetic' WHERE id=%s", (existing["id"],))
            future = pool.submit(self.run_batch)
            self.wait_for_lock()
            writer.commit()
            rows = self.rows(future.result(timeout=15))
        self.assertEqual([(r["id"], r["status"], r["version"]) for r in rows], [(existing["id"], "cancelled", 2)])
        self.assertEqual(self.rows(self.run_batch()), [])

    def test_writes_after_barrier_wait_and_appear_in_next_batch(self):
        self.run_batch()
        locked, release = threading.Event(), threading.Event()
        def observe(event):
            if event == "sources_locked":
                locked.set()
                if not release.wait(10):
                    raise AssertionError("No se liberó barrera de prueba")
        with ThreadPoolExecutor(max_workers=2) as pool:
            extraction = pool.submit(self.run_batch, observe=observe)
            self.assertTrue(locked.wait(8))
            write = pool.submit(self.new)
            try:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    with self.db() as connection:
                        waiting = connection.execute("SELECT count(*) AS n FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE '%%INSERT INTO appointments%%'").fetchone()["n"]
                    if waiting:
                        break
                    time.sleep(0.02)
                self.assertTrue(waiting)
                self.assertFalse(write.done())
            finally:
                release.set()
            result, new = extraction.result(timeout=15), write.result(timeout=15)
        self.assertNotIn(new["id"], {r["id"] for r in self.rows(result)})
        self.assertEqual({r["id"] for r in self.rows(self.run_batch())}, {new["id"]})

    def test_tenancy_late_commit_is_in_same_dimension_snapshot(self):
        first = self.run_batch()
        clinic = self.rows(first, "clinics")[0]
        with self.db("tenancy") as writer, ThreadPoolExecutor(max_workers=1) as pool:
            writer.execute("UPDATE clinics SET name='Clínica con COMMIT tardío' WHERE id=%s", (clinic["id"],))
            future = pool.submit(self.run_batch)
            self.wait_for_lock()
            writer.commit()
            result = future.result(timeout=15)
        self.assertEqual(next(r for r in self.rows(result, "clinics") if r["id"] == clinic["id"])["name"], "Clínica con COMMIT tardío")

    def test_barrier_roles_remain_read_only(self):
        for service in ("agenda", "tenancy"):
            with self.subTest(service=service), self.config.connect(service) as connection:
                connection.execute("SELECT public.etl_lock_source()")
                self.assertEqual(connection.execute("SELECT current_user AS name").fetchone()["name"], service + "_etl")
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    connection.execute("DELETE FROM public.clinics")
                connection.rollback()
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    connection.execute("LOCK TABLE public.clinics IN SHARE MODE")
                connection.rollback()
            with self.db(service) as admin:
                grants = admin.execute("""SELECT r.rolname FROM pg_roles r
                    WHERE r.rolname NOT IN (%s,%s) AND NOT r.rolsuper
                      AND has_function_privilege(r.oid,'public.etl_lock_source()','EXECUTE')""",
                    (service + "_etl", service + "_owner")).fetchall()
                self.assertEqual(grants, [])

    def test_lock_timeout_does_not_advance(self):
        self.run_batch()
        checkpoint = self.checkpoint_bytes()
        with self.db() as writer:
            self.insert(writer)
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                extract(self.data, replace(self.config, lock_timeout_ms=150))
            writer.rollback()
        self.assertEqual(self.checkpoint_bytes(), checkpoint)
        self.assertEqual(self.rows(self.run_batch()), [])

    def test_transaction_timeout_releases_pause_and_rejects_batch(self):
        self.run_batch()
        checkpoint = self.checkpoint_bytes()
        def stall(event):
            if event == "sources_locked":
                time.sleep(0.8)
        with self.assertRaises(psycopg.Error):
            extract(self.data, replace(self.config, lock_timeout_ms=100, transaction_timeout_ms=400), observe=stall)
        self.assertEqual(self.checkpoint_bytes(), checkpoint)
        new = self.new()  # La base volvió a permitir escrituras.
        self.assertEqual({r["id"] for r in self.rows(self.run_batch())}, {new["id"]})

    def test_process_kill_during_write_before_publish_and_after_publish(self):
        self.run_batch()
        for stage in ("part_written", "before_publish", "after_rename", "after_publish"):
            with self.subTest(stage=stage):
                checkpoint = self.checkpoint_bytes()
                before = self.hashes()
                new = self.new()
                reached = multiprocessing.Event()
                process = multiprocessing.Process(target=crash_worker, args=(self.data, self.config, stage, reached))
                process.start()
                try:
                    self.assertTrue(reached.wait(15), "El proceso no alcanzó la interrupción")
                finally:
                    process.kill()
                    process.join(timeout=10)
                self.assertLess(process.exitcode, 0)
                self.assertEqual(self.checkpoint_bytes(), checkpoint)
                published_before_recovery = len(list((self.data / "raw").glob("batch_id=*")))
                result = self.run_batch()
                self.assertEqual(result["recovered"], stage in {"after_rename", "after_publish"})
                self.assertEqual({r["id"] for r in self.rows(result)}, {new["id"]})
                self.assertTrue(before.items() <= self.hashes().items())
                if stage in {"after_rename", "after_publish"}:
                    self.assertEqual(len(list((self.data / "raw").glob("batch_id=*"))), published_before_recovery)
        self.assertTrue(list((self.data / "raw/_tmp").iterdir()))
        self.assertEqual(self.rows(self.run_batch()), [])

    def test_recover_initial_publication_without_checkpoint(self):
        def fail(event):
            if event == "after_publish":
                raise RuntimeError("injected")
        with self.assertRaises(RuntimeError):
            self.run_batch(observe=fail)
        before = self.hashes()
        self.assertIsNone(self.checkpoint_bytes())
        recovered = self.run_batch(mode="initial")
        self.assertTrue(recovered["recovered"])
        self.assertEqual(before, self.hashes())

    def test_corrupt_pending_publication_cannot_advance_checkpoint(self):
        self.run_batch()
        before = self.checkpoint_bytes()
        def fail(event):
            if event == "after_publish":
                raise RuntimeError("injected")
        with self.assertRaises(RuntimeError):
            self.run_batch(observe=fail)
        pending = sorted((self.data / "raw").glob("batch_id=*"))[-1]
        file = pending / "clinics/part-00000.parquet"
        valid = file.read_bytes()
        file.write_bytes(b"incomplete")
        with self.assertRaises(ExtractionError):
            self.run_batch()
        self.assertEqual(before, self.checkpoint_bytes())
        file.write_bytes(valid)  # Restaura solo el sabotaje de esta prueba aislada.
        self.assertTrue(self.run_batch()["recovered"])

    def test_concurrent_runs_fail_without_touching_checkpoint(self):
        self.run_batch()
        before = self.checkpoint_bytes()
        with exclusive(self.data):
            process = subprocess.run([sys.executable, "-m", "extract", "--data", str(self.data), "run"], capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 1)
        self.assertIn("activa", process.stderr)
        self.assertEqual(before, self.checkpoint_bytes())

    def test_reread_cli_is_immutable_and_modes_are_guarded(self):
        with self.assertRaises(ExtractionError):
            self.run_batch(mode="incremental")
        result = self.run_batch()
        before, checkpoint = self.hashes(), self.checkpoint_bytes()
        for _ in range(2):
            process = subprocess.run([sys.executable, "-m", "extract", "--data", str(self.data), "validate", result["batch_id"]], capture_output=True, text=True, timeout=15)
            self.assertEqual(process.returncode, 0, process.stderr)
            self.assertEqual(json.loads(process.stdout)["batch_id"], result["batch_id"])
        with self.assertRaises(ExtractionError):
            self.run_batch(mode="initial")
        self.assertEqual(before, self.hashes())
        self.assertEqual(checkpoint, self.checkpoint_bytes())

    def test_bad_manifest_missing_file_corruption_and_broken_chain_fail_closed(self):
        first = self.run_batch()
        second = self.run_batch()
        checkpoint = self.checkpoint_bytes()
        path = self.path(second) / "_MANIFEST.json"
        original = path.read_bytes()
        for mutation in ("count", "path", "chain", "status", "unknown_entity"):
            manifest = json.loads(original)
            if mutation == "count":
                manifest["entities"]["appointments"]["row_count"] += 1
            elif mutation == "path":
                manifest["entities"]["appointments"]["files"] = ["../../outside.parquet"]
            elif mutation == "chain":
                manifest["previous_batch_id"] = second["batch_id"]
            elif mutation == "status":
                manifest["status"] = "WRITING"
            else:
                manifest["entities"]["patients"] = {"row_count": 0, "files": []}
            path.write_text(json.dumps(manifest))
            with self.subTest(mutation=mutation), self.assertRaises(ExtractionError):
                self.run_batch()
            self.assertEqual(checkpoint, self.checkpoint_bytes())
        path.write_bytes(original)
        file = next((self.path(first) / "appointments").glob("*.parquet"))
        contents = file.read_bytes()
        for mode in ("missing", "corrupt", "schema"):
            if mode == "missing":
                file.unlink()
            elif mode == "corrupt":
                file.write_bytes(b"not parquet")
            else:
                pq.write_table(pa.table({"patient_id": ["synthetic"]}), file)
            with self.subTest(mode=mode), self.assertRaises(ExtractionError):
                self.run_batch()
            self.assertEqual(checkpoint, self.checkpoint_bytes())
            file.write_bytes(contents)

    def test_dimensions_updated_between_batches_and_missing_tenancy_fails(self):
        first = self.run_batch()
        practitioner = self.rows(first, "practitioners")[0]
        clinic = self.rows(first, "clinics")[0]
        with self.db() as connection:
            specialty = connection.execute("SELECT id,name FROM specialties WHERE clinic_id=%s AND name<>%s ORDER BY id LIMIT 1", (practitioner["clinic_id"], practitioner["specialty"])).fetchone()
            connection.execute("UPDATE practitioners SET display_name='Profesional sintético actualizado',specialty_id=%s WHERE id=%s", (specialty["id"], practitioner["id"]))
        with self.db("tenancy") as connection:
            connection.execute("UPDATE clinics SET name='Clínica sintética actualizada' WHERE id=%s", (clinic["id"],))
        second = self.run_batch()
        self.assertEqual(self.rows(second), [])
        changed = next(r for r in self.rows(second, "practitioners") if r["id"] == practitioner["id"])
        self.assertGreater(changed["updated_at"], practitioner["updated_at"])
        self.assertEqual(changed["display_name"], "Profesional sintético actualizado")
        self.assertEqual(changed["specialty"], specialty["name"])
        self.assertEqual(next(r for r in self.rows(second, "clinics") if r["id"] == clinic["id"])["name"], "Clínica sintética actualizada")
        # Une únicamente clínicas de Agenda; no fabrica nombres ausentes.
        checkpoint = self.checkpoint_bytes()
        with self.db() as connection:
            connection.execute("INSERT INTO clinics(id,timezone) VALUES ('ffffffff-ffff-ffff-ffff-ffffffffffff','UTC')")
        try:
            with self.assertRaisesRegex(ExtractionError, "sin nombre"):
                self.run_batch()
            self.assertEqual(checkpoint, self.checkpoint_bytes())
        finally:
            with self.db() as connection:
                connection.execute("DELETE FROM clinics WHERE id='ffffffff-ffff-ffff-ffff-ffffffffffff'")

    def test_z_pyspark_reads_real_parquet_including_empty_batch(self):
        from pyspark.sql import SparkSession
        from pyspark.sql.types import BooleanType, IntegerType, StringType, TimestampType
        spark = (SparkSession.builder.master("local[2]").appName("extract-contract-test")
                 .config("spark.ui.enabled", "false").config("spark.sql.session.timeZone", "UTC")
                 .config("spark.sql.shuffle.partitions", "2").getOrCreate())
        spark.sparkContext.setLogLevel("ERROR")
        try:
            for result in (self.run_batch(), self.run_batch()):
                manifest = validate_batch(self.path(result))
                for entity, schema in SCHEMAS.items():
                    # Rutas de archivos del manifiesto: evita inferir batch_id como columna extra.
                    frame = spark.read.parquet(*[str(self.path(result) / p) for p in manifest["entities"][entity]["files"]])
                    self.assertEqual(frame.columns, schema.names)
                    self.assertEqual(frame.count(), result["row_counts"][entity])
                    for field in frame.schema:
                        expected = schema.field(field.name).type
                        kind = (TimestampType if pa.types.is_timestamp(expected) else IntegerType if pa.types.is_integer(expected)
                                else BooleanType if pa.types.is_boolean(expected) else StringType)
                        self.assertIsInstance(field.dataType, kind)
                    if entity == "appointments" and result["row_counts"][entity]:
                        expected = {r["id"]: r for r in self.rows(result)}
                        for row in frame.select("id", "updated_at", "rescheduled_from_id", "closed_at").collect():
                            self.assertEqual(row.updated_at.replace(tzinfo=timezone.utc), expected[row.id]["updated_at"])
                            self.assertEqual(row.rescheduled_from_id, expected[row.id]["rescheduled_from_id"])
                            self.assertEqual(row.closed_at is None, expected[row.id]["closed_at"] is None)
        finally:
            spark.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
