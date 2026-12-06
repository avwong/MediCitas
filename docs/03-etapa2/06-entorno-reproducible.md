# Entorno reproducible y cierre de Isaac

> **Estado actual (6 de diciembre de 2026).** Esta guía se escribió antes de integrar el warehouse y Superset, y describe esa etapa. Ya están integrados: `.env.example` activa `COMPOSE_FILE=docker-compose.olap.yml` y los tres comandos del ETL, de modo que `docker compose up --build -d` levanta la pila completa. El DAG corre de punta a punta, y CA1, CA2 y CA4 sobre la pila real pasaron con `scripts/verify-warehouse.ps1` ([07-etl-warehouse.md](07-etl-warehouse.md)). Las versiones, puertos y recursos de la pila completa están en [00-arquitectura-y-entrega.md](00-arquitectura-y-entrega.md). Lo que sigue conserva la evidencia de Isaac de la parte que existía entonces.

## Alcance real

`docker-compose.yml` integra el origen, extractor y Airflow mediante `include`. El entorno del docente no fue suministrado; en la base integrada de esta rama tampoco existen `docker-compose.warehouse.yml`, `docker-compose.superset.yml` ni ejecutables completos para transformar, validar y publicar. Se conservan el SCD2 y las consultas de indicadores de Alina sin convertirlos en un ETL ficticio.

Por eso **CA1 integral, CA2 de extremo a extremo y E2-11 completo siguen pendientes**. Esta guía acredita el arranque y persistencia de la parte disponible, el origen/extractor/orquestador y el generador de Isaac. No acredita consultas a Hive, publicación de particiones ni un dashboard operativo.

## Preparación y arranque

Docker con Compose que admita `include`; las pruebas de esta rama usaron Compose 5.6.1. Para una instalación nueva, copiar `.env.example` a `.env` y sustituir las contraseñas de desarrollo y la clave JWT. En una instalación existente, incorporar las variables faltantes conservando sus contraseñas; no sustituir el archivo. Mantener letras, dígitos, guion y guion bajo en las contraseñas usadas en URLs de migración.

`COMPOSE_PROFILES=airflow` activa los servicios disponibles de Etapa 2. Con la preparación terminada:

```sh
docker compose up --build -d
docker compose ps --all
```

La inicialización crea bases/roles, aplica migraciones, configura permisos ETL, carga las semillas y migra los metadatos de Airflow. Los servicios esperan las condiciones de salud o terminación correcta de sus dependencias. El DAG nace pausado: no es necesario extraer al arrancar. Vaciar `COMPOSE_PROFILES` en el entorno local permite trabajar solo con el OLTP; el extractor se ejecuta explícitamente con su perfil `etl`.

| Componente disponible | Versión configurada | Acceso local |
| --- | --- | --- |
| PostgreSQL de OLTP y de Airflow | 17-alpine | Solo redes internas |
| Airflow | 3.4.0-python3.11, LocalExecutor | 127.0.0.1:8082, usuario `airflow` |
| Extractor | Python 3.11, Psycopg 3.2.3, PyArrow 17.0.0 | CLI interna |
| API / nginx | Go según `go.mod`, nginx 1.27-alpine | 127.0.0.1:8080 |
| Keycloak / Redis | 26.0 / 7-alpine | Keycloak 127.0.0.1:8081; Redis interno |

Los tags provienen del repositorio; no se atribuyen al docente. Las pruebas usan además PySpark 3.5.3 para leer el crudo, sin afirmar que sea la futura versión del warehouse. No cambiar unilateralmente las versiones de los componentes ajenos.

## Datos durables y reinicio

| Volumen Compose | Contenido / montaje |
| --- | --- |
| `postgres_data` | Bases OLTP, migraciones y datos |
| `keycloak_data` | Base local de identidad; importación del realm desde el bind existente |
| `olap_data` | `/data/raw`, `/data/state`; mismo `/data` para extractor y Airflow |
| `airflow_metadata` | DAG runs, tareas y XCom |
| `airflow_runs` | Selecciones y métricas en `/opt/airflow/pipeline_runs` |
| `airflow_logs` / `airflow_auth` | Logs / archivo de autenticación generado |

Redis es una caché reconstruible. Los archivos de configuración del agente no se montan en el runtime. No se publican puertos de bases ni se monta el socket Docker en Airflow.

```sh
docker compose restart
# O recrear contenedores conservando todos los volúmenes:
docker compose down
docker compose up --build -d
```

No usar `down -v` para actualizar el proyecto. Para un origen anterior a la migración 0010, seguir [la actualización sin pérdida de datos](04-origen-extraccion.md). Los permisos ETL se reaplican en el arranque; el checkpoint de extracción no significa que el warehouse haya aplicado un lote.

El volumen nuevo de Keycloak persiste instalaciones preparadas con esta rama. Si un contenedor antiguo guardaba identidades modificadas únicamente en su capa interna, respaldarlas/exportarlas antes de recrearlo: añadir un volumen no migra automáticamente ese estado anterior. El importador no sobreescribe un realm ya existente.

## Operación y pruebas

```sh
docker compose --profile etl run --build --rm extractor run --mode initial
docker compose --profile etl run --rm extractor run --mode incremental
```

La carga inicial se usa una vez en un volumen nuevo. Un reintento con modo automático recupera publicaciones pendientes sin duplicarlas. Ver [origen y recuperación](04-origen-extraccion.md) y [DAG, disparos manuales y reprocesamiento](05-airflow.md) para las selecciones por lote/periodo, resultados y fallos esperados.

En PowerShell 7, desde la raíz:

```powershell
./scripts/verify-olap-isolated.ps1
./scripts/verify-p1-isolated.ps1
```

El primer script resuelve la composición principal con `.env.example`, asigna un proyecto aleatorio, elimina nombres/puertos fijos y usa imágenes/volúmenes propios. Ejecuta el arranque completo, comprueba estados y healthchecks, extrae las 39 citas semilla, cambia una por una transición válida y verifica un incremental de una fila y otro vacío. Ejecuta el DAG real, comprueba la propagación de la dependencia ausente, baja sin borrar volúmenes, recrea y compara hashes de crudo/checkpoint/selecciones/autenticación y estados guardados en Airflow. Termina releyendo todos los lotes. La limpieza final borra únicamente sus recursos aleatorios.

El segundo script ejecuta Go y las ocho suites de Etapa 1; mantiene el perfil de pruebas separado del arranque de Airflow. Los comandos específicos de origen/extracción y las doce pruebas del scheduler siguen en sus respectivas guías. El [generador de rendimiento](../../datos/rendimiento/README.md) tiene su propio Compose y prueba de cinco casos; no carga datos masivos en las semillas del proyecto.

## Evidencia de esta rama

Ejecución del 2026-12-05 sobre Windows, Ryzen 5 5600X y 16 GiB de RAM física; Docker Engine 29.9.2 con 4 vCPU y 5,79 GiB disponibles. Una muestra `docker stats --no-stream` de los doce servicios disponibles ya iniciados sumó aproximadamente 1,10 GiB; no es memoria máxima ni incluye builds, extracción o el futuro warehouse. Había otros servicios locales activos, que no se detuvieron.

| Comprobación | Resultado ejecutado |
| --- | --- |
| Generador, `--rows 1000 --seed 2026` y prueba documentada | 5 casos aprobados; 1000 filas, 3 clínicas, 12 meses, 5 estados. Carga 0,923 s; pruebas 0,588 s. Huella del `--dry-run` igual a la carga. |
| Generación de volumen, parámetros predeterminados | 100000 filas, 3 clínicas, 36 profesionales, 9 servicios; carga 43,398 s. |
| Extracción histórica de ese volumen | 100000 citas; 28,893 s en total, pausa de escrituras 0,891 s y validación 27,940 s. |
| Incremental posterior sin cambios | 0 citas; 21,939 s, incluidos 21,864 s de revalidación del historial. |
| Crudo generado | 20 archivos Parquet entre los dos lotes, 5710480 bytes; no se versionan. |
| Instalación y persistencia | Arranque limpio y recreación aprobados en 292,238 s, incluido build: 39 citas iniciales, incremental de 1 y luego 0; 28 archivos preservados, estados del DAG en PostgreSQL y realm nuevo de Keycloak conservados. |
| Extracción, recuperación y seguridad | Suite SQL de origen y 18 pruebas reales aprobadas en 42,941 s: concurrencia, interrupciones/recuperación, checkpoints, privacidad y lectura PySpark. |
| Scheduler | 12 pruebas aprobadas en 74,159 s; ejecución manual/programada, reintentos, concurrencia, recuperación y reproceso sin alterar crudo/checkpoint. La falta de jobs bloquea las tareas posteriores, como se espera. |
| Regresión Etapa 1 | `verify-p1-isolated.ps1`: Go tests/vet, Compose y las 8 suites aprobadas en 289,694 s; API, Agenda, citas/carrera de reserva, fugas entre tenants, privilegios, RLS, auditoría inmutable y entrega del relay. |

La medición de volumen coincidió con una compilación de la pila: es evidencia de funcionamiento y tamaño, no una comparación controlada ni el experimento E2-12. Se eligieron 100000 citas para recorrer doce meses y múltiples partes Parquet sin exigir millones ni llenar el entorno de trabajo. La revalidación conservadora de toda la cadena explica el costo del incremental vacío; antes de aumentar sustancialmente el volumen, medirlo contra los límites de tiempo de origen y de Airflow descritos en las guías anteriores.

Huellas de negocio para reproducir con los mismos parámetros y código:

- 1000 filas: `e8cfe5d7da359dd24d0174720f9a19b073bb00eb4bdb2216c0fc8e78cec273f2`.
- 100000 filas: `211b22c9183a45f2d18d146a7db4ad0f115674752b9cc0389f10e07cefdcb1e7`.

Estas comprobaciones cubren los aportes de Isaac a E2-1/2/3/4/6/10/11 y los datos de rendimiento. Los casos de extracción y scheduler se detallan en sus guías, sin atribuirse los criterios integrales aún pendientes. La declaración de IA, contratos, oráculos y componentes de los compañeros se comparan contra `main` antes de publicar.

## Integración que debe completar el grupo

### Conexión preparada

`docker-compose.olap.yml` es la entrada opcional que reúne por `include` la composición actual y los dos archivos de componentes previstos en el contrato. No se carga con el arranque habitual. Cuando ambos estén entregados, agregar `COMPOSE_FILE=docker-compose.olap.yml` a la configuración local y mantener `COMPOSE_PROFILES=airflow`; se conserva el mismo nombre de proyecto y sus volúmenes. Si algún componente añade perfiles, incorporarlos según su configuración. Después de preparar el entorno, el comando sigue siendo `docker compose up --build -d`.

Antes de activarla, ejecutar en PowerShell 7:

```powershell
./scripts/check-olap-integration.ps1
# Para comprobar la configuración local preparada por el usuario:
./scripts/check-olap-integration.ps1 -EnvFile .env
```

Este chequeo solo resuelve Compose: no inicia, recrea ni borra servicios o volúmenes. Primero valida la composición actual; devuelve código **2** si faltan componentes o comandos, **1** si hay configuración inválida y **0** si los archivos y comandos están configurados. Un código 0 no acredita ejecución de Spark ni publicación. Con la entrega actual, el resultado esperado es composición base válida y código 2 por los dos archivos aún ausentes.

La interfaz de Airflow ya recibe los tres comandos por entorno y añade `--selection` y `--result`, según [el enlace CLI documentado](05-airflow.md#conexión-mínima-pendiente-de-los-jobs). No necesita otra tarea ni cambiar el DAG al configurar los ejecutables. El ejecutor real debe poder leer la selección y escribir el reporte: si corre en otro contenedor, compartir también `airflow_runs:/opt/airflow/pipeline_runs`, además de `olap_data:/data`, o implementar la transferencia en su cliente. No basta con indicar una ruta a un script que solo existe en otro contenedor. Queda pendiente acordar ese cliente con los jobs entregados; no se asume un protocolo remoto ni se instala una versión inventada de Spark.

Los componentes deben referirse a los mismos recursos Compose; una segunda definición incompatible de `olap_data`, servicios o redes se rechaza al resolver, no se corrige sobreescribiendo silenciosamente al otro componente. Para volver a la entrada actual, retirar `COMPOSE_FILE` del entorno local; no borrar volúmenes.

Verificación de esta preparación: una comprobación de configuración confirmó que la entrada conserva los servicios, variables, rutas, redes, volúmenes y nombre de proyecto existentes. Se usaron archivos temporales vacíos para revisar `include` y la detección de comandos ausentes/inválidos, sin ejecutar jobs ni contenedores. Los componentes reales siguen pendientes; esta comprobación no sustituye la prueba conjunta.

### Entregas y validación conjunta

- **Andrés:** entregar su Compose de Spark/Hive/Thrift, persistencia de metastore, jobs reales y mecanismo de publicación; compartir `olap_data:/data` y catálogo entre jobs/Thrift. Acordar el cliente ejecutor y permisos de archivos con el UID 10001 de extracción/Airflow.
- **Alina:** entregar su Compose de Superset, conexión a Thrift, inicialización/importación, volúmenes de metadatos, roles y RLS. Las consultas y el SCD2 existentes permanecen intactos.
- **Integración conjunta:** activar la entrada preparada, respetar las versiones verificadas, configurar el cliente y los tres comandos reales descritos en [Airflow](05-airflow.md), probar el recorrido exitoso y consultar tablas tras reiniciar Spark/Hive. Si aparece el entorno docente, contrastar sus versiones antes de adaptar.

Las variables de comandos vacías son la base mínima para conectar los jobs; no se crean servicios vacíos, reportes de publicación inventados ni implementaciones paralelas del trabajo ajeno.
