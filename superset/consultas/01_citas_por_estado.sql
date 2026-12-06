-- Indicador a) Cantidad de citas por estado y periodo
--
-- Cuenta las citas de cada estado. `rescheduled` es un estado independiente: no se mezcla con `cancelled`.
-- Un estado sin citas en el periodo da 0 (es un conteo, no una razon).
--
-- Tablas: fact_cita, dim_clinica, dim_profesional, dim_servicio (base medicitas_dw).
-- Cada fila trae un `nivel` que dice por que se agrupo:
--   clinica      una fila por clinica y mes de atencion
--   profesional  una fila por clinica, mes y profesional
--   servicio     una fila por clinica, mes y servicio
-- Un mismo profesional con varias versiones del SCD2 cuenta como uno solo:
-- se agrupa por practitioner_id y se muestra el nombre de su version mas reciente.
-- `profesional` y `servicio` solo traen valor en su propio nivel; en los demas son NULL.
-- Los LEFT JOIN evitan perder citas si faltara una dimension; el ETL ya envia
-- a cuarentena los hechos sin dimension, asi que no deberia ocurrir.

WITH base AS (
    SELECT
        f.clinic_id,
        c.nombre          AS clinica,
        f.mes_atencion,
        p.practitioner_id,
        p.nombre          AS profesional,
        p.vigente_desde   AS profesional_desde,
        s.service_id,
        s.nombre          AS servicio,
        f.estado,
        f.anticipacion_horas
    FROM fact_cita f
    LEFT JOIN dim_clinica     c ON f.clinica_sk     = c.clinica_sk
    LEFT JOIN dim_profesional p ON f.profesional_sk = p.profesional_sk
    LEFT JOIN dim_servicio    s ON f.servicio_sk    = s.servicio_sk
),
agrupado AS (
    SELECT
        CASE WHEN grouping(practitioner_id) = 0 THEN 'profesional'
             WHEN grouping(service_id)      = 0 THEN 'servicio'
             ELSE 'clinica' END                            AS nivel,
        clinic_id,
        max(clinica)                                       AS clinica,
        mes_atencion,
        practitioner_id,
        CASE WHEN grouping(practitioner_id) = 0
             THEN max_by(profesional, profesional_desde) END AS profesional,
        service_id,
        CASE WHEN grouping(service_id) = 0 THEN max(servicio) END AS servicio,
        count_if(estado = 'booked')      AS booked,
        count_if(estado = 'attended')    AS attended,
        count_if(estado = 'no_show')     AS no_show,
        count_if(estado = 'cancelled')   AS cancelled,
        count_if(estado = 'rescheduled') AS rescheduled,
        count(*)                         AS total
    FROM base
    GROUP BY GROUPING SETS (
        (clinic_id, mes_atencion),
        (clinic_id, mes_atencion, practitioner_id),
        (clinic_id, mes_atencion, service_id)
    )
)
SELECT
    nivel, clinic_id, clinica, mes_atencion,
    practitioner_id, profesional, service_id, servicio,
    booked, attended, no_show, cancelled, rescheduled, total
FROM agrupado
ORDER BY clinic_id, mes_atencion, nivel, profesional, servicio
