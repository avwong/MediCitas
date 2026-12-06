# Etapa 2: arquitectura, versiones y entrega

Punto de entrada de la documentación de la Etapa 2 (capa analítica OLAP). Cada componente tiene su guía; esta página reúne la arquitectura implementada, las versiones y puertos, cómo se levanta todo, qué cambió respecto de la Etapa 1 y qué se entrega.

## Arquitectura

El diagrama editable está en [`diagramas/etapa2-arquitectura.excalidraw`](../../diagramas/etapa2-arquitectura.excalidraw) y se abre en <https://excalidraw.com> (*Open*). Este es el mismo recorrido:

```mermaid
flowchart LR
    OLTP[("OLTP MediCitas<br/>PostgreSQL 17<br/>agenda_db · tenancy_db")]
    EXT["Extracción por lotes<br/>corte consistente + punto de control"]
    RAW[("/data/raw<br/>lotes Parquet + _MANIFEST.json")]
    TR["Spark (PySpark local)<br/>transform → validate<br/>cuarentena · versiones"]
    PUB["load<br/>publicación recuperable<br/>por particiones"]
    WH[("/data/warehouse<br/>Parquet: fact_cita, dim_*, ctl_*")]
    HMS["Hive Metastore 2.3.9<br/>metadatos en PostgreSQL"]
    THR["Spark Thrift Server<br/>:10000 (HiveServer2)"]
    SUP["Apache Superset 4.1<br/>4 indicadores · roles + RLS"]
    AIR{{"Airflow 3.4<br/>DAG medicitas_olap"}}

    OLTP -- rol agenda_etl --> EXT --> RAW --> TR -- staging --> PUB --> WH
    PUB -- cambia ubicaciones --> HMS
    WH --- HMS --> THR -- Spark SQL sobre vistas con compuerta --> SUP
    AIR -. extract .-> EXT
    AIR -. transform / validate .-> TR
    AIR -. load .-> PUB
```

| Pieza | Responsable | Guía |
| --- | --- | --- |
| Contratos de datos y conjunto de control | Alina | [01-contratos.md](01-contratos.md), [`datos/control/`](../../datos/control/README.md) |
| Origen (migración `0010`, roles ETL) y extracción por lotes | Isaac | [04-origen-extraccion.md](04-origen-extraccion.md) |
| Orquestación con Airflow | Isaac | [05-airflow.md](05-airflow.md) |
| Entorno, generador de volumen y arranque | Isaac | [06-entorno-reproducible.md](06-entorno-reproducible.md), [`datos/rendimiento/`](../../datos/rendimiento/README.md) |
| ETL con Spark, warehouse, publicación, Hive Metastore y Thrift Server | Andrés | [07-etl-warehouse.md](07-etl-warehouse.md) |
| Optimización medida (E2-12) | Andrés | [10-optimizacion.md](10-optimizacion.md) |
| SCD tipo 2 de profesional | Alina | [02-scd2-profesional.md](02-scd2-profesional.md) |
| Indicadores, dashboard y seguridad de Superset | Alina | [03-indicadores.md](03-indicadores.md), [04-dashboard-superset.md](04-dashboard-superset.md), [08-seguridad-superset.md](08-seguridad-superset.md) |
| Matriz requisito–prueba–evidencia | Todos | [09-trazabilidad-etapa2.md](09-trazabilidad-etapa2.md) |

## Arranque

```powershell
Copy-Item .env.example .env      # en una instalación nueva; cambiar contraseñas y claves
docker compose up --build -d
docker compose ps --all
```

`.env.example` ya activa la pila completa: `COMPOSE_FILE=docker-compose.olap.yml` (OLTP, extracción, Airflow, warehouse y Superset), `COMPOSE_PROFILES=airflow` y los tres comandos del ETL que lanza el DAG. La primera vez tarda de 10 a 25 minutos (descarga de imágenes y compilación). Quedan en *healthy* todos los servicios de larga duración, y en *Exited (0)* las inicializaciones (`db-init`, migraciones, `db-seed`, `db-etl-grants`, `airflow-init`, `warehouse-init`, `superset-init`). El DAG nace pausado: se activa y dispara desde Airflow.

| Servicio | Versión | Acceso |
| --- | --- | --- |
| API (nginx + 4 servicios Go) | nginx 1.27, Go según `go.mod` | `127.0.0.1:8080` |
| Keycloak | 26.0 | `127.0.0.1:8081` |
| Airflow (API/UI, scheduler, procesador de DAG) | 3.4.0, Python 3.11, LocalExecutor | `127.0.0.1:8082`, usuario `airflow` |
| Superset | 4.1.1 | `127.0.0.1:8088`, usuario `evaluador` (administración) y una cuenta por clínica |
| PostgreSQL (OLTP, Airflow, Superset, metastore) | 17-alpine | solo redes internas |
| Redis (OLTP y Superset) | 7-alpine | solo redes internas |
| Jobs del ETL | PySpark 3.5.3, Java 21, Spark local, dentro de la imagen de Airflow | — |
| Hive Metastore | Hive 2.3.9 de la distribución de Spark 3.5.3 | interno, `hive-metastore:9083` |
| Spark Thrift Server | Spark 3.5.3 | interno, `spark-thrift:10000`, red `analitica` |

Datos persistentes: `postgres_data` (OLTP), `keycloak_data`, `olap_data` (`/data`: crudo, punto de control, staging y warehouse), `airflow_metadata`, `airflow_runs`, `airflow_logs`, `airflow_auth`, `hive_metastore_db` y `superset_db_data`. `docker compose down` y `docker compose restart` los conservan; no usar `down -v`.

### Recursos medidos

Máquina del grupo: Intel Core i3-9100F a 3,60 GHz (4 núcleos), 15,9 GB de RAM, Windows con Docker Desktop configurado con 4 CPU y 7,7 GiB. Con esa configuración la pila completa arrancó, corrió el DAG y pasó `scripts/verify-warehouse.ps1` (6 de diciembre de 2026). Consumo con todo levantado y en reposo:

```powershell
docker stats --no-stream --format "table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"
```

Medición del 6 de diciembre de 2026, con la pila levantada, el warehouse cargado y el DAG sin ejecutar (18 contenedores de larga duración; las inicializaciones ya habían terminado):

| Grupo | Contenedores | Memoria |
| --- | --- | --- |
| OLTP | proxy, tenancy, agenda, expediente, audit, PostgreSQL, Redis, Keycloak (600 MiB) | 742 MiB |
| Airflow | API, scheduler (487 MiB), procesador de DAG, PostgreSQL de metadatos | 1050 MiB |
| Warehouse | Hive Metastore (323 MiB) y su PostgreSQL, Spark Thrift Server (726 MiB) | 1118 MiB |
| Superset | aplicación (349 MiB), PostgreSQL, Redis | 384 MiB |
| **Total en reposo** | 18 contenedores | **3294 MiB (3,2 GiB) de 7,7 GiB** |

En reposo la CPU estuvo por debajo del 11 % por contenedor; los picos eran del scheduler de Airflow y su base, que revisan el DAG periódicamente. Durante una corrida del DAG cada etapa arranca además un Spark local en el contenedor del scheduler, con `spark.driver.memory` de 1 GiB (`MEDICITAS_SPARK_DRIVER_MEMORY`); el experimento de optimización usa 2 GiB. Con 7,7 GiB para Docker la pila completa, el DAG, `scripts/verify-warehouse.ps1` y el experimento corrieron sin problemas de memoria. Se recomienda asignar a Docker al menos 6 GiB.

## Versiones entregadas

| Entrega | Commit | Tag |
| --- | --- | --- |
| Etapa 1 (OLTP) | `a25cbe3` — *docs: pasar concurrencia y caché a design.md y ampliar la declaración de IA* | `etapa1-entrega` |
| Etapa 2 (OLAP) | el último de `main` al entregar | `etapa2-entrega` |

Los tags se crean desde una terminal con permiso de escritura en GitHub:

```powershell
git tag -a etapa1-entrega a25cbe3 -m "Versión entregada de la Etapa 1 (OLTP)"
git tag -a etapa2-entrega main -m "Versión entregada de la Etapa 2 (OLAP)"
git push origin etapa1-entrega etapa2-entrega
```

`git diff etapa1-entrega etapa2-entrega --stat` muestra el incremento completo.

## Qué cambió respecto de la Etapa 1

**OLTP (lo único que se tocó del núcleo transaccional):**

- Migración nueva `migrations/agenda/0010_olap_source` (con `up` y `down`): `version` y `updated_at` en `appointments`, mantenidas por trigger en la misma transacción de negocio, y `updated_at` en `practitioners`. Ver [04-origen-extraccion.md](04-origen-extraccion.md).
- Roles de solo lectura `agenda_etl` y `tenancy_etl` (`deploy/postgres/init-databases.sh`, `configure-etl.sql`, `reset-etl-grants.sql`), con políticas RLS de lectura y sin acceso a pacientes ni notas.
- Solo comentarios en `migrations/agenda/0003_specialties.up.sql` y `cmd/availabilitybench/main.go`, que apuntaban a documentos que se movieron. No cambia el esquema.

Las reservas, sus transacciones, Keycloak, el aislamiento entre clínicas y la caché Redis siguen igual. La regresión de la Etapa 1 (`scripts/verify-p1.sh` o `scripts/verify-p1-isolated.ps1`) los verifica; ver [09-trazabilidad-etapa2.md](09-trazabilidad-etapa2.md), CA8.

**Nuevo en la Etapa 2:**

| Carpeta o archivo | Qué es |
| --- | --- |
| `extract/`, `docker-compose.extract.yml` | Extractor por lotes |
| `airflow/`, `docker-compose.airflow.yml` | DAG y su coordinación |
| `spark/jobs/medicitas_etl/`, `spark/jobs/scd2_profesional.py` | ETL con PySpark y SCD2 |
| `warehouse/ddl/`, `deploy/warehouse/`, `docker-compose.warehouse.yml` | Catálogo, Hive Metastore, Thrift Server y experimento E2-12 |
| `superset/`, `docker-compose.superset.yml` | Dashboard, importación automática, roles y RLS |
| `docker-compose.olap.yml` | Entrada que une todo |
| `datos/control/`, `datos/rendimiento/` | Conjunto de control y generador de volumen |
| `tests/` (extract, origen, airflow, etl, scd2, indicadores, e2e, infra, rendimiento), `scripts/verify-*.ps1` | Pruebas |
| `diagramas/`, `docs/03-etapa2/` | Diagrama y documentación |

## Entregables

| Entregable del enunciado | Dónde |
| --- | --- |
| Código, Compose, configuraciones, extracción, DAG, jobs PySpark, DDL, consultas Spark SQL, Thrift Server, exportaciones de Superset, roles y RLS, generadores y pruebas | Este repositorio |
| Commit o tag de la Etapa 1 y de esta entrega | [Versiones entregadas](#versiones-entregadas) |
| README reproducible y diagrama | [`README.md`](../../README.md), [Arquitectura](#arquitectura) |
| Esquemas de extracción, modelo dimensional y diccionario | [01-contratos.md](01-contratos.md) (secciones 2 y 3) |
| DAG, fórmulas de los indicadores y decisiones | [05-airflow.md](05-airflow.md), [03-indicadores.md](03-indicadores.md), [07-etl-warehouse.md](07-etl-warehouse.md#decisiones) |
| Particionamiento, ubicaciones Parquet, validaciones de integridad, publicación y recuperación | [07-etl-warehouse.md](07-etl-warehouse.md) |
| Corte inicial/incremental, idempotencia, orden, fallas y aislamiento | [04-origen-extraccion.md](04-origen-extraccion.md), [07-etl-warehouse.md](07-etl-warehouse.md), [08-seguridad-superset.md](08-seguridad-superset.md) |
| Matriz requisito–prueba–evidencia | [09-trazabilidad-etapa2.md](09-trazabilidad-etapa2.md) |
| Informe de rendimiento | [10-optimizacion.md](10-optimizacion.md) |
| Conjunto de control con resultados esperados; parámetros y semilla del generador | [`datos/control/`](../../datos/control/README.md), [`datos/rendimiento/`](../../datos/rendimiento/README.md) |
| Reportes de pruebas y evidencias | Secciones de resultados de cada guía y [`evidencias/`](evidencias/) |
| Video de hasta diez minutos | Enlace en el README |
| Declaración de uso de IA | [`README.md`](../../README.md#declaración-de-uso-de-inteligencia-artificial) |
