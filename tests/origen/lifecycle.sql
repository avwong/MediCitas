BEGIN;
CREATE FUNCTION pg_temp.assert_true(value boolean, label text) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF value IS DISTINCT FROM true THEN RAISE EXCEPTION 'FAIL: %', label; END IF;
    RAISE NOTICE 'ok - %', label;
END;
$$;

DO $$
DECLARE
    base appointments%ROWTYPE;
    original appointments%ROWTYPE;
    changed appointments%ROWTYPE;
    replacement appointments%ROWTYPE;
    before_update timestamptz;
    before_prof timestamptz;
    new_specialty uuid;
    final_status text;
BEGIN
    SELECT * INTO STRICT base FROM appointments ORDER BY id LIMIT 1;
    -- Inserción explícitamente intenta inyectar versión/timestamp: el trigger manda.
    INSERT INTO appointments(clinic_id,patient_id,practitioner_id,service_id,
        starts_at,ends_at,created_by,version,updated_at)
    VALUES(base.clinic_id,base.patient_id,base.practitioner_id,base.service_id,
        '2040-01-01T12:00:00Z','2040-01-01T12:00:00Z','origen-test',99,'1900-01-01')
    RETURNING * INTO original;
    PERFORM pg_temp.assert_true(original.version=1 AND original.updated_at >= transaction_timestamp(), 'inserción version 1 y timestamp controlados por BD');
    PERFORM pg_temp.assert_true(original.ends_at > original.starts_at, 'trigger original calcula duración');

    BEGIN
        UPDATE appointments SET status='cancelled',closed_at=clock_timestamp(),closed_by='origen-test',cancellation_reason='synthetic' WHERE id=original.id;
        RAISE EXCEPTION 'rollback-probe' USING ERRCODE='P0002';
    EXCEPTION WHEN no_data_found THEN NULL;
    END;
    SELECT * INTO STRICT changed FROM appointments WHERE id=original.id;
    PERFORM pg_temp.assert_true(changed.status='booked' AND changed.version=1 AND changed.updated_at=original.updated_at, 'rollback conserva estado, versión y timestamp');

    UPDATE appointments SET status='cancelled',closed_at=clock_timestamp(),closed_by='origen-test',cancellation_reason='synthetic',version=-1,updated_at='1900-01-01' WHERE id=original.id RETURNING * INTO changed;
    PERFORM pg_temp.assert_true(changed.version=2 AND changed.updated_at >= original.updated_at, 'cancelación incrementa versión ignorando valores inyectados');
    BEGIN
        UPDATE appointments SET status='booked',closed_at=NULL,closed_by=NULL,cancellation_reason=NULL WHERE id=original.id;
        RAISE EXCEPTION 'FAIL: final appointment changed';
    EXCEPTION WHEN check_violation THEN RAISE NOTICE 'ok - estado final inmutable';
    END;
    BEGIN
        DELETE FROM appointments WHERE id=original.id;
        RAISE EXCEPTION 'FAIL: unreferenced appointment deleted';
    EXCEPTION WHEN check_violation THEN RAISE NOTICE 'ok - DELETE rechazado incluso como owner';
    END;
    BEGIN
        TRUNCATE appointments;
        RAISE EXCEPTION 'FAIL: appointments truncated';
    EXCEPTION WHEN check_violation THEN RAISE NOTICE 'ok - TRUNCATE rechazado incluso como owner';
    END;

    INSERT INTO appointments(clinic_id,patient_id,practitioner_id,service_id,starts_at,ends_at,created_by)
    VALUES(base.clinic_id,base.patient_id,base.practitioner_id,base.service_id,'2040-01-02T12:00:00Z','2040-01-02T12:00:00Z','origen-test') RETURNING * INTO original;
    UPDATE appointments SET status='rescheduled',closed_at=clock_timestamp(),closed_by='origen-test' WHERE id=original.id RETURNING * INTO changed;
    INSERT INTO appointments(clinic_id,patient_id,practitioner_id,service_id,starts_at,ends_at,created_by,rescheduled_from_id)
    VALUES(base.clinic_id,base.patient_id,base.practitioner_id,base.service_id,'2040-01-03T12:00:00Z','2040-01-03T12:00:00Z','origen-test',original.id) RETURNING * INTO replacement;
    PERFORM pg_temp.assert_true(changed.version=2 AND replacement.version=1 AND replacement.id<>original.id AND replacement.rescheduled_from_id=original.id, 'reprogramación conserva ambas identidades y versiones');
    BEGIN
        UPDATE appointments SET version=55 WHERE id=replacement.id;
        RAISE EXCEPTION 'FAIL: booked metadata-only update accepted';
    EXCEPTION WHEN check_violation THEN RAISE NOTICE 'ok - guard original prohíbe actualizar booked sin cierre';
    END;
    BEGIN
        UPDATE appointments SET status='no_show',closed_at='2040-01-04',closed_by='test',starts_at='2040-01-04' WHERE id=replacement.id;
        RAISE EXCEPTION 'FAIL: immutable booking data changed';
    EXCEPTION WHEN check_violation THEN RAISE NOTICE 'ok - atributos originales de reserva inmutables';
    END;

    FOREACH final_status IN ARRAY ARRAY['attended','no_show'] LOOP
        INSERT INTO appointments(clinic_id,patient_id,practitioner_id,service_id,starts_at,ends_at,created_by)
        VALUES(base.clinic_id,base.patient_id,base.practitioner_id,base.service_id,'2010-01-01T12:00:00Z','2010-01-01T12:00:00Z','origen-test') RETURNING * INTO original;
        UPDATE appointments SET status=final_status,closed_at=clock_timestamp(),closed_by='origen-test' WHERE id=original.id RETURNING * INTO changed;
        PERFORM pg_temp.assert_true(changed.version=2 AND changed.updated_at >= original.updated_at, 'desenlace ' || final_status || ' versionado');
    END LOOP;

    SELECT updated_at INTO STRICT before_prof FROM practitioners WHERE id=base.practitioner_id;
    SELECT id INTO STRICT new_specialty FROM specialties WHERE clinic_id=base.clinic_id AND id<>(SELECT specialty_id FROM practitioners WHERE id=base.practitioner_id) ORDER BY id LIMIT 1;
    before_update := clock_timestamp();
    UPDATE practitioners SET specialty_id=new_specialty,updated_at='1900-01-01' WHERE id=base.practitioner_id;
    PERFORM pg_temp.assert_true((SELECT updated_at >= before_update AND updated_at > before_prof FROM practitioners WHERE id=base.practitioner_id), 'cambio de especialidad fecha al profesional');
    SELECT updated_at INTO before_prof FROM practitioners WHERE id=base.practitioner_id;
    BEGIN
        UPDATE practitioners SET active=NOT active WHERE id=base.practitioner_id;
        RAISE EXCEPTION 'rollback-probe' USING ERRCODE='P0002';
    EXCEPTION WHEN no_data_found THEN NULL;
    END;
    PERFORM pg_temp.assert_true((SELECT updated_at=before_prof FROM practitioners WHERE id=base.practitioner_id), 'rollback de profesional conserva marca');
END;
$$;
ROLLBACK;
