# Origen OLTP para la extracción

Este componente prepara los datos de origen y las cuentas ETL de Isaac (E2-1 y la parte de E2-10 correspondiente al origen). El extractor, los lotes Parquet y Airflow se implementan en los bloques posteriores; este cambio no acredita un recorrido OLAP completo.

La interfaz sigue [el contrato, secciones 2 y 5](01-contratos.md). No se modifican el SCD2, los indicadores ni el conjunto de control.

## Versionado y migración

`migrations/agenda/0010_olap_source.up.sql` agrega:

| Tabla | Cambio |
| --- | --- |
| `appointments` | `version INTEGER NOT NULL`, `updated_at TIMESTAMPTZ NOT NULL`, índice `(updated_at, id)` y prohibición de borrado físico |
| `practitioners` | `updated_at TIMESTAMPTZ NOT NULL` |

En las citas existentes se asigna versión 1 a `booked` y 2 a los estados finales; la fecha se obtiene de `COALESCE(closed_at, created_at)`. En los profesionales se usa `created_at`. No se inventa un historial anterior.

El guard de la migración 0007 rechaza actualizar una cita finalizada y también un UPDATE que mantenga `booked`. Por eso el backfill desactiva **solo ese trigger**, dentro de una transacción con bloqueo exclusivo de las tablas, y lo reactiva antes de confirmar. El bloqueo se toma primero sobre profesionales y luego sobre citas, siguiendo el orden de la reserva. Un fallo revierte columnas, datos y estado del trigger. `lock_timeout = 10s` limita la espera de adquisición, no la duración del backfill; debe programarse en una pausa de mantenimiento según el volumen.

Después de migrar, los triggers de actualización se ejecutan por nombre: `appointments_guard_update` valida el cierre y `appointments_track_version` incrementa la versión. Al insertar se fuerza versión 1, incluso si el cliente intenta enviar otra. Cancelar, reprogramar o registrar desenlace deja versión 2 en el ciclo de vida actual, que permite una sola transición de `booked` a final. La cita nueva de una reprogramación tiene su propio id y versión 1, conservando `rescheduled_from_id`.

La marca se obtiene con `clock_timestamp()` en la transacción de negocio. **No es una hora de COMMIT**: una transacción puede confirmar después de un corte de extracción. El siguiente bloque debe resolver esa carrera antes de avanzar un checkpoint; la marca temporal o el índice por sí solos no la resuelven.

El contrato describe `ON DELETE RESTRICT` como protección del borrado. Esa FK solo impide borrar filas referenciadas: no protege cualquier cita. La 0010 incorpora un trigger que rechaza DELETE y TRUNCATE, también como owner, y retira esos permisos de `agenda_app`. No modifica la interfaz del contrato. El dueño sigue siendo una identidad administrativa capaz de alterar el esquema; no debe usarse en la aplicación ni en el extractor.

El `down` retira las columnas, índice y triggers nuevos y restaura el permiso DELETE anterior de la aplicación. Conserva el guard original. Debe ejecutarse con los consumidores OLAP detenidos: pierde las marcas de extracción y requiere reconstruir el estado correspondiente si luego se vuelve a aplicar. No es un mecanismo de recuperación de lotes.

## Cuentas de extracción

`deploy/postgres/init-databases.sh` crea `agenda_etl` y `tenancy_etl` antes de las migraciones. Ambas son `LOGIN`, `NOINHERIT`, `NOSUPERUSER`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION` y `NOBYPASSRLS`. Solo reciben conexión y uso de esquema en su base. La inicialización rechaza membresías inesperadas en ambas direcciones: `NOINHERIT` por sí solo no impediría `SET ROLE`.

Después de migrar, el servicio `db-etl-grants` aplica `deploy/postgres/configure-etl.sql`, que usa `reset-etl-grants.sql` para retirar concesiones previas tanto de tabla como de columna. No se conceden privilegios ETL por defecto a tablas futuras. Cada base se configura en una transacción; no existe una transacción distribuida entre las dos bases. Si el trabajo falla, Compose no inicia la semilla ni las aplicaciones dependientes. En actualizaciones de una pila ya activa deben detenerse antes los futuros consumidores ETL.

| Cuenta | Tabla | Columnas autorizadas |
| --- | --- | --- |
| `agenda_etl` | `appointments` | Las 12 columnas del contrato crudo |
| `agenda_etl` | `clinics` | `id`, `timezone` |
| `agenda_etl` | `practitioners` | `id`, `clinic_id`, `display_name`, `specialty_id`, `active`, `updated_at` |
| `agenda_etl` | `services` | `id`, `clinic_id`, `name`, `duration_minutes`, `specialty_id`, `active` |
| `agenda_etl` | `specialties` | `id`, `clinic_id`, `name` |
| `tenancy_etl` | `clinics` | `id`, `name` |

`specialty_id` permite unir el origen con `specialties`; el crudo exportará el nombre como `specialty`. No hay acceso ETL a `patients`, a las cuatro columnas prohibidas de citas, a identidades de profesionales ni a usuarios de Tenancy. `SELECT *` sobre tablas con columnas no autorizadas falla. Tampoco se permiten escrituras, DDL, tablas temporales ni asumir los roles de aplicación o dueño.

Las cinco tablas de Agenda conservan su política original de clínica y añaden `FOR SELECT TO agenda_etl USING (true)`. El ETL lee todas las clínicas autorizadas sin `app.clinic_id`; los usuarios normales siguen aislados. Si existen privilegios de datos concedidos a PUBLIC, la configuración falla y exige revisar el ACL: revocar al ETL no neutralizaría esos privilegios públicos.

## Instalación y actualización

Para una instalación nueva, preparar `.env` desde `.env.example`, sustituir las contraseñas de ejemplo y ejecutar:

```sh
docker compose up --build -d
```

Sobre un volumen existente, agregar `AGENDA_ETL_DB_PASSWORD` y `TENANCY_ETL_DB_PASSWORD` al entorno local y aplicar explícitamente la cadena. No se depende de `/docker-entrypoint-initdb.d` ni se borra el volumen:

```sh
docker compose run --rm db-init
docker compose run --rm migrate-agenda
docker compose run --rm migrate-tenancy
docker compose run --rm db-etl-grants
docker compose up --build -d
```

Si `db-init` detecta membresías o `db-etl-grants` detecta permisos de PUBLIC, revisar la configuración administrativa indicada por el error y reejecutar. No resolverlo con `BYPASSRLS`, permisos de dueño o desactivación de RLS. La infraestructura usa la cuenta administrativa para preparar roles; el extractor utilizará exclusivamente las cuentas ETL.

Si falla `migrate-agenda`, el migrador puede dejar `schema_migrations.dirty = true` aunque PostgreSQL haya revertido la transacción. Antes de reparar esa marca, comprobar la versión, la ausencia de las columnas nuevas y que `appointments_guard_update` siga habilitado. Solo si se confirma el rollback completo de la 0010 corresponde restablecer la marca a 9 y reintentar; no marcar la 10 como aplicada para ocultar el error.

## Pruebas reproducibles

Desde la raíz, con Docker Compose v2:

```sh
docker compose -p medicitas-origen-check -f tests/origen/docker-compose.yml up -d --force-recreate postgres
docker compose -p medicitas-origen-check -f tests/origen/docker-compose.yml run --rm test
docker compose -p medicitas-origen-check -f tests/origen/docker-compose.yml down
```

Ese proyecto tiene una base efímera en `tmpfs`, sin puertos del host ni volumen de desarrollo. El primer comando la reinicia deliberadamente para cada corrida. Las credenciales son las sintéticas de `.env.example`. Las pruebas aplican SQL como los roles owner y realizan las lecturas prohibidas/permitidas mediante conexiones ETL reales.

| Evidencia automatizada | Qué comprueba |
| --- | --- |
| `tests/origen/run.sh` | Migración limpia, down/up, histórico de 39 citas con cinco estados, 9 profesionales, fallo antes del COMMIT y backfill exacto sin alterar datos anteriores |
| `tests/origen/lifecycle.sql` | Creación, cancelación, ambos desenlaces, reprogramación con dos ids, rollback, versión controlada por trigger, cambio de especialidad, guard original y rechazo de DELETE/TRUNCATE |
| `tests/origen/privileges.sql` y conexiones de `run.sh` | Atributos de roles, cinco políticas SELECT, ausencia de membresías/privilegios amplios, columnas sensibles prohibidas, reejecución de inicialización, PUBLIC y acceso entre bases |
| Scripts existentes de privilegios, RLS y auditoría | Aislamiento normal y regresión de las garantías de datos de la Etapa 1 |

Regresión completa en PowerShell 7, con Go y Docker disponibles:

```powershell
.\scripts\verify-p1-isolated.ps1
```

El wrapper resuelve el Compose principal usando solo `.env.example`, elimina nombres fijos y puertos del host, asigna imágenes/red/volumen a un proyecto aleatorio y ejecuta `verify-p1.ps1` sin modificarlo. Al terminar retira únicamente los contenedores, red y volumen de ese proyecto de prueba. Incluye compilación, `go test ./...`, `go vet ./...`, APIs reales, reserva concurrente, aislamiento y auditoría. Para conservar sus resultados se puede redirigir la salida a un archivo fuera del repositorio. Las imágenes de prueba permanecen en la caché local de Docker.

Verificación del 5 de diciembre de 2026: pasaron la suite de origen, `go test ./...`, `go vet ./...` y las ocho suites de integración de la Etapa 1. Se probó también el wrapper completo, con salida 0 y limpieza de su proyecto, en 133,6 segundos con imágenes previamente compiladas. Entorno: Go 1.27.0 en Windows, PostgreSQL 17.11, Docker Compose 5.6.1 y 5,79 GiB disponibles para Docker. Ese tiempo es de verificación, no una medición de rendimiento OLAP.

## Límites y continuidad

- El último commit anterior a la incorporación de contratos OLAP en la historia revisada es `a25cbe3c625df178ddc383884778700f63002539`. Es una referencia candidata de la Etapa 1; sin evidencia de la entrega oficial no se crea un tag de entrega.
- No se ha recibido el entorno base del docente. Es necesario para la integración posterior de Spark, Hive, Thrift Server y Superset, no para estas pruebas de PostgreSQL 17.
- La consistencia de un corte entre `agenda_db` y `tenancy_db`, las confirmaciones tardías, manifiestos, checkpoint y lectura PySpark pertenecen al extractor pendiente.
- Andrés mantiene ETL/warehouse; Alina mantiene SCD2/indicadores/Superset. Una interfaz mínima pendiente de sus implementaciones debe identificarse como tal y no usarse para afirmar un recorrido real exitoso.

Referencias técnicas: [orden de triggers de PostgreSQL 17](https://www.postgresql.org/docs/17/sql-createtrigger.html), [permisos por columna](https://www.postgresql.org/docs/17/sql-grant.html) y [políticas RLS](https://www.postgresql.org/docs/17/ddl-rowsecurity.html).
