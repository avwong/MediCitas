"""Carga sintética aislada; conserva constraints/triggers y nunca escribe crudo."""
import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import math
import os
import sys
from time import monotonic
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

NAMESPACE = UUID("cd661bf5-64c2-5ea5-8694-6f1533ab630c")
STATES = ("attended", "booked", "attended", "no_show", "cancelled",
          "attended", "booked", "attended", "rescheduled", "booked")
COLUMNS = ("id", "clinic_id", "patient_id", "practitioner_id", "service_id",
           "starts_at", "ends_at", "status", "rescheduled_from_id", "created_by",
           "created_at", "closed_by", "closed_at", "cancellation_reason")


@dataclass(frozen=True)
class Config:
    rows: int = 100000
    seed: int = 2026
    start: date = date(2025, 1, 1)
    end: date = date(2026, 1, 1)  # exclusivo
    clinics: int = 3
    professionals: int = 12  # por clínica

    def counts(self):
        # Sesgo 5:3:2; clínicas adicionales tienen peso 2.
        weights = [5, 3] + [2] * (self.clinics - 2)
        available = self.rows - 10 * self.clinics
        counts = [10 + available * weight // sum(weights) for weight in weights]
        for i in range(self.rows - sum(counts)):
            counts[i % self.clinics] += 1
        return counts

    def validate(self):
        if not 3 <= self.clinics <= 64 or not 3 <= self.professionals <= 1000:
            raise ValueError("Usar 3..64 clínicas y 3..1000 profesionales por clínica")
        if self.rows < 10 * self.clinics:
            raise ValueError("Se requieren al menos diez citas por clínica")
        if not date(2020, 2, 1) <= self.start < self.end <= date(2036, 1, 1):
            raise ValueError("Periodo fuera del calendario dimensional; inicio >= 2020-02-01")
        if self.end > date.today():
            raise ValueError("El periodo debe haber terminado: no se generan desenlaces futuros")
        capacity = (self.end - self.start).days * 16
        if any(math.ceil(n / (self.professionals * 10)) * 10 > capacity for n in self.counts()):
            raise ValueError("Capacidad insuficiente sin solapamientos: ampliar periodo o profesionales")
        return self

    def key(self, name):
        return str(uuid5(NAMESPACE, f"{self.seed}/{name}"))

    def zone(self, clinic):
        return "America/Bogota" if clinic % 3 == 2 else "America/Costa_Rica"


def rows(config):
    """Orden estable, espacios de 30 minutos entre 08:00 y 16:00 locales."""
    total_slots = (config.end - config.start).days * 16
    for c, count in enumerate(config.counts()):
        slots_used = math.ceil(count / (config.professionals * 10)) * 10
        for i in range(count):
            p = (i // 10 + config.seed) % config.professionals
            slot_number = (i // (config.professionals * 10)) * 10 + i % 10
            day, slot = divmod(slot_number * total_slots // slots_used, 16)
            local = datetime.combine(config.start + timedelta(days=day), time(8),
                                     ZoneInfo(config.zone(c))) + timedelta(minutes=slot * 30)
            starts = local.astimezone(timezone.utc)
            duration = 15 if p % 3 == 0 else 30
            ends = starts + timedelta(minutes=duration)
            # Misma distribución por semilla; cambian identidades, profesionales y anticipación.
            noise = hashlib.sha256(f"{config.seed}/{c}/{i}".encode()).digest()[0]
            created = starts - timedelta(days=2 + noise % 27)
            status = STATES[i % 10]
            if status == "rescheduled" and i + 1 == count:
                status = "cancelled"  # nunca deja una reprogramación sin nueva cita
            previous = config.key(f"appointment/{c}/{i-1}") if i % 10 == 9 else None
            if previous:
                old_slot = (slot_number - 1) * total_slots // slots_used
                old_day, old_time = divmod(old_slot, 16)
                old_start = datetime.combine(config.start + timedelta(days=old_day), time(8),
                                            ZoneInfo(config.zone(c))) + timedelta(minutes=old_time * 30)
                created = old_start.astimezone(timezone.utc) - timedelta(days=1)
            closed = (ends if status in ("attended", "no_show") else starts - timedelta(days=1))
            yield (config.key(f"appointment/{c}/{i}"), config.key(f"clinic/{c}"),
                   config.key(f"patient/{c}/{p}"), config.key(f"practitioner/{c}/{p}"),
                   config.key(f"service/{c}/{p%3}"), starts, ends, status, previous,
                   "synthetic-benchmark", created, None if status == "booked" else "synthetic-benchmark",
                   None if status == "booked" else closed,
                   "Cancelación sintética" if status == "cancelled" else None)


def summarize(config, consume=None):
    digest = hashlib.sha256()
    states, clinics, months = Counter(), Counter(), Counter()
    for row in rows(config):
        digest.update((json.dumps(row, default=str, ensure_ascii=False,
                                  separators=(",", ":")) + "\n").encode())
        states[row[7]] += 1
        clinics[row[1]] += 1
        months[row[5].strftime("%Y-%m")] += 1
        if consume:
            consume(row)
    return {"business_sha256": digest.hexdigest(), "rows": config.rows,
            "states": dict(states), "clinics": dict(clinics), "months_utc": dict(months)}


def connection(service):
    import psycopg
    return psycopg.connect(host="postgres", dbname=service + "_db", user=service + "_owner",
                           password=os.environ[service.upper() + "_DB_OWNER_PASSWORD"],
                           connect_timeout=10, options="-c timezone=UTC -c lock_timeout=10000")


def load(config):
    started = monotonic()
    with connection("agenda") as agenda, connection("tenancy") as tenancy:
        mark = agenda.execute("SELECT obj_description(oid, 'pg_namespace') FROM pg_namespace "
                              "WHERE nspname='benchmark'").fetchone()
        if mark != ("medicitas-synthetic-only-v1",):
            raise ValueError("Falta la marca de la base aislada de rendimiento")
        agenda.execute("SELECT pg_advisory_xact_lock(75204021)")
        if agenda.execute("SELECT EXISTS(SELECT 1 FROM clinics)").fetchone()[0]:
            raise ValueError("Agenda debe estar vacía; usar un nuevo proyecto para otra medición")
        expected = {config.key(f"clinic/{c}") for c in range(config.clinics)}
        existing = {str(row[0]) for row in tenancy.execute("SELECT id FROM clinics")}
        if existing - expected:
            raise ValueError("Tenancy contiene clínicas ajenas al conjunto sintético")
        # Tenancy puede haber confirmado antes de un fallo de Agenda: claves estables,
        # inserts sin sobrescribir. Agenda completa la carga en una sola transacción.
        for c in range(config.clinics):
            clinic = config.key(f"clinic/{c}")
            tenancy.execute("INSERT INTO clinics(id,identifier,name,timezone,status) VALUES(%s,%s,%s,%s,'active') "
                            "ON CONFLICT(id) DO NOTHING",
                            (clinic, "bench-" + clinic, f"Clínica sintética {c+1}", config.zone(c)))
            agenda.execute("INSERT INTO clinics(id,timezone) VALUES(%s,%s)", (clinic, config.zone(c)))
            for s in range(3):
                specialty = config.key(f"specialty/{c}/{s}")
                agenda.execute("INSERT INTO specialties(id,clinic_id,name) VALUES(%s,%s,%s)",
                               (specialty, clinic, ("General", "Cardiología", "Dermatología")[s]))
                agenda.execute("INSERT INTO services(id,clinic_id,name,duration_minutes,specialty_id) "
                               "VALUES(%s,%s,%s,%s,%s)",
                               (config.key(f"service/{c}/{s}"), clinic, f"Consulta sintética {s+1}",
                                15 if s == 0 else 30, specialty))
            for p in range(config.professionals):
                practitioner = config.key(f"practitioner/{c}/{p}")
                user = config.key(f"user/{c}/{p}")
                tenancy.execute("INSERT INTO users(id,keycloak_subject,username,clinic_id,role_code) "
                                "VALUES(%s,%s,%s,%s,'practitioner') ON CONFLICT(id) DO NOTHING",
                                (user, user, "bench-" + user, clinic))
                agenda.execute("INSERT INTO practitioners(id,clinic_id,user_id,user_subject,display_name,specialty_id) "
                               "VALUES(%s,%s,%s,%s,%s,%s)", (practitioner, clinic, user, user,
                               f"Profesional sintético {c+1}-{p+1}", config.key(f"specialty/{c}/{p%3}")))
                agenda.execute("INSERT INTO practitioner_services VALUES(%s,%s,%s)",
                               (clinic, practitioner, config.key(f"service/{c}/{p%3}")))
                agenda.execute("INSERT INTO patients(id,clinic_id,identification,first_name,last_name,birth_date) "
                               "VALUES(%s,%s,%s,'Sintético','Rendimiento','2000-01-01')",
                               (config.key(f"patient/{c}/{p}"), clinic, f"SYNTHETIC-{c}-{p}"))
                agenda.execute("INSERT INTO schedules(id,clinic_id,practitioner_id,weekday,start_time,end_time) "
                               "SELECT gen_random_uuid(),%s,%s,d,'08:00','16:00' FROM generate_series(1,7) d",
                               (clinic, practitioner))
        tenancy.commit()
        # COPY va a staging temporal; los INSERT/UPDATE finales disparan todas las garantías.
        agenda.execute("CREATE TEMP TABLE generated ON COMMIT DROP AS SELECT " +
                       ",".join(COLUMNS) + " FROM appointments WITH NO DATA")
        with agenda.cursor().copy("COPY generated (" + ",".join(COLUMNS) + ") FROM STDIN") as copy:
            report = summarize(config, copy.write_row)
        agenda.execute("""INSERT INTO appointments(id,clinic_id,patient_id,practitioner_id,service_id,
                          starts_at,ends_at,rescheduled_from_id,created_by,created_at)
                          SELECT id,clinic_id,patient_id,practitioner_id,service_id,starts_at,ends_at,
                          rescheduled_from_id,created_by,created_at FROM generated""")
        agenda.execute("""UPDATE appointments a SET status=g.status,closed_by=g.closed_by,
                          closed_at=g.closed_at,cancellation_reason=g.cancellation_reason
                          FROM generated g WHERE a.id=g.id AND g.status <> 'booked'""")
        count = agenda.execute("SELECT count(*) FROM appointments").fetchone()[0]
        if count != config.rows:
            raise ValueError("Conteo de carga inesperado")
        agenda.commit()
    report.update(load_seconds=monotonic()-started, config={k: str(v) if isinstance(v, date) else v
                                                          for k, v in vars(config).items()})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100000)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--start", type=date.fromisoformat, default=date(2025, 1, 1))
    parser.add_argument("--end", type=date.fromisoformat, default=date(2026, 1, 1))
    parser.add_argument("--clinics", type=int, default=3)
    parser.add_argument("--professionals", type=int, default=12)
    parser.add_argument("--dry-run", action="store_true", help="Calcula huella y distribución sin abrir bases")
    args = vars(parser.parse_args())
    dry = args.pop("dry_run")
    try:
        config = Config(**args).validate()
        print(json.dumps(summarize(config) if dry else load(config), ensure_ascii=False))
    except ValueError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    except Exception as exc:
        # Nunca expone DSN, contraseñas ni datos de pacientes en un error.
        print(json.dumps({"error": type(exc).__name__, "sqlstate": getattr(exc, "sqlstate", None)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
