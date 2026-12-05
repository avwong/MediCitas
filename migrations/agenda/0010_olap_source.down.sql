-- Retirar el consumidor OLAP antes de revertir: se pierden las marcas/versión.
BEGIN;
SET LOCAL lock_timeout = '10s';
LOCK TABLE practitioners, appointments IN ACCESS EXCLUSIVE MODE;

DROP TRIGGER appointments_prevent_removal ON appointments;
DROP FUNCTION prevent_appointment_removal();
DROP TRIGGER practitioners_track_update ON practitioners;
DROP FUNCTION track_practitioner_update();
ALTER TABLE practitioners DROP COLUMN updated_at;
DROP TRIGGER appointments_track_version ON appointments;
DROP FUNCTION track_appointment_version();
DROP INDEX idx_appointments_updated_at_id;
ALTER TABLE appointments DROP COLUMN version, DROP COLUMN updated_at;
-- Restaura el ACL anterior de 0009. El guard de estados nunca se reemplazó.
GRANT DELETE ON appointments TO agenda_app;
COMMIT;
