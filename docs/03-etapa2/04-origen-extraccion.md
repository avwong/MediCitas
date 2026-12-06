# Origen OLTP y extracción por lotes

Este componente de Isaac prepara el origen (E2-1), extrae el histórico y los incrementos (E2-2, E2-3 y la parte de E2-4 de extracción), y limita los permisos ETL (parte de E2-10). Produce lotes crudos Parquet con checkpoint recuperable. La coordinación está en [Airflow](05-airflow.md); la integración del warehouse sigue pendiente y todavía no se acredita un recorrido OLAP completo.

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

La marca se obtiene con `clock_timestamp()` en la transacción de negocio. **No es una hora de COMMIT**: una transacción puede confirmar después de un corte ingenuo de extracción. La barrera de escrituras descrita más adelante resuelve esa carrera; la marca temporal o el índice por sí solos no la resuelven.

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

`specialty_id` permite unir el origen con `specialties`; el crudo exporta el nombre como `specialty`. No hay acceso ETL a `patients`, a las cuatro columnas prohibidas de citas, a identidades de profesionales ni a usuarios de Tenancy. `SELECT *` sobre tablas con columnas no autorizadas falla. Tampoco se permiten escrituras, DDL, tablas temporales ni asumir los roles de aplicación o dueño.

Cada cuenta puede ejecutar únicamente una función elevada, `public.etl_lock_source()`, para obtener los bloqueos fijos descritos abajo. Se instala mediante `configure-etl.sql`, sin modificar migraciones aplicadas. Es `SECURITY DEFINER`, propiedad del owner de su base, sin argumentos, sin SQL dinámico y con `search_path=pg_catalog,pg_temp`; sus tablas están calificadas con `public`. Se revoca EXECUTE de PUBLIC. No devuelve ni modifica datos, ni concede al lector los privilegios de escritura que PostgreSQL exigiría para ejecutar directamente `LOCK ... SHARE`.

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

## Extractor y corte consistente

`extract/` usa Python 3.11, Psycopg 3.2.3 y PyArrow 17.0.0. Psycopg permite leer PostgreSQL por cursor de servidor sin cargar todas las citas en memoria; Arrow escribe esquemas explícitos compatibles con el consumidor PySpark 3.5.3/Java 17 existente. La imagen del extractor no instala Spark. Las transformaciones de negocio, deduplicación, cuarentena y warehouse siguen siendo responsabilidad de Andrés.

El extractor hace lo siguiente, bajo un candado exclusivo del volumen:

1. Valida la cadena publicada y recupera cualquier checkpoint pendiente antes de abrir conexiones de origen.
2. Abre transacciones `READ COMMITTED` como `tenancy_etl` y `agenda_etl`. Bloquea primero `tenancy_db.clinics` en SHARE; luego, en Agenda, `clinics`, `specialties`, `services`, `practitioners` y `appointments`, en ese orden. Profesionales preceden a citas, como en la reserva.
3. Con ambas barreras adquiridas, toma `window_to` mediante `clock_timestamp()` de Agenda. Las escrituras anteriores ya confirmaron o revirtieron; las nuevas esperan. Los SELECT posteriores ven los commits que hicieron esperar a los bloqueos. No se abre un snapshot REPEATABLE READ antes de la espera.
4. Lee citas con `updated_at <= window_to` para el inicial, o `window_from < updated_at <= window_to` para los incrementales. Lee dimensiones completas en cada lote. Conserva ambas identidades de una reprogramación. La ventana incluye todos los empates, aunque crucen fragmentos Parquet.
5. Termina los archivos y verifica que ambas conexiones sigan activas antes de confirmar las transacciones y liberar los bloqueos. Valida y publica fuera de esa pausa.

Los bloqueos SHARE permiten las lecturas normales y detienen escrituras de las tablas enumeradas. Las transacciones ETL no se declaran READ ONLY porque PostgreSQL rechaza ese modo de bloqueo en ellas; los permisos efectivos siguen impidiendo DML. Un deadlock o timeout aborta el intento y conserva el checkpoint. No se reintenta dentro de una transacción fallida.

El corte representa un estado común de las **tablas confirmadas** de ambas bases: al elegirlo, ambas están inmóviles. No convierte la saga de alta de clínica en una transacción distribuida. Una clínica presente solo en Tenancy aún no se exporta; si Agenda contiene una clínica sin nombre en Tenancy, se rechaza el lote sin inventar datos. Los joins de especialidades usan id y clínica; una referencia ausente produce un nulo que la validación rechaza.

Se presupone el reloj operativo normal del PostgreSQL compartido, sin retrocesos administrativos, y escrituras mediante los triggers habilitados. Se rechaza un corte que no avance respecto al checkpoint; esto no convierte una marca de reloj en un LSN. Restaurar la base a un estado anterior, deshabilitar triggers o alterar el reloj exige reconciliar origen/estado y establecer una nueva línea de extracción en un volumen separado, conservando los lotes anteriores.

| Variable | Valor predeterminado | Efecto |
| --- | --- | --- |
| `EXTRACT_CHUNK_ROWS` | `8192` | Máximo de filas por fragmento; permitido de 1 a 100000 |
| `EXTRACT_LOCK_TIMEOUT_MS` | `10000` | Límite de espera por bloqueo |
| `EXTRACT_TRANSACTION_TIMEOUT_MS` | `120000` | Límite por transacción y sentencia, PostgreSQL 17; debe superar el anterior |
| `EXTRACT_DB_HOST`, `EXTRACT_DB_PORT` | `postgres`, `5432` | Destino de las dos cuentas ETL; usuarios y bases son fijos |

El timeout de transacción del servidor limita también una pausa si el cliente se cuelga escribiendo archivos. Al vencer, desconecta al cliente y libera los bloqueos; el lote no se publica. La pausa incluye esperar el bloqueo de Agenda después del de Tenancy y escribir los Parquet temporales. Para cargas grandes debe programarse una ventana y medirla antes de aumentar límites. No existe todavía una medición de millones de citas.

## Archivos, publicación y recuperación

Los UUID se exportan como texto en minúsculas; timestamps como `timestamp[us, UTC]`, enteros como INT32, booleanos nativos y nulos reales. `extract/schema.py` fija las columnas y su nulabilidad. No se infiere el esquema ni se transportan identificadores de pacientes. El nombre de clínica viene de Tenancy y la zona horaria de Agenda. Un lote vacío mantiene un Parquet vacío con esquema y todas las dimensiones completas.

El id es `lote_YYYYMMDDTHHMMSS.ffffffZ`: se conservan los microsegundos del corte, el orden cronológico y la convención `lote_<corte UTC>`. Los campos del manifiesto siguen exactamente el contrato versión `"1"`. No se agregan métricas al manifiesto.

| Punto de interrupción | Estado y siguiente ejecución |
| --- | --- |
| Durante lectura/escritura o antes de publicar | Queda `/data/raw/_tmp/<batch_id>/`; se ignora. No se avanza el checkpoint y se relee desde la ventana anterior. |
| Después de publicar, antes del checkpoint | El lote completo ya está en `/data/raw/batch_id=<batch_id>/`. Se valida la cadena y se adopta ese lote en el checkpoint; esa ejecución devuelve `recovered=true` y no crea otro lote. |
| Después del checkpoint | La próxima ejecución usa el último `window_to` como límite exclusivo. |
| Manifiesto, archivo o cadena incoherente | Se falla sin avanzar estado. No se elimina, sobrescribe ni “repara” silenciosamente el lote. |

Los archivos se cierran y releen para verificar esquema, nulos, ventana, conteos y lista exacta de archivos. Se hace `fsync` de archivos y directorios; `_MANIFEST.json` con `COMPLETE` se escribe al final. Un `rename` dentro de `/data/raw` publica el directorio completo. Luego se persiste `/data/state/extraction.json` mediante archivo temporal, `fsync` y `replace`. Se requiere un volumen Linux local con renombrado atómico y bloqueos POSIX; no separar `raw/_tmp` y `raw` en sistemas de archivos distintos ni usar almacenamiento de objetos como si fuera un directorio local.

`/data/state/extraction.lock` usa `flock` sin espera: una segunda ejecución sobre el mismo volumen falla. El sistema libera el candado al morir el proceso. El checkpoint de extracción solo registra `batch_id` y `window_to`; nunca indica aplicación al warehouse. Los temporales huérfanos se conservan para diagnóstico y no se recorren como lotes publicados. Su limpieza manual requiere detener extractores y comprobar que se actúa únicamente sobre `_tmp`.

La recuperación valida actualmente **todos** los lotes publicados, incluidos sus archivos, antes de continuar. Es una elección conservadora de integridad, con costo proporcional al histórico conservado. No hay paginación, caché de validación ni índice adicional cuya consistencia deba recuperarse. Las mediciones separan ese costo del tiempo de bloqueo para evaluar una optimización posterior con datos de volumen.

## Ejecución y relectura

`docker-compose.yml` incluye `docker-compose.extract.yml`. El perfil `etl` ofrece el extractor y un volumen persistente `olap_data` montado en `/data`, listo para compartir con los componentes posteriores. La imagen ejecuta como UID 10001 y recibe solo las dos contraseñas ETL. La primera inicialización del volumen toma los permisos del directorio de la imagen; un volumen externo existente debe permitir escritura a ese UID.

Con la pila preparada según la sección de instalación:

```sh
docker compose --profile etl build extractor
docker compose --profile etl run --rm extractor run --mode initial
docker compose --profile etl run --rm extractor run --mode incremental
```

`run` sin `--mode` elige inicial o incremental según el estado; también recupera una publicación interrumpida. `initial` rechaza reiniciar una cadena existente e `incremental` rechaza arrancar sin lote anterior. No se ofrece un corte pasado arbitrario porque las dimensiones actuales no constituyen un snapshot de ese instante.

Para releer y validar un lote existente, copiar su id de la salida JSON:

```sh
docker compose --profile etl run --rm extractor validate lote_20261205T120000.123456Z
```

Ese id es solo un ejemplo. `validate` no escribe estado ni crea lotes; el ETL puede reprocesar los mismos archivos inmutables. Cada `run` devuelve un JSON con id, filas por entidad y segundos de ejecución, espera de bloqueos, pausa de origen, recuperación/validación de la cadena, validación del lote nuevo y publicación/checkpoint. En una recuperación solo se informan sus métricas efectivamente medidas. Los errores de base informan SQLSTATE sin imprimir DSN, credenciales ni filas.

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

Verificación del 5 de diciembre de 2026: pasaron la suite de origen, `go test ./...`, `go vet ./...` y las ocho suites de integración de la Etapa 1. En esta rama el wrapper completo terminó con salida 0 y limpió su proyecto en 273,0 segundos, incluida la recompilación de servicios y verificadores. Entorno: Go 1.27.0 en Windows, PostgreSQL 17.11, Docker Compose 5.6.1 y 5,79 GiB disponibles para Docker. Ese tiempo es de verificación, no una medición de rendimiento OLAP.

La suite de extracción levanta **otra base efímera**, ejecuta primero toda la suite de origen y después las pruebas Python con conexiones ETL reales. No necesita los componentes pendientes de los compañeros:

```sh
docker compose -p medicitas-extract-check -f tests/extract/docker-compose.yml up -d --force-recreate postgres
docker compose -p medicitas-extract-check -f tests/extract/docker-compose.yml run --build --rm test
```

`tests/extract/test_extract.py` comprueba histórico, vacío, nuevas/modificadas, reprogramación, rollback, empates entre fragmentos y en ambos límites, COMMIT tardío de inserción/actualización y de Tenancy, escritura bloqueada que entra al siguiente lote, límites de espera/pausa, SIGKILL durante escritura/antes de publicación/después de rename/después de fsync, recuperación inicial e incremental, concurrencia, relectura inmutable, modos incorrectos, corrupción y cadenas rotas. Verifica además privacidad, permisos efectivos tras la función de bloqueo, dimensiones completas y lectura real por PySpark de los cuatro esquemas, microsegundos UTC y nulos. Los cambios administrativos de timestamps y corrupción de archivos existen únicamente en estas pruebas sobre datos sintéticos aislados.

Prueba de la imagen de producción y su volumen, contra esa misma base efímera, desde una corrida nueva del proyecto de pruebas:

```sh
docker compose -p medicitas-extract-check -f tests/extract/docker-compose.yml --profile smoke run --build --no-deps --rm runtime run --mode initial
docker compose -p medicitas-extract-check -f tests/extract/docker-compose.yml --profile smoke run --no-deps --rm runtime run --mode incremental
docker compose -p medicitas-extract-check -f tests/extract/docker-compose.yml --profile smoke run --no-deps --rm runtime validate <id_devuelto>
docker compose -p medicitas-extract-check -f tests/extract/docker-compose.yml --profile smoke down --volumes
```

El último comando elimina **solo** recursos del proyecto `medicitas-extract-check`, incluido su volumen de humo; nunca debe sustituirse por un `down --volumes` del entorno de trabajo. Para repetir desde cero, cerrar ese proyecto antes de volver a crear PostgreSQL. La suite normal usa directorios temporales y no reutiliza ese volumen.

Medición final de la suite del 5 de diciembre de 2026: **18 pruebas pasaron en 26,9 s**, además de la suite previa de origen. Se usaron fragmentos deliberadamente pequeños de 3 filas para probar empates entre archivos. Ambas extracciones incluyeron las fotos de 3 clínicas, 9 profesionales y 16 servicios:

| Lote | Citas | Total | Espera de bloqueos | Pausa de origen | Validar cadena previa | Validar lote nuevo | Publicar/checkpoint |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Inicial | 39 | 271 ms | 2,8 ms | 34,4 ms | <0,1 ms | 200,9 ms | 20,9 ms |
| Incremental vacío | 0 | 261 ms | 2,4 ms | 20,3 ms | 200,6 ms | 15,2 ms | 12,0 ms |

Son muestras locales, no percentiles ni una garantía de capacidad. En estas corridas domina la lectura/validación de Parquet: del lote nuevo en el inicial y de la cadena previa en el incremental vacío. Las métricas de espera y pausa se superponen parcialmente y no deben sumarse como fases independientes. La medición de volumen y cualquier optimización deberán repetirse con el generador del bloque posterior.

## Límites y continuidad

- El último commit anterior a la incorporación de contratos OLAP en la historia revisada es `a25cbe3c625df178ddc383884778700f63002539`. Es una referencia candidata de la Etapa 1; sin evidencia de la entrega oficial no se crea un tag de entrega.
- No se ha recibido el entorno base del docente. Es necesario para la integración posterior de Spark, Hive, Thrift Server y Superset, no para estas pruebas de PostgreSQL 17.
- La orquestación está descrita en [05-airflow.md](05-airflow.md). El generador de volumen y la integración final de componentes corresponden al bloque posterior de Isaac.
- Andrés mantiene ETL/warehouse; Alina mantiene SCD2/indicadores/Superset. Una interfaz mínima pendiente de sus implementaciones debe identificarse como tal y no usarse para afirmar un recorrido real exitoso.

Referencias técnicas: [orden de triggers de PostgreSQL 17](https://www.postgresql.org/docs/17/sql-createtrigger.html), [permisos por columna](https://www.postgresql.org/docs/17/sql-grant.html), [políticas RLS](https://www.postgresql.org/docs/17/ddl-rowsecurity.html), [LOCK y snapshots](https://www.postgresql.org/docs/17/sql-lock.html), [cursores de Psycopg](https://www.psycopg.org/psycopg3/docs/advanced/cursors.html) y [Parquet en Arrow 17](https://arrow.apache.org/docs/17.0/python/parquet.html).
