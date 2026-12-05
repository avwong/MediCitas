"""Proyecciones y esquemas explícitos del contrato 1."""

import pyarrow as pa

TEXT, INT, BOOL, UTC = pa.string(), pa.int32(), pa.bool_(), pa.timestamp("us", tz="UTC")


def schema(*fields):
    return pa.schema([pa.field(name, kind, nullable=nullable) for name, kind, nullable in fields])


SCHEMAS = {
    "appointments": schema(
        ("id", TEXT, False), ("clinic_id", TEXT, False),
        ("practitioner_id", TEXT, False), ("service_id", TEXT, False),
        ("starts_at", UTC, False), ("ends_at", UTC, False), ("status", TEXT, False),
        ("rescheduled_from_id", TEXT, True), ("created_at", UTC, False),
        ("closed_at", UTC, True), ("version", INT, False), ("updated_at", UTC, False),
    ),
    "clinics": schema(("id", TEXT, False), ("name", TEXT, False), ("timezone", TEXT, False)),
    "practitioners": schema(
        ("id", TEXT, False), ("clinic_id", TEXT, False), ("display_name", TEXT, False),
        ("specialty", TEXT, False), ("active", BOOL, False), ("updated_at", UTC, False),
    ),
    "services": schema(
        ("id", TEXT, False), ("clinic_id", TEXT, False), ("name", TEXT, False),
        ("duration_minutes", INT, False), ("specialty", TEXT, False), ("active", BOOL, False),
    ),
}

APPOINTMENTS = """
SELECT id::text, clinic_id::text, practitioner_id::text, service_id::text,
       starts_at, ends_at, status, rescheduled_from_id::text, created_at,
       closed_at, version, updated_at
FROM public.appointments
WHERE (%(start)s::timestamptz IS NULL OR updated_at > %(start)s::timestamptz)
  AND updated_at <= %(end)s::timestamptz
ORDER BY updated_at, id
"""

DIMENSIONS = {
    "practitioners": """
        SELECT p.id::text, p.clinic_id::text, p.display_name, s.name AS specialty,
               p.active, p.updated_at
        FROM public.practitioners p
        LEFT JOIN public.specialties s ON s.id=p.specialty_id AND s.clinic_id=p.clinic_id
        ORDER BY p.id
    """,
    "services": """
        SELECT s.id::text, s.clinic_id::text, s.name, s.duration_minutes,
               sp.name AS specialty, s.active
        FROM public.services s
        LEFT JOIN public.specialties sp ON sp.id=s.specialty_id AND sp.clinic_id=s.clinic_id
        ORDER BY s.id
    """,
}
