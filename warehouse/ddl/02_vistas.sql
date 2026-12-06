-- Vistas que leen los consumidores (indicadores, SCD2, Superset y pruebas).
--
-- Conservan los nombres del contrato 2 y agregan una "compuerta": si
-- `ctl_estado_dw` no tiene exactamente una fila en estado DISPONIBLE, la
-- consulta falla con un mensaje claro en lugar de devolver datos. Así, durante
-- una publicación o una recuperación nadie ve una mezcla de particiones viejas
-- y nuevas (E2-8). El OLTP no se ve afectado.
--
-- `dim_fecha` es estática y las tablas `ctl_*` son de control: se leen
-- directamente, para que el dashboard pueda mostrar el estado BLOQUEADO.

CREATE OR REPLACE VIEW medicitas_dw.fact_cita AS
SELECT d.*
FROM medicitas_dw.fact_cita_datos d
CROSS JOIN (
    SELECT CASE WHEN count(*) = 1 AND max(estado) = 'DISPONIBLE' THEN true
                ELSE raise_error('MediCitas DW: publicacion o recuperacion en curso, reintente en unos segundos')
           END AS disponible
    FROM medicitas_dw.ctl_estado_dw
) compuerta
WHERE compuerta.disponible;

CREATE OR REPLACE VIEW medicitas_dw.dim_clinica AS
SELECT d.*
FROM medicitas_dw.dim_clinica_datos d
CROSS JOIN (
    SELECT CASE WHEN count(*) = 1 AND max(estado) = 'DISPONIBLE' THEN true
                ELSE raise_error('MediCitas DW: publicacion o recuperacion en curso, reintente en unos segundos')
           END AS disponible
    FROM medicitas_dw.ctl_estado_dw
) compuerta
WHERE compuerta.disponible;

CREATE OR REPLACE VIEW medicitas_dw.dim_servicio AS
SELECT d.*
FROM medicitas_dw.dim_servicio_datos d
CROSS JOIN (
    SELECT CASE WHEN count(*) = 1 AND max(estado) = 'DISPONIBLE' THEN true
                ELSE raise_error('MediCitas DW: publicacion o recuperacion en curso, reintente en unos segundos')
           END AS disponible
    FROM medicitas_dw.ctl_estado_dw
) compuerta
WHERE compuerta.disponible;

CREATE OR REPLACE VIEW medicitas_dw.dim_profesional AS
SELECT d.*
FROM medicitas_dw.dim_profesional_datos d
CROSS JOIN (
    SELECT CASE WHEN count(*) = 1 AND max(estado) = 'DISPONIBLE' THEN true
                ELSE raise_error('MediCitas DW: publicacion o recuperacion en curso, reintente en unos segundos')
           END AS disponible
    FROM medicitas_dw.ctl_estado_dw
) compuerta
WHERE compuerta.disponible;
