# Orquestación de lotes con Airflow

Componente de Isaac para E2-6. La rama incorpora coordinación y pruebas reales de Airflow; la transformación, validación de negocio y publicación del warehouse siguen pendientes de los jobs de Andrés. El SCD2 de Alina es una función de transformación, no un ejecutable de pipeline: no se lo invoca como si implementara la carga completa.

## DAG y servicios

`medicitas_olap` define `extract → transform → validate → load`. Cada tarea depende del éxito de la anterior; no hay tareas vacías ni un finalizador con `all_done` que oculte fallos. Usa `max_active_runs=1`, una tarea activa, dos reintentos para errores operativos y espera configurable. Los parámetros inválidos y una integración ausente fallan inmediatamente, porque repetir no los resuelve.

Se fija `apache/airflow:3.4.0-python3.11`, con `LocalExecutor`, API/UI, scheduler, procesador de DAG y PostgreSQL 17 dedicado a metadatos. El extractor corre en `/opt/extractor`, un entorno virtual con sus versiones originales; las dependencias de Airflow no cambian Psycopg/Arrow del bloque anterior. No se instala Spark ni se concede acceso al socket Docker para simular jobs inexistentes. Las versiones se deberán contrastar con el entorno del docente cuando se reciba.

El Compose principal incluye `docker-compose.airflow.yml`; todos sus servicios llevan el perfil `airflow`. Comparten `olap_data` en `/data` con el extractor y ejecutan con UID 10001. Metadatos, logs, selección por ejecución y autenticación usan volúmenes propios. Ninguna base publica puertos; la UI solo escucha en `127.0.0.1:8082`. La autenticación SimpleAuthManager se usa para este entorno académico local; la cuenta `airflow` obtiene su contraseña del entorno y no se habilita acceso anónimo.

## Arranque y operación

La preparación actual de `.env.example` activa `COMPOSE_PROFILES=airflow`: `docker compose up --build -d` ya incorpora estos servicios. Los comandos específicos siguientes también sirven si se conserva una configuración anterior. Ver [arranque, persistencia e integración pendiente](06-entorno-reproducible.md).

Agregar a la configuración local las variables nuevas de `.env.example`, sustituyendo los valores de desarrollo de `MEDICITAS_AIRFLOW_DB_PASSWORD`, `MEDICITAS_AIRFLOW_ADMIN_PASSWORD` y `MEDICITAS_AIRFLOW_JWT_SECRET`. No versionar ese archivo local. El inicializador genera el archivo de autenticación con permisos 0600 y ejecuta las migraciones de metadatos sin borrar volúmenes.

```sh
docker compose --profile airflow build airflow-init
docker compose --profile airflow up -d airflow-api airflow-scheduler airflow-dag-processor
docker compose --profile airflow ps
```

Abrir `http://localhost:8082`, iniciar sesión como `airflow` y habilitar `medicitas_olap`. Nace pausado para no llenar el origen de extracciones cuando todavía falta integrar Spark. `MEDICITAS_SCHEDULE` vale `0 * * * *` (cada hora UTC); `None` desactiva la programación. `catchup=False` evita crear automáticamente ejecuciones antiguas. Los valores se leen del entorno al parsear: después de cambiarlos, recrear los servicios Airflow.

La pantalla de ejecución manual valida el objeto `selector`. También se puede disparar por CLI desde el scheduler (estos ejemplos de comillas usan shell POSIX):

```sh
docker compose --profile airflow exec airflow-scheduler airflow dags trigger medicitas_olap --conf '{"selector":{"mode":"auto"}}'
docker compose --profile airflow exec airflow-scheduler airflow dags trigger medicitas_olap --conf '{"selector":{"mode":"batch","batch_id":"lote_20261205T120000.123456Z"}}'
docker compose --profile airflow exec airflow-scheduler airflow dags trigger medicitas_olap --conf '{"selector":{"mode":"period","from":"2026-12-01T00:00:00Z","to":"2026-12-03T00:00:00Z"}}'
```

Usar ids que realmente existan. En PowerShell se puede utilizar la pantalla manual para evitar diferencias de escape de argumentos nativos. Consultar las ejecuciones y tareas en la UI o mediante `airflow dags list-runs medicitas_olap` y `airflow tasks states-for-dag-run medicitas_olap <run_id>` dentro del scheduler. Para detener solo estos servicios, ejecutar `docker compose --profile airflow stop airflow-api airflow-scheduler airflow-dag-processor`; los volúmenes se conservan.

| Selector | Trabajo de extracción |
| --- | --- |
| `{"mode":"auto"}` | Extrae o recupera el siguiente lote y selecciona la cadena completa hasta ese lote. |
| `{"mode":"batch","batch_id":"…"}` | Valida y selecciona un lote existente; no modifica el checkpoint ni vuelve a consultar el OLTP. |
| `{"mode":"period","from":"…Z","to":"…Z"}` | Selecciona los lotes existentes cuyo corte cumple `from < window_to <= to`, ordenados por corte. |

El periodo es de **cortes de extracción**, no una reconstrucción del estado histórico del OLTP ni un filtro por fecha de atención. Si no hay lotes completos en la selección, la tarea falla. Para reconstruir un warehouse vacío se debe aportar la cadena desde el inicial; reprocesar un lote aislado presupone las dimensiones/estado previo que requiera el ETL real. No se editan DAGs para cambiar lotes o periodos.

## Reintentos y lotes pendientes

El código del DAG solo define parámetros y dependencias. La coordinación vive en `airflow/medicitas_pipeline/`; no abre bases, extrae datos ni carga Arrow al importar el DAG. XCom lleva una referencia pequeña con `run_key`, ruta de selección y SHA-256. Las listas de lotes, manifiestos y métricas viven en el volumen `airflow_runs`, bajo `/opt/airflow/pipeline_runs/<sha256(dag_id + salto de línea + run_id)>/`.

Antes de extraer se persiste `intent.json` con el selector y el último lote visible. Después se guarda `selection.json` mediante escritura temporal, `fsync` y renombrado. Si el proceso muere después de publicar el crudo y antes de guardar la selección, el reintento adopta el primer lote posterior a la intención. Si ya hay selección, la reutiliza; no crea otro lote por haber perdido el XCom. Un cambio de parámetros en el mismo run se rechaza. La recuperación interna de Parquet/checkpoint sigue siendo responsabilidad del extractor ya probado.

El modo automático reenvía **toda la cadena** hasta el lote elegido. Es deliberado: todavía no existe una interfaz real del estado de aplicación de Andrés y sería incorrecto inferir “aplicado” del checkpoint de extracción o de un XCom. Así, un fallo de transformación/carga no abandona el lote anterior. El ETL deberá ser idempotente por versión, como exige el contrato. Este enfoque puede ser costoso con muchos lotes y deberá ajustarse cuando el publicador exponga un estado durable comprobable; no se inventa un checkpoint de warehouse en esta rama.

Al limpiar/reintentar tareas de una ejecución, conservar sus parámetros y archivos de selección. Para otro conjunto de lotes, crear un run nuevo. No marcar tareas manualmente como exitosas para sortear una integración faltante. Un trabajo externo puede haber confirmado una publicación antes de perderse su respuesta: su reintento tiene que reconocer esa publicación de forma idempotente.

## Conexión mínima pendiente de los jobs

> **Ya conectado.** Los tres comandos apuntan a `python -m medicitas_etl transform|validate|load`, que corren en la misma imagen de Airflow ([07-etl-warehouse.md](07-etl-warehouse.md)). El estado durable de aplicación que esta sección dejaba pendiente es `ctl_lote`: en modo automático, `transform` omite los lotes ya `COMPLETADO`, y un reintento de `load` reconoce una publicación ya confirmada. El texto siguiente describe la interfaz, que no cambió.

`MEDICITAS_TRANSFORM_COMMAND`, `MEDICITAS_VALIDATE_COMMAND` y `MEDICITAS_LOAD_COMMAND` están vacíos. Por ello `transform` falla con `PendingIntegration`, `validate` y `load` quedan `upstream_failed` y el DAG queda `failed`, incluso si `extract` produjo un lote válido. Eso es evidencia de propagación del fallo, **no** de una ejecución completa ETL.

Se ofrece un enlace CLI mínimo, pendiente de adaptar a las interfaces reales cuando Andrés entregue sus jobs. Cada variable acepta un arreglo JSON de argumentos fijos; nunca un comando enviado desde los parámetros del DAG. El adaptador añade:

```text
<comando configurado> --selection <ruta/selection.json> --result <ruta/reporte-unico.json>
```

No se usa shell. El job recibe selección ordenada y referencias a manifiestos; las rutas intermedias y la lógica de negocio pertenecen al ETL. Los jobs tendrán que estar instalados/montados en el entorno ejecutor o disponer de un cliente real hacia su servicio; configurar una ruta no instala Spark. El adaptador no convierte una función SCD2 en un publicador ni escribe tablas analíticas. Un timeout termina el grupo del proceso local, incluidos sus descendientes. Si el comando envía trabajos a un clúster remoto, su cliente deberá cancelar/reconciliar ese trabajo al reintentar; matar un proceso local no cancela automáticamente una ejecución remota.

`MEDICITAS_RETRY_SECONDS` vale 30, `MEDICITAS_JOB_TIMEOUT_SECONDS` 1800 y `MEDICITAS_TASK_TIMEOUT_SECONDS` 2100. El timeout del extractor es 180 segundos; conserva el límite de transacción de origen del bloque anterior. Aumentar límites exige medir el volumen y revisar la pausa del OLTP; no cambia la garantía de idempotencia requerida al publicador.

Un job debe salir con código 0 y entregar un JSON con `status="COMPLETE"`, `stage` (`transform`, `validate` o `load`), el `selection_sha256` de la selección recibida y cantidades enteras no negativas:

| Etapa | Cantidades exigidas | Evidencia adicional |
| --- | --- | --- |
| transform | `rows_read`, `rows_valid`, `rows_rejected` | Deben describir la transformación real; no se calculan en Airflow. |
| validate | `rows_valid`, `rows_rejected` | Deben proceder de las verificaciones reales del resultado. |
| load | `rows_applied` | `publication_id` identifica la publicación efectivamente confirmada. |

El adaptador conserva el reporte como `<stage>.json`; un reintento solicita un nombre nuevo para no aceptar un archivo residual como resultado de otra invocación. Un código no cero, reporte ausente, selección incorrecta o métricas faltantes produce un fallo. El reporte por sí solo no prueba atomicidad del publicador: esa garantía y su recuperación deberán comprobarse con su implementación real antes de declarar el pipeline integrado. No se toca el contrato compartido ni se añade un job falso en `spark/jobs/`.

## Métricas y estados

Cada intento escribe `<stage>-attempt-<n>.json` y una línea `medicitas_metrics` en el log, con tiempo inicial, duración, etapa, intento, resultado del trabajo y cantidades disponibles. `rows_read` cuenta citas en la selección, incluidas relecturas; las dimensiones completas y las métricas de extracción están en `selection.json`. Los contadores de validación/rechazo/aplicación permanecen `null` cuando no se ejecutó el componente; no se usan ceros ficticios.

`work_status` describe el trabajo dentro del proceso. El estado final de la tarea y del DAG, sus reintentos y los pasos `upstream_failed` se consultan en los metadatos/UI de Airflow. Una caída abrupta puede dejar un intento sin archivo de métricas: el scheduler sigue registrando su estado. Los logs no deben incluir credenciales ni datos de pacientes; los jobs conectados deberán mantener esa misma regla.

## Pruebas aisladas

Desde la raíz, con Docker Compose 2.24.4 o superior (usa `!reset`/`!override`):

```sh
docker compose --env-file .env.example --profile airflow build airflow-init
docker compose --env-file .env.example -p medicitas-airflow-check -f tests/airflow/docker-compose.yml --profile airflow up -d airflow-api airflow-scheduler airflow-dag-processor
docker compose --env-file .env.example -p medicitas-airflow-check -f tests/airflow/docker-compose.yml --profile airflow run --no-deps --rm test
docker compose --env-file .env.example -p medicitas-airflow-check -f tests/airflow/docker-compose.yml --profile airflow down --volumes
```

Se reutiliza la imagen/configuración de los servicios reales. El origen y los metadatos son PostgreSQL efímeros, sin puertos; los volúmenes pertenecen únicamente a `medicitas-airflow-check`. El último comando elimina **solo ese proyecto de pruebas**. Para repetir la suite, cerrar primero ese proyecto y empezar de cero; la inicialización del origen aplica migraciones sobre una base vacía.

Las pruebas usan API autenticada, scheduler y LocalExecutor reales. Verifican estructura/importación, selectores, disparo manual, reproceso sin cambios del crudo, fallos, bloqueo de dependencias, reintento al competir con el candado real del extractor, una ejecución activa y otra en cola, selección recuperable y programación periódica. Un segundo DAG exclusivamente de pruebas usa el mismo constructor con intervalo corto; no se incluye en la imagen entregada. No se reemplazan tareas por mocks ni se atribuye éxito al warehouse pendiente.

Verificación del 5 de diciembre de 2026: **12 pruebas aprobadas en 66,0 segundos**, además de la suite previa de origen/permisos. La carga manual extrajo las 39 citas históricas y sus dimensiones; reprocesar por lote/periodo conservó byte a byte los archivos crudos y el checkpoint. La prueba de reintento observó `up_for_retry`, liberó el candado y verificó el intento posterior exitoso de extracción; una segunda ejecución permaneció en cola. También se verificó que un proceso externo con salida 0 pero sin reporte no se acepte, que un timeout termine sus descendientes locales y que una interrupción registre el fallo sin atribuir métricas de publicación.

| Ejecución real | Duración del DAG | Estados finales |
| --- | --- | --- |
| Manual inicial | 8,14 s | extract=`success`, transform=`failed`, validate/load=`upstream_failed` |
| Reproceso de un lote | 3,94 s | Los mismos estados, sin extracción adicional |
| Reproceso por periodo | 3,99 s | Los mismos estados, sin extracción adicional |
| Contención y reintento | 16,23 s | Extracción recuperada; luego falla por integración pendiente |
| Programada | 6,10 s | Extracción real; luego falla por integración pendiente |

Son mediciones del entorno local de pruebas, con dos reintentos y demora de 10 segundos en esa suite. No son tiempos de transformación ni carga; esas métricas permanecen desconocidas hasta integrar los jobs reales.

La regresión `scripts/verify-p1-isolated.ps1` también terminó con salida 0 en 263,3 segundos: `go test ./...`, `go vet ./...` y las ocho suites de integración de Etapa 1. Se validó Compose con los perfiles normales y Airflow/ETL/pruebas; Airflow no se inicia cuando su perfil está desactivado. Los proyectos de prueba se retiraron sin tocar los volúmenes del entorno de trabajo.

Referencias: [API pública de DAG/Task SDK](https://airflow.apache.org/docs/task-sdk/stable/api.html), [parámetros](https://airflow.apache.org/docs/apache-airflow/3.4.0/core-concepts/params.html), [Compose e imágenes](https://airflow.apache.org/docs/apache-airflow/stable/howto/docker-compose/index.html) y [autenticación local](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/auth-manager/simple/index.html).
