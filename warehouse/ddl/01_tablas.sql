-- Catálogo del warehouse de MediCitas (contrato 2) en Hive Metastore.
--
-- Lo ejecuta `python -m medicitas_etl init` (spark/jobs/medicitas_etl/catalogo.py),
-- que reemplaza {raiz} por la carpeta del warehouse (file:///data/warehouse) y
-- {inicial} por la carpeta vacía de la primera versión de cada tabla.
-- Todas las sentencias son idempotentes: se pueden correr en cada arranque.
--
-- Las tablas con datos que cambian en cada publicación se llaman `*_datos`.
-- Los consumidores no las leen directamente: leen las vistas de 02_vistas.sql,
-- que conservan los nombres del contrato (fact_cita, dim_clinica, ...).
-- Cada publicación escribe carpetas nuevas y luego cambia la ubicación de la
-- tabla o de la partición; nunca sobrescribe archivos visibles.

CREATE DATABASE IF NOT EXISTS medicitas_dw
COMMENT 'Warehouse dimensional de MediCitas (Etapa 2)'
LOCATION '{raiz}';

-- Hecho: una fila por cita (snapshot acumulativo), particionado por el mes de
-- atención programada en la zona horaria de la clínica.
CREATE TABLE IF NOT EXISTS medicitas_dw.fact_cita_datos (
    appointment_id      STRING,
    clinic_id           STRING,
    clinica_sk          BIGINT,
    profesional_sk      BIGINT,
    servicio_sk         BIGINT,
    fecha_creacion_sk   INT,
    fecha_atencion_sk   INT,
    estado              STRING,
    cita_original_id    STRING,
    creada_en           TIMESTAMP,
    atencion_programada TIMESTAMP,
    atencion_termina    TIMESTAMP,
    cerrada_en          TIMESTAMP,
    anticipacion_horas  DOUBLE,
    version_aplicada    INT,
    lote_id             STRING,
    cargado_en          TIMESTAMP,
    mes_atencion        STRING
)
USING parquet
PARTITIONED BY (mes_atencion)
LOCATION '{raiz}/fact_cita/{inicial}';

CREATE TABLE IF NOT EXISTS medicitas_dw.dim_clinica_datos (
    clinica_sk   BIGINT,
    clinic_id    STRING,
    nombre       STRING,
    zona_horaria STRING
)
USING parquet
LOCATION '{raiz}/dim_clinica/{inicial}';

CREATE TABLE IF NOT EXISTS medicitas_dw.dim_servicio_datos (
    servicio_sk      BIGINT,
    service_id       STRING,
    clinic_id        STRING,
    nombre           STRING,
    duracion_minutos INT,
    especialidad     STRING,
    activo           BOOLEAN
)
USING parquet
LOCATION '{raiz}/dim_servicio/{inicial}';

-- SCD tipo 2 sobre `especialidad`: una fila por versión.
CREATE TABLE IF NOT EXISTS medicitas_dw.dim_profesional_datos (
    profesional_sk  BIGINT,
    practitioner_id STRING,
    clinic_id       STRING,
    nombre          STRING,
    especialidad    STRING,
    vigente_desde   TIMESTAMP,
    vigente_hasta   TIMESTAMP,
    es_actual       BOOLEAN
)
USING parquet
LOCATION '{raiz}/dim_profesional/{inicial}';

-- Estática: se escribe una vez, en la inicialización.
CREATE TABLE IF NOT EXISTS medicitas_dw.dim_fecha (
    fecha_sk   INT,
    fecha      DATE,
    anio       INT,
    mes        INT,
    dia        INT,
    dia_semana INT,
    anio_mes   STRING
)
USING parquet
LOCATION '{raiz}/dim_fecha/{inicial}';

-- Tablas de control (contrato 2, sección 3.3).
CREATE TABLE IF NOT EXISTS medicitas_dw.ctl_lote (
    lote_id       STRING,
    tipo          STRING,
    ventana_desde TIMESTAMP,
    ventana_hasta TIMESTAMP,
    leidos        BIGINT,
    invalidos     BIGINT,
    duplicados    BIGINT,
    obsoletos     BIGINT,
    nuevos        BIGINT,
    actualizados  BIGINT,
    aplicados     BIGINT,
    estado        STRING,
    iniciado_en   TIMESTAMP,
    terminado_en  TIMESTAMP
)
USING parquet
LOCATION '{raiz}/ctl_lote/{inicial}';

CREATE TABLE IF NOT EXISTS medicitas_dw.ctl_cuarentena (
    lote_id        STRING,
    entidad        STRING,
    registro_id    STRING,
    motivo_codigo  STRING,
    motivo_detalle STRING,
    registro       STRING,
    registrado_en  TIMESTAMP
)
USING parquet
LOCATION '{raiz}/ctl_cuarentena/{inicial}';

CREATE TABLE IF NOT EXISTS medicitas_dw.ctl_publicacion (
    lote_id        STRING,
    particion      STRING,
    estado         STRING,
    actualizado_en TIMESTAMP
)
USING parquet
LOCATION '{raiz}/ctl_publicacion/{inicial}';

-- Una sola fila. `estado` = BLOQUEADO mientras se publica o se recupera.
CREATE TABLE IF NOT EXISTS medicitas_dw.ctl_estado_dw (
    estado                    STRING,
    ultimo_lote_id            STRING,
    ultima_carga_terminada_en TIMESTAMP,
    actualizado_en            TIMESTAMP
)
USING parquet
LOCATION '{raiz}/ctl_estado_dw/{inicial}';
