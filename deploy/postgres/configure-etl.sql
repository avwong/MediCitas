-- Reejecutable después de las migraciones. Lo ejecuta la infraestructura,
-- nunca el extractor. Cada base aplica sus cambios en una transacción.
\set ON_ERROR_STOP on
\connect agenda_db
BEGIN;
\set etl agenda_etl
\set owner agenda_owner
\ir reset-etl-grants.sql

GRANT SELECT (id, clinic_id, practitioner_id, service_id, starts_at, ends_at,
    status, rescheduled_from_id, created_at, closed_at, version, updated_at)
ON appointments TO agenda_etl;
GRANT SELECT (id, timezone) ON clinics TO agenda_etl;
GRANT SELECT (id, clinic_id, display_name, specialty_id, active, updated_at)
ON practitioners TO agenda_etl;
GRANT SELECT (id, clinic_id, name, duration_minutes, specialty_id, active)
ON services TO agenda_etl;
GRANT SELECT (id, clinic_id, name) ON specialties TO agenda_etl;

-- specialty_id solo sirve para el join de origen; el crudo exporta el nombre.
DROP POLICY IF EXISTS etl_read ON appointments;
CREATE POLICY etl_read ON appointments FOR SELECT TO agenda_etl USING (true);
DROP POLICY IF EXISTS etl_read ON clinics;
CREATE POLICY etl_read ON clinics FOR SELECT TO agenda_etl USING (true);
DROP POLICY IF EXISTS etl_read ON practitioners;
CREATE POLICY etl_read ON practitioners FOR SELECT TO agenda_etl USING (true);
DROP POLICY IF EXISTS etl_read ON services;
CREATE POLICY etl_read ON services FOR SELECT TO agenda_etl USING (true);
DROP POLICY IF EXISTS etl_read ON specialties;
CREATE POLICY etl_read ON specialties FOR SELECT TO agenda_etl USING (true);
COMMIT;

\connect tenancy_db
BEGIN;
\set etl tenancy_etl
\set owner tenancy_owner
\ir reset-etl-grants.sql
GRANT SELECT (id, name) ON clinics TO tenancy_etl;
COMMIT;
