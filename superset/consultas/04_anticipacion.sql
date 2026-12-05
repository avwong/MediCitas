-- Indicador d) Anticipacion promedio de las reservas, en horas
--
-- anticipacion = promedio de anticipacion_horas (creacion -> atencion programada)
-- sobre las citas que no estan `rescheduled`. La cita nueva creada por una
-- reprogramacion usa su propia fecha de creacion (ya viene asi en el hecho).
-- Si no hay citas en el periodo el resultado es NULL ("sin datos").
-- Se entregan la suma y la cantidad para que el dashboard pueda agregar
-- varios periodos como SUM(horas_total) / SUM(citas_base).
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
        sum(CASE WHEN estado <> 'rescheduled' THEN anticipacion_horas END) AS horas_total,
        count_if(estado <> 'rescheduled')                                  AS citas_base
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
    horas_total, citas_base,
    horas_total / NULLIF(citas_base, 0) AS anticipacion_promedio_horas
FROM agrupado
ORDER BY clinic_id, mes_atencion, nivel, profesional, servicio
