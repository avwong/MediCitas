-- Solo este Compose de rendimiento crea la marca. No es una migración OLTP.
CREATE SCHEMA IF NOT EXISTS benchmark AUTHORIZATION agenda_owner;
COMMENT ON SCHEMA benchmark IS 'medicitas-synthetic-only-v1';
