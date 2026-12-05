#!/bin/sh
set -eu
export PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD"
cd /repo

sql() { psql -X -qAt -v ON_ERROR_STOP=1 "$@"; }
check() {
  label="$1"; database="$2"; query="$3"
  result="$(sql -d "$database" -c "$query")"
  [ "$result" = t ] || { echo "FAIL: $label ($result)"; exit 1; }
  echo "ok - $label"
}
denied() {
  role="$1"; password="$2"; database="$3"; query="$4"
  if output="$(PGUSER="$role" PGPASSWORD="$password" sql -v VERBOSITY=verbose -d "$database" -c "$query" 2>&1)"; then
    echo "FAIL: $role was allowed: $query"; exit 1
  fi
  case "$output" in
    *42501*) echo "ok - denied $role: $query" ;;
    *) echo "FAIL: unexpected error: $output"; exit 1 ;;
  esac
}

sh deploy/postgres/init-databases.sh >/tmp/init.log
for service in tenancy agenda expediente audit; do
  case "$service" in
    tenancy) migration_password="$TENANCY_DB_OWNER_PASSWORD" ;;
    agenda) migration_password="$AGENDA_DB_OWNER_PASSWORD" ;;
    expediente) migration_password="$EXPEDIENTE_DB_OWNER_PASSWORD" ;;
    audit) migration_password="$AUDIT_DB_OWNER_PASSWORD" ;;
  esac
  for migration in migrations/"$service"/*.up.sql; do
    PGUSER="${service}_owner" PGPASSWORD="$migration_password" sql -d "${service}_db" -f "$migration" >/dev/null
  done
done
check 'migración limpia 0010 como owner' agenda_db "SELECT count(*) = 3 FROM information_schema.columns WHERE table_schema = 'public' AND ((table_name = 'appointments' AND column_name IN ('version','updated_at')) OR (table_name = 'practitioners' AND column_name = 'updated_at')) AND is_nullable = 'NO'"

PGUSER=agenda_owner PGPASSWORD="$AGENDA_DB_OWNER_PASSWORD" sql -d agenda_db -f migrations/agenda/0010_olap_source.down.sql
check 'down elimina columnas nuevas' agenda_db "SELECT NOT EXISTS (SELECT FROM information_schema.columns WHERE table_name = 'appointments' AND column_name = 'version')"
for service in tenancy agenda expediente; do sql -d "${service}_db" -f "seed/$service.sql" >/dev/null; done
check 'semilla histórica incluye los cinco estados' agenda_db 'SELECT count(DISTINCT status) = 5 FROM appointments'
historical="$(sql -d agenda_db -c "SELECT md5(string_agg(id::text || status || COALESCE(closed_at,created_at)::text, ',' ORDER BY id)) FROM appointments")"

# Forzar fallo después de deshabilitar/reponer el guard pero antes del COMMIT.
tr -d '\r' < migrations/agenda/0010_olap_source.up.sql | sed '/^COMMIT;$/d' >/tmp/failed-migration.sql
printf '\nSELECT 1 / 0;\nCOMMIT;\n' >>/tmp/failed-migration.sql
if PGUSER=agenda_owner PGPASSWORD="$AGENDA_DB_OWNER_PASSWORD" sql -d agenda_db -f /tmp/failed-migration.sql >/tmp/failed-migration.log 2>&1; then
  echo 'FAIL: injected migration error succeeded'; exit 1
fi
check 'migración fallida revierte columnas y restaura guard' agenda_db "SELECT NOT EXISTS (SELECT FROM information_schema.columns WHERE table_name = 'appointments' AND column_name = 'version') AND EXISTS (SELECT FROM pg_trigger WHERE tgname = 'appointments_guard_update' AND tgenabled = 'O')"
PGUSER=agenda_owner PGPASSWORD="$AGENDA_DB_OWNER_PASSWORD" sql -d agenda_db -f migrations/agenda/0010_olap_source.up.sql
check 'backfill correcto de citas históricas' agenda_db "SELECT count(*) > 0 AND bool_and(version = CASE WHEN status = 'booked' THEN 1 ELSE 2 END AND updated_at = COALESCE(closed_at,created_at)) FROM appointments"
check 'backfill de profesionales' agenda_db 'SELECT count(*) > 0 AND bool_and(updated_at = created_at) FROM practitioners'
after="$(sql -d agenda_db -c "SELECT md5(string_agg(id::text || status || COALESCE(closed_at,created_at)::text, ',' ORDER BY id)) FROM appointments")"
[ "$historical" = "$after" ] || { echo 'FAIL: historical rows changed'; exit 1; }
echo 'ok - datos históricos conservados'
PGUSER=agenda_owner PGPASSWORD="$AGENDA_DB_OWNER_PASSWORD" sql -d agenda_db -f tests/origen/lifecycle.sql

sql -f deploy/postgres/configure-etl.sql >/tmp/etl.log
sql -f deploy/postgres/configure-etl.sql >/tmp/etl-repeat.log
sh deploy/postgres/init-databases.sh >/tmp/reinit.log
sql -f deploy/postgres/configure-etl.sql >/tmp/etl-after-init.log
check 'reinicialización conserva prohibición de borrado' agenda_db "SELECT NOT has_table_privilege('agenda_app','appointments','DELETE') AND NOT has_table_privilege('agenda_app','appointments','TRUNCATE')"
sql -d agenda_db -f tests/origen/privileges.sql

for table in appointments clinics practitioners services specialties; do
  expected="$(sql -d agenda_db -c "SELECT count(id) FROM $table")"
  actual="$(PGUSER=agenda_etl PGPASSWORD="$AGENDA_ETL_DB_PASSWORD" sql -d agenda_db -c "SELECT count(id) FROM $table")"
  [ "$actual" = "$expected" ] || { echo "FAIL: incomplete ETL read: $table"; exit 1; }
  echo "ok - agenda_etl lee $actual filas de $table sin app.clinic_id"
done
PGUSER=agenda_etl PGPASSWORD="$AGENDA_ETL_DB_PASSWORD" sql -d agenda_db -c 'SELECT p.id, p.clinic_id, p.display_name, s.name AS specialty, p.active, p.updated_at FROM practitioners p JOIN specialties s ON s.clinic_id=p.clinic_id AND s.id=p.specialty_id' >/dev/null
PGUSER=agenda_etl PGPASSWORD="$AGENDA_ETL_DB_PASSWORD" sql -d agenda_db -c 'SELECT s.id, s.clinic_id, s.name, s.duration_minutes, sp.name AS specialty, s.active FROM services s JOIN specialties sp ON sp.clinic_id=s.clinic_id AND sp.id=s.specialty_id' >/dev/null
PGUSER=tenancy_etl PGPASSWORD="$TENANCY_ETL_DB_PASSWORD" sql -d tenancy_db -c 'SELECT id,name FROM clinics' >/dev/null

for query in 'SELECT * FROM appointments' 'SELECT patient_id FROM appointments' 'SELECT created_by FROM appointments' 'SELECT closed_by FROM appointments' 'SELECT cancellation_reason FROM appointments' 'SELECT * FROM patients' 'SELECT user_id FROM practitioners' 'SELECT user_subject FROM practitioners' 'UPDATE appointments SET version=99' 'DELETE FROM appointments' 'TRUNCATE appointments' 'INSERT INTO clinics (id,timezone) VALUES (gen_random_uuid(), $$UTC$$)' 'CREATE TABLE forbidden (id int)' 'CREATE TEMP TABLE forbidden (id int)' 'SET ROLE agenda_owner' 'SET ROLE agenda_app' "SELECT practitioner_clinic_of_user('00000000-0000-0000-0000-000000000000')"; do
  denied agenda_etl "$AGENDA_ETL_DB_PASSWORD" agenda_db "$query"
done
for query in 'SELECT * FROM clinics' 'SELECT identifier FROM clinics' 'SELECT timezone FROM clinics' 'SELECT * FROM users' 'UPDATE clinics SET name=$$forbidden$$' 'DELETE FROM clinics' 'TRUNCATE clinics' 'INSERT INTO clinics(name) VALUES ($$forbidden$$)' 'SET ROLE tenancy_owner'; do
  denied tenancy_etl "$TENANCY_ETL_DB_PASSWORD" tenancy_db "$query"
done
denied agenda_app "$AGENDA_DB_APP_PASSWORD" agenda_db 'SET ROLE agenda_etl'
for target in 'agenda_etl tenancy_db' 'tenancy_etl agenda_db'; do
  set -- $target
  case "$1" in agenda_etl) password="$AGENDA_ETL_DB_PASSWORD" ;; tenancy_etl) password="$TENANCY_ETL_DB_PASSWORD" ;; esac
  if output="$(PGUSER="$1" PGPASSWORD="$password" sql -d "$2" -c 'SELECT 1' 2>&1)"; then
    echo "FAIL: $1 connected to $2"; exit 1
  fi
  case "$output" in
    *'permission denied for database'*) echo "ok - $1 no puede conectar a $2" ;;
    *) echo "FAIL: unexpected connection error: $output"; exit 1 ;;
  esac
done

# La configuración debe fallar ante privilegios heredados o de PUBLIC.
sql -d agenda_db -c 'GRANT SELECT(patient_id) ON appointments TO PUBLIC'
if sql -f deploy/postgres/configure-etl.sql >/tmp/public-grant.log 2>&1; then
  echo 'FAIL: accepted PUBLIC sensitive column'; exit 1
fi
sql -d agenda_db -c 'REVOKE SELECT(patient_id) ON appointments FROM PUBLIC'
sql -c 'GRANT agenda_readonly TO agenda_etl'
if sh deploy/postgres/init-databases.sh >/tmp/membership.log 2>&1; then
  echo 'FAIL: accepted ETL membership'; exit 1
fi
sql -c 'REVOKE agenda_readonly FROM agenda_etl'
sh deploy/postgres/init-databases.sh >/tmp/final-init.log
sql -f deploy/postgres/configure-etl.sql >/tmp/final-etl.log
echo 'ok - PUBLIC y membresías inesperadas rechazan la habilitación ETL'

sh deploy/postgres/test-rls.sh
sh deploy/postgres/test-privileges.sh
sh deploy/postgres/test-audit-invariants.sh
echo 'Todas las pruebas de origen y permisos ETL pasaron.'
