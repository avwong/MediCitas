# Orquestación de lotes con Airflow

Componente de E2-6: coordinación del pipeline OLAP y pruebas reales de Airflow. El DAG lanza la extracción ([05-origen-extraccion.md](05-origen-extraccion.md)) y los tres jobs del ETL (`transform`, `validate`, `load`), descritos en [08-etl-warehouse.md](08-etl-warehouse.md). El SCD2 es una función que usa `transform`, no una tarea del DAG.

## DAG y servicios

`medicitas_olap` define `extract → transform → validate → load`. Cada tarea depende del éxito de la anterior; no hay tareas vacías ni un finalizador con `all_done` que oculte fallos. Usa `max_active_runs=1`, una tarea activa, dos reintentos para errores operativos y espera configurable. Los parámetros inválidos y una integración ausente fallan inmediatamente, porque repetir no los resuelve.

Se fija `apache/airflow:3.4.0-python3.11`, con `LocalExecutor`, API/UI, scheduler, procesador de DAG y PostgreSQL 17 dedicado a metadatos. El extractor corre en `/opt/extractor`, un entorno virtual con sus versiones originales; las dependencias de Airflow no cambian Psycopg/Arrow del bloque anterior. Los jobs del ETL (PySpark 3.5.3 con Java 21, Spark en modo local) se instalan en la misma imagen, en el entorno virtual `/opt/spark-jobs`. No se concede acceso al socket Docker. El entorno base del docente no se suministró; las versiones usadas están en [00-arquitectura-y-entrega.md](00-arquitectura-y-entrega.md).

El Compose principal incluye `docker-compose.airflow.yml`; todos sus servicios llevan el perfil `airflow`. Comparten `olap_data` en `/data` con el extractor y ejecutan con UID 10001. Metadatos, logs, selección por ejecución y autenticación usan volúmenes propios. Ninguna base publica puertos; la UI solo escucha en `127.0.0.1:8082`. La autenticación SimpleAuthManager se usa para este entorno académico local; la cuenta `airflow` obtiene su contraseña del entorno y no se habilita acceso anónimo.

## Arranque y operación

La preparación actual de `.env.example` activa `COMPOSE_PROFILES=airflow`: `docker compose up --build -d` ya incorpora estos servicios. Los comandos específicos siguientes también sirven si se conserva una configuración anterior. Ver [arranque y persistencia](07-entorno-reproducible.md).

Agregar a la configuración local las variables nuevas de `.env.example`, sustituyendo los valores de desarrollo de `MEDICITAS_AIRFLOW_DB_PASSWORD`, `MEDICITAS_AIRFLOW_ADMIN_PASSWORD` y `MEDICITAS_AIRFLOW_JWT_SECRET`. No versionar ese archivo local. El inicializador genera el archivo de autenticación con permisos 0600 y ejecuta las migraciones de metadatos sin borrar volúmenes.

```sh
docker compose --profile airflow build airflow-init
docker compose --profile airflow up -d airflow-api airflow-scheduler airflow-dag-processor
docker compose --profile airflow ps
```

Abrir `http://localhost:8082`, iniciar sesión como `airflow` y habilitar `medicitas_olap`. Nace pausado para que la primera extracción la decida quien opera la pila. `MEDICITAS_SCHEDULE` vale `0 * * * *` (cada hora UTC); `None` desactiva la programación. `catchup=False` evita crear automáticamente ejecuciones antiguas. Los valores se leen del entorno al parsear: después de cambiarlos, recrear los servicios Airflow.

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

## Reintentos y selección de lotes

El código del DAG solo define parámetros y dependencias. La coordinación vive en `airflow/medicitas_pipeline/`; no abre bases, extrae datos ni carga Arrow al importar el DAG. XCom lleva una referencia pequeña con `run_key`, ruta de selección y SHA-256. Las listas de lotes, manifiestos y métricas viven en el volumen `airflow_runs`, bajo `/opt/airflow/pipeline_runs/<sha256(dag_id + salto de línea + run_id)>/`.

Antes de extraer se persiste `intent.json` con el selector y el último lote visible. Después se guarda `selection.json` mediante escritura temporal, `fsync` y renombrado. Si el proceso muere después de publicar el crudo y antes de guardar la selección, el reintento adopta el primer lote posterior a la intención. Si ya hay selección, la reutiliza; no crea otro lote por haber perdido el XCom. Un cambio de parámetros en el mismo run se rechaza. La recuperación interna de Parquet/checkpoint sigue siendo responsabilidad del extractor ya probado.

El modo automático reenvía **toda la cadena** hasta el lote elegido, y el ETL omite los lotes que `ctl_lote` ya registra como `COMPLETADO` ([08-etl-warehouse.md](08-etl-warehouse.md)). Es deliberado: sería incorrecto inferir “aplicado” del checkpoint de extracción o de un XCom. Así, un fallo de transformación o carga no abandona el lote anterior, y repetir un lote no cambia el resultado porque el ETL es idempotente por versión, como exige el contrato.

Al limpiar/reintentar tareas de una ejecución, conservar sus parámetros y archivos de selección. Para otro conjunto de lotes, crear un run nuevo. No marcar tareas manualmente como exitosas para sortear una integración faltante. Un trabajo externo puede haber confirmado una publicación antes de perderse su respuesta: su reintento tiene que reconocer esa publicación de forma idempotente.

## Conexión con los jobs del ETL

`MEDICITAS_TRANSFORM_COMMAND`, `MEDICITAS_VALIDATE_COMMAND` y `MEDICITAS_LOAD_COMMAND` (en `.env.example`) apuntan a `python -m medicitas_etl transform|validate|load`, que corren en la misma imagen de Airflow. Un reintento de `load` reconoce una publicación ya confirmada. Si una variable queda vacía, la etapa falla con `PendingIntegration`, las siguientes quedan `upstream_failed` y el DAG queda `failed`, aunque `extract` haya producido un lote válido; las pruebas aisladas de esta guía usan ese caso para comprobar la propagación del fallo.

El enlace es por línea de comandos. Cada variable acepta un arreglo JSON de argumentos fijos; nunca un comando enviado desde los parámetros del DAG. El adaptador añade:

```text
<comando configurado> --selection <ruta/selection.json> --result <ruta/reporte-unico.json>
```

No se usa shell. El job recibe selección ordenada y referencias a manifiestos; las rutas intermedias y la lógica de negocio pertenecen al ETL. Los jobs están instalados en la imagen de Airflow (`/opt/spark-jobs`) y corren como procesos locales del scheduler. El adaptador no escribe tablas analíticas. Un timeout termina el grupo del proceso local, incluidos sus descendientes. Con un clúster remoto, matar el proceso local no cancelaría el trabajo remoto: su cliente tendría que cancelarlo o reconciliarlo al reintentar.

`MEDICITAS_RETRY_SECONDS` vale 30, `MEDICITAS_JOB_TIMEOUT_SECONDS` 1800 y `MEDICITAS_TASK_TIMEOUT_SECONDS` 2100. El timeout del extractor es 180 segundos; conserva el límite de transacción de origen del bloque anterior. Aumentar límites exige medir el volumen y revisar la pausa del OLTP; no cambia la garantía de idempotencia requerida al publicador.

Un job debe salir con código 0 y entregar un JSON con `status="COMPLETE"`, `stage` (`transform`, `validate` o `load`), el `selection_sha256` de la selección recibida y cantidades enteras no negativas:

| Etapa | Cantidades exigidas | Evidencia adicional |
| --- | --- | --- |
| transform | `rows_read`, `rows_valid`, `rows_rejected` | Deben describir la transformación real; no se calculan en Airflow. |
| validate | `rows_valid`, `rows_rejected` | Deben proceder de las verificaciones reales del resultado. |
| load | `rows_applied` | `publication_id` identifica la publicación efectivamente confirmada. |

El adaptador conserva el reporte como `<stage>.json`; un reintento solicita un nombre nuevo para no aceptar un archivo residual como resultado de otra invocación. Un código no cero, reporte ausente, selección incorrecta o métricas faltantes produce un fallo. El reporte por sí solo no prueba atomicidad del publicador: esa garantía y su recuperación se comprueban sobre la pila real con `scripts/verify-warehouse.ps1` (CA4, [08-etl-warehouse.md](08-etl-warehouse.md)).

## Métricas y estados

Cada intento escribe `<stage>-attempt-<n>.json` y una línea `medicitas_metrics` en el log, con tiempo inicial, duración, etapa, intento, resultado del trabajo y cantidades disponibles. `rows_read` cuenta citas en la selección, incluidas relecturas; las dimensiones completas y las métricas de extracción están en `selection.json`. Los contadores de validación/rechazo/aplicación permanecen `null` cuando no se ejecutó el componente; no se usan ceros ficticios.

`work_status` describe el trabajo dentro del proceso. El estado final de la tarea y del DAG, sus reintentos y los pasos `upstream_failed` se consultan en los metadatos/UI de Airflow. Una caída abrupta puede dejar un intento sin archivo de métricas: el scheduler sigue registrando su estado. Los logs no incluyen credenciales ni datos de pacientes, y los jobs del ETL siguen la misma regla.

## Pruebas aisladas

Desde la raíz, con Docker Compose 2.24.4 o superior (usa `!reset`/`!override`):

```sh
docker compose --env-file .env.example --profile airflow build airflow-init
docker compose --env-file .env.example -p medicitas-airflow-check -f tests/airflow/docker-compose.yml --profile airflow up -d airflow-api airflow-scheduler airflow-dag-processor
docker compose --env-file .env.example -p medicitas-airflow-check -f tests/airflow/docker-compose.yml --profile airflow run --no-deps --rm test
docker compose --env-file .env.example -p medicitas-airflow-check -f tests/airflow/docker-compose.yml --profile airflow down --volumes
```

Se reutiliza la imagen/configuración de los servicios reales. El origen y los metadatos son PostgreSQL efímeros, sin puertos; los volúmenes pertenecen únicamente a `medicitas-airflow-check`. El último comando elimina **solo ese proyecto de pruebas**. Para repetir la suite, cerrar primero ese proyecto y empezar de cero; la inicialización del origen aplica migraciones sobre una base vacía.

Las pruebas usan API autenticada, scheduler y LocalExecutor reales. Verifican estructura/importación, selectores, disparo manual, reproceso sin cambios del crudo, fallos, bloqueo de dependencias, reintento al competir con el candado real del extractor, una ejecución activa y otra en cola, selección recuperable y programación periódica. Un segundo DAG exclusivamente de pruebas usa el mismo constructor con intervalo corto; no se incluye en la imagen entregada. No se reemplazan tareas por mocks. Esta suite deja vacíos los comandos del ETL: prueba la coordinación por sí sola, y el recorrido con los jobs reales se prueba sobre la pila completa ([08-etl-warehouse.md](08-etl-warehouse.md)).

Verificación del 5 de diciembre de 2026: **12 pruebas aprobadas en 66,0 segundos**, además de la suite previa de origen/permisos. La carga manual extrajo las 39 citas históricas y sus dimensiones; reprocesar por lote/periodo conservó byte a byte los archivos crudos y el checkpoint. La prueba de reintento observó `up_for_retry`, liberó el candado y verificó el intento posterior exitoso de extracción; una segunda ejecución permaneció en cola. También se verificó que un proceso externo con salida 0 pero sin reporte no se acepte, que un timeout termine sus descendientes locales y que una interrupción registre el fallo sin atribuir métricas de publicación.

| Ejecución real | Duración del DAG | Estados finales |
| --- | --- | --- |
| Manual inicial | 8,14 s | extract=`success`, transform=`failed`, validate/load=`upstream_failed` |
| Reproceso de un lote | 3,94 s | Los mismos estados, sin extracción adicional |
| Reproceso por periodo | 3,99 s | Los mismos estados, sin extracción adicional |
| Contención y reintento | 16,23 s | Extracción recuperada; luego `transform` falla porque la suite no configura los jobs |
| Programada | 6,10 s | Extracción real; luego `transform` falla porque la suite no configura los jobs |

Son mediciones del entorno local de pruebas, con dos reintentos y demora de 10 segundos en esa suite. No son tiempos de transformación ni carga: esos están en [08-etl-warehouse.md](08-etl-warehouse.md) y [10-optimizacion.md](10-optimizacion.md).

La regresión `scripts/verify-p1-isolated.ps1` también terminó con salida 0 en 263,3 segundos: `go test ./...`, `go vet ./...` y las ocho suites de integración de Etapa 1. Se validó Compose con los perfiles normales y Airflow/ETL/pruebas; Airflow no se inicia cuando su perfil está desactivado. Los proyectos de prueba se retiraron sin tocar los volúmenes del entorno de trabajo.

Referencias: [API pública de DAG/Task SDK](https://airflow.apache.org/docs/task-sdk/stable/api.html), [parámetros](https://airflow.apache.org/docs/apache-airflow/3.4.0/core-concepts/params.html), [Compose e imágenes](https://airflow.apache.org/docs/apache-airflow/stable/howto/docker-compose/index.html) y [autenticación local](https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/auth-manager/simple/index.html).
