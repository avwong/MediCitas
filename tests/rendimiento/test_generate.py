"""Invariantes del conjunto y carga PostgreSQL real en el Compose aislado."""
from dataclasses import replace
from datetime import date
import importlib.util
from pathlib import Path
import sys
import unittest

MODULE = Path("/repo/datos/rendimiento/generate.py")
spec = importlib.util.spec_from_file_location("generate", MODULE)
gen = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = gen
spec.loader.exec_module(gen)


class GeneratorTests(unittest.TestCase):
    def test_reproducibility_and_seed(self):
        config = gen.Config(rows=1000).validate()
        first = gen.summarize(config)
        self.assertEqual(first, gen.summarize(config))
        self.assertNotEqual(first["business_sha256"], gen.summarize(replace(config, seed=7))["business_sha256"])
        self.assertEqual(set(first["states"]), {"booked", "attended", "no_show", "cancelled", "rescheduled"})
        self.assertEqual(sorted(first["clinics"].values()), [204, 301, 495])
        self.assertEqual(len(first["months_utc"]), 12)

    def test_capacity_and_ranges(self):
        for config in [gen.Config(rows=29), gen.Config(clinics=2), gen.Config(professionals=2),
                       gen.Config(end=date(2025, 1, 1)), gen.Config(start=date(2019, 1, 1)),
                       gen.Config(rows=1000000, start=date(2026, 1, 1), end=date(2026, 1, 2))]:
            with self.subTest(config=config), self.assertRaises(ValueError):
                config.validate()

    def test_period_and_pairs_without_overlaps(self):
        config = gen.Config(rows=1200, seed=73, clinics=4, professionals=6,
                            start=date(2025, 2, 1), end=date(2025, 6, 1)).validate()
        records = list(gen.rows(config))
        by_id = {r[0]: r for r in records}
        end_by_professional = {}
        for row in sorted(records, key=lambda r: r[5]):
            self.assertLess(row[10], row[5])
            self.assertGreaterEqual(row[5].date(), config.start)
            self.assertLess(row[6].date(), config.end)
            key = row[3]
            if key in end_by_professional:
                self.assertLessEqual(end_by_professional[key], row[5])
            end_by_professional[key] = row[6]
            if row[8]:
                old = by_id[row[8]]
                self.assertEqual(old[7], "rescheduled")
                self.assertEqual(old[1:4], row[1:4])
                self.assertEqual(old[12], row[10])

    def test_loaded_database_matches_business_rows_and_constraints(self):
        import psycopg
        config = gen.Config(rows=1000)
        with gen.connection("agenda") as db:
            actual = {str(r[0]): r for r in db.execute("SELECT " + ",".join(gen.COLUMNS) + " FROM appointments")}
            self.assertEqual(len(actual), 1000)
            for row in gen.rows(config):
                stored = tuple(str(value) if isinstance(value, gen.UUID) else value for value in actual[row[0]])
                self.assertEqual(stored, row)
            self.assertEqual(db.execute("SELECT count(*) FROM appointments WHERE version <> "
                             "CASE WHEN status='booked' THEN 1 ELSE 2 END").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM appointments a JOIN clinics c ON c.id=a.clinic_id "
                             "WHERE (starts_at AT TIME ZONE c.timezone)::time < '08:00' OR "
                             "(ends_at AT TIME ZONE c.timezone)::time > '16:00'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM pg_constraint WHERE conrelid='appointments'::regclass "
                             "AND contype='x'").fetchone()[0], 2)
            booked = db.execute("SELECT clinic_id,patient_id,practitioner_id,service_id,starts_at,ends_at "
                                "FROM appointments WHERE status='booked' LIMIT 1").fetchone()
            with self.assertRaises(psycopg.errors.ExclusionViolation):
                with db.transaction():
                    db.execute("INSERT INTO appointments(clinic_id,patient_id,practitioner_id,service_id,"
                               "starts_at,ends_at,created_by) VALUES(%s,%s,%s,%s,%s,%s,'benchmark-test')", booked)
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                with db.transaction():
                    db.execute("INSERT INTO patients(id,clinic_id,identification,first_name,last_name,birth_date) "
                               "VALUES(gen_random_uuid(),gen_random_uuid(),'SYNTHETIC','Test','Test','2000-01-01')")
        with self.assertRaisesRegex(ValueError, "vacía"):
            gen.load(config)

    def test_actual_etl_role_cannot_read_synthetic_patients(self):
        import os
        import psycopg
        with psycopg.connect(host="postgres", dbname="agenda_db", user="agenda_etl",
                             password=os.environ["AGENDA_ETL_DB_PASSWORD"]) as db:
            self.assertEqual(db.execute("SELECT count(id) FROM appointments").fetchone()[0], 1000)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                db.execute("SELECT identification FROM patients")


if __name__ == "__main__":
    unittest.main(verbosity=2)
