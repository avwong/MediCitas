# Entorno reproducible

Cómo se prepara, levanta, reinicia y verifica la pila de la Etapa 2, y la evidencia de arranque, persistencia y volumen. Las versiones, puertos y recursos medidos de la pila completa están en [00-arquitectura-y-entrega.md](00-arquitectura-y-entrega.md).

## Alcance

`docker-compose.olap.yml` reúne por `include` la composición principal (OLTP, extractor y Airflow), `docker-compose.warehouse.yml` (Hive Metastore, Spark Thrift Server e inicialización del warehouse) y `docker-compose.superset.yml`. `.env.example` la activa con `COMPOSE_FILE=docker-compose.olap.yml` y `COMPOSE_PROFILES=airflow`, junto con los tres comandos del ETL que lanza el DAG. El entorno base del docente no se suministró; las versiones se fijaron en el repositorio.

## Preparación y arranque

Docker con Compose que admita `include`; las pruebas usaron Compose 5.6.1. Para una instalación nueva, copiar `.env.example` a `.env` y sustituir las contraseñas de desarrollo y la clave JWT. En una instalación existente, incorporar las variables faltantes conservando sus contraseñas; no sustituir el archivo. Mantener letras, dígitos, guion y guion bajo en las contraseñas usadas en URLs de migración.

Con la preparación terminada:

```sh
docker compose up --build -d
docker compose ps --all
```

La inicialización crea bases/roles, aplica migraciones, configura permisos ETL, carga las semillas, migra los metadatos de Airflow, crea el catálogo del warehouse (`warehouse-init`) e importa el dashboard y los roles de Superset (`superset-init`). Los servicios esperan las condiciones de salud o terminación correcta de sus dependencias. El DAG nace pausado: no es necesario extraer al arrancar. El extractor también se puede ejecutar a mano con su perfil `etl`.

La tabla de servicios, versiones y puertos está en [00-arquitectura-y-entrega.md](00-arquitectura-y-entrega.md#arranque). El extractor usa Python 3.11, Psycopg 3.2.3 y PyArrow 17.0.0; el ETL, PySpark 3.5.3.

## Datos durables y reinicio

| Volumen Compose | Contenido / montaje |
| --- | --- |
| `postgres_data` | Bases OLTP, migraciones y datos |
| `keycloak_data` | Base local de identidad; importación del realm desde el bind existente |
| `olap_data` | `/data/raw`, `/data/state`, `/data/staging` y `/data/warehouse`; mismo `/data` para extractor, Airflow (jobs del ETL) y Spark Thrift Server |
| `airflow_metadata` | DAG runs, tareas y XCom |
| `airflow_runs` | Selecciones y métricas en `/opt/airflow/pipeline_runs` |
| `airflow_logs` / `airflow_auth` | Logs / archivo de autenticación generado |
| `hive_metastore_db` | Metadatos del catálogo Hive (PostgreSQL del metastore) |
| `superset_db_data` | Metadatos de Superset: dashboard, datasets, roles y RLS |

Redis es una caché reconstruible. Los archivos de configuración del agente no se montan en el runtime. No se publican puertos de bases ni se monta el socket Docker en Airflow.

```sh
docker compose restart
# O recrear contenedores conservando todos los volúmenes:
docker compose down
docker compose up --build -d
```

No usar `down -v` para actualizar el proyecto. Para un origen anterior a la migración 0010, seguir [la actualización sin pérdida de datos](05-origen-extraccion.md). Los permisos ETL se reaplican en el arranque; el checkpoint de extracción no significa que el warehouse haya aplicado un lote.

El volumen de Keycloak persiste la identidad entre reinicios. Si un contenedor antiguo guardaba identidades modificadas únicamente en su capa interna, respaldarlas/exportarlas antes de recrearlo: añadir un volumen no migra automáticamente ese estado anterior. El importador no sobreescribe un realm ya existente.

## Operación y pruebas

```sh
docker compose --profile etl run --build --rm extractor run --mode initial
docker compose --profile etl run --rm extractor run --mode incremental
```

La carga inicial se usa una vez en un volumen nuevo. Un reintento con modo automático recupera publicaciones pendientes sin duplicarlas. Ver [origen y recuperación](05-origen-extraccion.md) y [DAG, disparos manuales y reprocesamiento](06-airflow.md) para las selecciones por lote/periodo, resultados y fallos esperados.

En PowerShell 7, desde la raíz:

```powershell
./scripts/verify-olap-isolated.ps1
./scripts/verify-p1-isolated.ps1
```

El primer script resuelve la composición principal con `.env.example`, asigna un proyecto aleatorio, elimina nombres/puertos fijos y usa imágenes/volúmenes propios. Ejecuta el arranque completo, comprueba estados y healthchecks, extrae las 39 citas semilla, cambia una por una transición válida y verifica un incremental de una fila y otro vacío. Ejecuta el DAG real, comprueba la propagación de la dependencia ausente, baja sin borrar volúmenes, recrea y compara hashes de crudo/checkpoint/selecciones/autenticación y estados guardados en Airflow. Termina releyendo todos los lotes. La limpieza final borra únicamente sus recursos aleatorios.

El segundo script ejecuta Go y las ocho suites de Etapa 1; mantiene el perfil de pruebas separado del arranque de Airflow. Los comandos específicos de origen/extracción y las doce pruebas del scheduler siguen en sus respectivas guías. El [generador de rendimiento](../../datos/rendimiento/README.md) tiene su propio Compose y prueba de cinco casos; no carga datos masivos en las semillas del proyecto.

## Evidencia

### Origen, extracción y Airflow

Ejecución del 2026-12-05 sobre Windows, Ryzen 5 5600X y 16 GiB de RAM física; Docker Engine 29.9.2 con 4 vCPU y 5,79 GiB disponibles. Una muestra `docker stats --no-stream` de los doce servicios disponibles ya iniciados sumó aproximadamente 1,10 GiB; no es memoria máxima ni incluye builds, extracción, warehouse ni Superset (el consumo de la pila completa está en [00-arquitectura-y-entrega.md](00-arquitectura-y-entrega.md#recursos-medidos)). Había otros servicios locales activos, que no se detuvieron.

| Comprobación | Resultado ejecutado |
| --- | --- |
| Generador, `--rows 1000 --seed 2026` y prueba documentada | 5 casos aprobados; 1000 filas, 3 clínicas, 12 meses, 5 estados. Carga 0,923 s; pruebas 0,588 s. Huella del `--dry-run` igual a la carga. |
| Generación de volumen, parámetros predeterminados | 100000 filas, 3 clínicas, 36 profesionales, 9 servicios; carga 43,398 s. |
| Extracción histórica de ese volumen | 100000 citas; 28,893 s en total, pausa de escrituras 0,891 s y validación 27,940 s. |
| Incremental posterior sin cambios | 0 citas; 21,939 s, incluidos 21,864 s de revalidación del historial. |
| Crudo generado | 20 archivos Parquet entre los dos lotes, 5710480 bytes; no se versionan. |
| Instalación y persistencia | Arranque limpio y recreación aprobados en 292,238 s, incluido build: 39 citas iniciales, incremental de 1 y luego 0; 28 archivos preservados, estados del DAG en PostgreSQL y realm nuevo de Keycloak conservados. |
| Extracción, recuperación y seguridad | Suite SQL de origen y 18 pruebas reales aprobadas en 42,941 s: concurrencia, interrupciones/recuperación, checkpoints, privacidad y lectura PySpark. |
| Scheduler | 12 pruebas aprobadas en 74,159 s; ejecución manual/programada, reintentos, concurrencia, recuperación y reproceso sin alterar crudo/checkpoint. Sin comandos del ETL configurados en la suite, las tareas posteriores quedan bloqueadas, como se espera. |
| Regresión Etapa 1 | `verify-p1-isolated.ps1`: Go tests/vet, Compose y las 8 suites aprobadas en 289,694 s; API, Agenda, citas/carrera de reserva, fugas entre tenants, privilegios, RLS, auditoría inmutable y entrega del relay. |

La medición de volumen coincidió con una compilación de la pila: es evidencia de funcionamiento y tamaño, no una comparación controlada ni el experimento E2-12. Se eligieron 100000 citas para recorrer doce meses y múltiples partes Parquet sin exigir millones ni llenar el entorno de trabajo. La revalidación conservadora de toda la cadena explica el costo del incremental vacío; antes de aumentar sustancialmente el volumen, medirlo contra los límites de tiempo de origen y de Airflow descritos en las guías anteriores.

Huellas de negocio para reproducir con los mismos parámetros y código:

- 1000 filas: `e8cfe5d7da359dd24d0174720f9a19b073bb00eb4bdb2216c0fc8e78cec273f2`.
- 100000 filas: `211b22c9183a45f2d18d146a7db4ad0f115674752b9cc0389f10e07cefdcb1e7`.

Estas comprobaciones cubren E2-1, E2-2, E2-3, E2-4 (extracción), E2-6, E2-10 (permisos ETL) y E2-11 (arranque), y los datos de rendimiento. Los casos de extracción y scheduler se detallan en sus guías.

### Pila completa

Con la pila completa, el DAG corrió de punta a punta y `scripts/verify-warehouse.ps1` aprobó CA1, CA2 y CA4 (8 de 8 comprobaciones, 6 de diciembre de 2026); el detalle está en [08-etl-warehouse.md](08-etl-warehouse.md) y el resumen de todas las pruebas en [11-trazabilidad-etapa2.md](11-trazabilidad-etapa2.md#4-resultados-obtenidos).

## Comprobación de la configuración

```powershell
./scripts/check-olap-integration.ps1
# Para comprobar la configuración local:
./scripts/check-olap-integration.ps1 -EnvFile .env
```

Este chequeo solo resuelve Compose: no inicia, recrea ni borra servicios o volúmenes. Devuelve **0** si la composición completa y los tres comandos del ETL están configurados, **2** si falta algún archivo o comando y **1** si la configuración es inválida. Un código 0 no acredita una ejecución: el recorrido real se prueba con `scripts/verify-warehouse.ps1` ([08-etl-warehouse.md](08-etl-warehouse.md)).

Los componentes comparten los mismos recursos Compose (`olap_data`, red `medicitas-analitica`); una segunda definición incompatible se rechaza al resolver. Para trabajar solo con el OLTP, comentar `COMPOSE_FILE` y vaciar `COMPOSE_PROFILES` en el `.env` local; no borrar volúmenes.
