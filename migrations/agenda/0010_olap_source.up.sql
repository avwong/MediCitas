-- E2-1: último estado confirmado de cada cita; no es un historial de eventos.
BEGIN;
SET LOCAL lock_timeout = '10s';

-- Mismo orden que la reserva: primero profesional, después cita. El bloqueo
-- permanece hasta COMMIT, incluido el intervalo sin el guard de actualización.
LOCK TABLE practitioners, appointments IN ACCESS EXCLUSIVE MODE;

ALTER TABLE appointments
    ADD COLUMN version INTEGER,
    ADD COLUMN updated_at TIMESTAMPTZ;

ALTER TABLE appointments DISABLE TRIGGER appointments_guard_update;
UPDATE appointments
SET version = CASE WHEN status = 'booked' THEN 1 ELSE 2 END,
    updated_at = COALESCE(closed_at, created_at);
ALTER TABLE appointments ENABLE TRIGGER appointments_guard_update;

ALTER TABLE appointments
    ALTER COLUMN version SET NOT NULL,
    ALTER COLUMN updated_at SET NOT NULL,
    ADD CONSTRAINT appointments_version_positive CHECK (version >= 1);

CREATE FUNCTION track_appointment_version()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        NEW.version := 1;
    ELSE
        NEW.version := OLD.version + 1;
    END IF;
    -- Hora de la modificación, no de inicio ni de confirmación de la transacción.
    -- El extractor debe resolver aparte las confirmaciones tardías (E2-2).
    NEW.updated_at := clock_timestamp();
    RETURN NEW;
END;
$$;

-- PostgreSQL ordena los BEFORE por nombre: guard_update valida primero;
-- track_version no habilita cambios que el ciclo de vida prohíbe.
CREATE TRIGGER appointments_track_version
BEFORE INSERT OR UPDATE ON appointments
FOR EACH ROW EXECUTE FUNCTION track_appointment_version();

CREATE INDEX idx_appointments_updated_at_id ON appointments (updated_at, id);

ALTER TABLE practitioners ADD COLUMN updated_at TIMESTAMPTZ;
UPDATE practitioners SET updated_at = created_at;
ALTER TABLE practitioners ALTER COLUMN updated_at SET NOT NULL;

CREATE FUNCTION track_practitioner_update()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at := clock_timestamp();
    RETURN NEW;
END;
$$;

CREATE TRIGGER practitioners_track_update
BEFORE INSERT OR UPDATE ON practitioners
FOR EACH ROW EXECUTE FUNCTION track_practitioner_update();

-- Una FK ON DELETE RESTRICT solo protege filas referenciadas. Se prohíbe
-- explícitamente el borrado, también para citas sin descendiente reprogramado.
CREATE FUNCTION prevent_appointment_removal()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'appointments cannot be deleted; use cancellation or rescheduling'
        USING ERRCODE = 'check_violation';
END;
$$;

CREATE TRIGGER appointments_prevent_removal
BEFORE DELETE OR TRUNCATE ON appointments
FOR EACH STATEMENT EXECUTE FUNCTION prevent_appointment_removal();

REVOKE DELETE, TRUNCATE ON appointments FROM agenda_app;

COMMENT ON COLUMN appointments.version IS 'Versión por cita: 1 al insertar y +1 por actualización válida, en la misma transacción.';
COMMENT ON COLUMN appointments.updated_at IS 'Hora de modificación; no representa el instante de COMMIT. El corte de extracción debe tratar confirmaciones tardías.';
COMMENT ON COLUMN practitioners.updated_at IS 'Hora de la última modificación del profesional, utilizada por la dimensión SCD2.';
COMMIT;
