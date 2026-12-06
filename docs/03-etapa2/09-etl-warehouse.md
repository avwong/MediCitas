# ETL, warehouse y publicación

Componente de Andrés: E2-4, E2-5, E2-7, E2-8 y, en parte, E2-11. Contrato: [01-contratos.md](01-contratos.md), secciones 2 y 3. Orquestación: [05-airflow.md](05-airflow.md).

## Qué hace

```
/data/raw (lotes del extractor)
   │  transform  ──►  /data/staging/<run_key>/<selección>/   (nada visible cambia)
   │  validate   ──►  validacion.json                         (integridad antes de publicar)
   │  load       ──►  /data/warehouse/<tabla>/v=<publicación>/ + cambio de ubicación en Hive Metastore
   ▼
medicitas_dw (Hive Metastore)  ◄── Spark Thrift Server ◄── Superset
```

| Pieza | Dónde |
| --- | --- |
| Jobs PySpark | `spark/jobs/medicitas_etl/` (usa `spark/jobs/scd2_profesional.py` sin modificarlo) |
| DDL del catálogo | `warehouse/ddl/01_tablas.sql`, `warehouse/ddl/02_vistas.sql` |
| Servicios | `docker-compose.warehouse.yml`, `deploy/warehouse/` |
| Ejecutor de los jobs | Imagen de Airflow (`airflow/Dockerfile`): Java 21 y PySpark 3.5.3 en `/opt/spark-jobs` |
| Pruebas | `tests/etl/` |

## Decisiones

| Decisión | Alternativas descartadas | Motivo |
| --- | --- | --- |
| Spark en modo local **dentro del contenedor de Airflow** | Contenedor Spark aparte; entorno del docente | El DAG ya lanza comandos locales y puede detenerlos al vencer el tiempo. Un contenedor aparte exige el socket de Docker o un cliente remoto, y cancelar un job remoto en un reintento se complica. El entorno del docente no se recibió; el código de los jobs no cambia si llega. |
| Metastore: servidor de **Hive 2.3.9** incluido en Spark 3.5.3, con PostgreSQL y el **esquema creado por el script oficial de Hive** | Imagen de Hive 4; esquema creado automáticamente por DataNucleus | Es la versión del cliente de Spark 3.5, así que no hay desfase de protocolo; con Hive 4 hay incompatibilidades conocidas con ese cliente. La creación automática se bloqueaba en el primer `create_table` (ver más abajo). |
| Publicar escribiendo **carpetas nuevas** y cambiando ubicaciones, con **vistas que bloquean** | Sobrescribir con respaldo; reescribir la tabla completa; Delta Lake o Iceberg | Nunca se toca lo visible, así que completar o revertir es trivial. Reescribir todo lo prohíbe E2-4. Delta e Iceberg resolverían la atomicidad por nosotros, pero el enunciado pide Parquet en Hive sin presuponer `MERGE` transaccional. |
| Partición por **mes de atención** en la zona de la clínica | Día; clínica; sin partición | Los cuatro indicadores filtran por periodo de atención, así que Spark lee solo los meses pedidos. Un día genera particiones diminutas. Por clínica no reduce lo que lee un indicador mensual. |
| Dimensión faltante → **cuarentena** | Miembro "desconocido" | Lo fija el contrato (sección 3.1, regla 5): no se esconden datos incompletos y el registro se reprocesa cuando la dimensión exista. |

## Etapas

Airflow invoca `python -m medicitas_etl <etapa> --selection <selection.json> --result <reporte.json>`. Cada etapa escribe su reporte (`status = COMPLETE`, etapa, SHA-256 de la selección y cantidades) solo si terminó bien. Si falla, sale con código distinto de cero, sin reporte, y los errores no incluyen filas ni credenciales.

**transform.** Procesa los lotes de la selección en orden:

1. Lee cada entidad con esquema explícito y comprueba el conteo contra el manifiesto. Un lote sin manifiesto `COMPLETE`, con un archivo declarado inexistente o con otro conteo detiene el job.
2. Aplica las fotos de clínicas y servicios (SCD1, claves estables) y de profesionales (SCD2 de Alina).
3. Envía a `ctl_cuarentena` los registros inválidos, con el primer código que incumplen (contrato, sección 1.4) y la fila original en JSON.
4. Deduplica: dentro del lote gana la versión más alta de cada cita. Las copias con la misma versión son duplicados y las menores, obsoletas.
5. Compara con `version_aplicada` del warehouse y de los lotes anteriores de la misma selección: mayor = nuevo o actualizado; igual = duplicado; menor = obsoleto. Por eso la deduplicación funciona **entre ejecuciones** y una versión antigua nunca revierte un estado.
6. Arma las filas de `fact_cita`. Una cita nueva toma la versión del profesional vigente en `creada_en`; una ya conocida **conserva** su `profesional_sk`. Fechas y mes de atención se calculan en la zona horaria de la clínica.

En modo automático, Airflow reenvía toda la cadena de lotes. Los ya `COMPLETADO` en `ctl_lote` se omiten: ese es el estado durable de aplicación que [05-airflow.md](05-airflow.md) dejaba pendiente. Pedir un lote o un periodo concreto los **reprocesa**; por la regla de versiones, no cambia nada.

**validate.** Revisa la preparación antes de publicar: `appointment_id` único, campos obligatorios, estados del contrato, cita `booked` sin cierre, mes coherente con la fecha, referencias a las tres dimensiones y a `dim_fecha`, claves de las dimensiones sin repetir, SCD2 sin solapes ni huecos y con una sola versión actual, e invariantes de `ctl_lote`. Cualquier falla detiene el DAG antes de `load`.

**load.** Publica con el protocolo de la sección siguiente. Rechaza la preparación si el warehouse cambió desde que se transformó: en ese caso hay que lanzar una corrida nueva.

## Publicación y recuperación

Los consumidores no leen las tablas físicas (`fact_cita_datos`, `dim_*_datos`) sino **vistas** con los nombres del contrato (`fact_cita`, `dim_clinica`, `dim_servicio`, `dim_profesional`). Cada vista tiene una compuerta: si `ctl_estado_dw` no tiene exactamente una fila `DISPONIBLE`, la consulta falla con *"MediCitas DW: publicacion o recuperacion en curso, reintente en unos segundos"*. `dim_fecha` es estática y las `ctl_*` se leen directamente, para que el dashboard pueda mostrar el estado.

| Paso | Qué pasa | Si el proceso muere aquí |
| --- | --- | --- |
| 1. Preparar | Escribe carpetas `v=<publicación>` para cada partición afectada (contenido previo sin las citas del lote + las citas del lote), cada dimensión y cada tabla de control. Lee lo escrito y comprueba los conteos. El plan queda `LISTA` en `/data/warehouse/_control/publicaciones/`. | Nada visible cambió. El reintento rehace las carpetas. |
| 2. Bloquear | Guarda el plan como `BLOQUEADA` **antes** de tocar el catálogo. `ctl_publicacion` marca las particiones `PENDIENTE` y `ctl_estado_dw` pasa a `BLOQUEADO`. | Las vistas rechazan las consultas. La recuperación completa el plan. |
| 3. Cambiar ubicaciones | Cada partición y tabla pasa a apuntar a su carpeta nueva (`ALTER TABLE … SET LOCATION`). Cada cambio es idempotente. | Igual que el paso 2. |
| 4. Liberar | `ctl_publicacion` marca `PUBLICADA`; lo último que cambia es `ctl_estado_dw`, que vuelve a `DISPONIBLE` con el último lote. | Igual que el paso 2. |

La **recuperación** (`python -m medicitas_etl recover`, y también al inicio de cada job y de `warehouse-init`) busca planes `BLOQUEADA` y repite los pasos 2 a 4. Siempre puede completar, porque las carpetas nuevas estaban completas y verificadas antes de bloquear. No hace falta revertir: lo anterior sigue intacto en su carpeta hasta que la limpieza lo borra.

- Solo se reconstruyen las particiones afectadas. Si una cita cambiara de mes, también se reescribe la partición donde estaba. En este OLTP no ocurre: reprogramar crea otra cita y la original conserva su fecha.
- Si Airflow pierde la respuesta de `load` y reintenta, el plan ya está `PUBLICADA` y se reconoce sin publicar otra vez.
- Un candado de archivo deja un solo publicador a la vez, además de `max_active_runs=1` del DAG.
- Después de publicar se borran las versiones que nadie usa; se conservan la vigente y la anterior.

### Spark Thrift Server y las cachés

Los jobs cambian el catálogo desde otro proceso. Por defecto, Thrift Server recuerda la ubicación y la lista de archivos de cada tabla y no vería ni el bloqueo ni los datos nuevos. `deploy/warehouse/spark-defaults.conf` fija `spark.sql.metadataCacheTTLSeconds = 2`, así que cada consulta vuelve a leer el catálogo como mucho 2 s después de un cambio.

Ese TTL no basta solo: cada tabla expira por separado, así que un lector podía ver particiones nuevas con la compuerta todavía en `DISPONIBLE`. Por eso la publicación **espera más que el TTL dos veces** (`MEDICITAS_ESPERA_CACHE_SEGUNDOS`, 3 s): después de bloquear, para que todos vean el bloqueo antes de tocar datos, y antes de liberar, para que nadie combine la compuerta abierta con una ubicación vieja. Una publicación tarda unos 6 s más a cambio de no mostrar nunca un resultado parcial.

La caché de Superset es de Alina ([04-dashboard-superset.md](04-dashboard-superset.md)): guarda resultados 60 s y no se invalida activamente. Un resultado en caché es completo (anterior a la publicación), nunca parcial. Durante el bloqueo, una consulta nueva falla en lugar de mostrar una mezcla.

## Tablas de control

- `ctl_lote`: una fila por lote publicado, con `leidos = invalidos + duplicados + obsoletos + aplicados` y `aplicados = nuevos + actualizados`. Un lote ya `COMPLETADO` **conserva su fila original** al reprocesarse; las métricas de la repetición quedan en el reporte de la tarea en Airflow (`metricas_por_lote`).
- `ctl_cuarentena`: sin duplicados por (`lote_id`, `entidad`, `registro_id`, `motivo_codigo`).
- `ctl_publicacion`: estado de cada partición de la última publicación de cada lote.
- `ctl_estado_dw`: una fila; la lee la tarjeta "última carga" y la compuerta de las vistas.

## Ejecución

Activar la entrada OLAP según [06-entorno-reproducible.md](06-entorno-reproducible.md#conexión-preparada) y, en `.env`:

```sh
COMPOSE_FILE=docker-compose.olap.yml
MEDICITAS_TRANSFORM_COMMAND='["/opt/spark-jobs/bin/python","-m","medicitas_etl","transform"]'
MEDICITAS_VALIDATE_COMMAND='["/opt/spark-jobs/bin/python","-m","medicitas_etl","validate"]'
MEDICITAS_LOAD_COMMAND='["/opt/spark-jobs/bin/python","-m","medicitas_etl","load"]'
```

```sh
docker compose up --build -d
# Consultar el warehouse desde una sesión nueva:
docker compose exec spark-thrift /opt/spark/bin/beeline -u jdbc:hive2://localhost:10000/medicitas_dw \
  -e "SELECT mes_atencion, estado, count(*) FROM fact_cita GROUP BY 1, 2 ORDER BY 1, 2"
# Completar a mano una publicación interrumpida:
docker compose run --rm warehouse-init
```

`warehouse-init` corre `python -m medicitas_etl init`: crea `medicitas_dw` (idempotente), carga `dim_fecha` y recupera publicaciones pendientes antes de que arranque Thrift Server.

| Servicio | Imagen | Persistencia |
| --- | --- | --- |
| `hive-metastore-db` | postgres:17-alpine | `hive_metastore_db` |
| `hive-metastore` | `medicitas-warehouse:dev` (apache/spark:3.5.3-python3 + driver JDBC de PostgreSQL 42.7.4) | Metadatos en `hive-metastore-db` |
| `warehouse-init` | `medicitas-airflow:dev` | — |
| `spark-thrift` | `medicitas-warehouse:dev`, puerto interno 10000, red `analitica` | Lee `olap_data` |

## Pruebas

```sh
docker compose -f tests/etl/docker-compose.yml run --rm --build pruebas-etl
```

Usan los dos lotes del conjunto de control convertidos a Parquet con la forma exacta del contrato 1. Comparan por clave de negocio contra `datos/control/esperado/` y las métricas de [`datos/control/README.md`](../../datos/control/README.md), y corren con su propio volumen y metastore Derby, sin tocar la pila.

| Prueba | Cubre |
| --- | --- |
| `test_dos_lotes_reproducen_el_resultado_esperado` | E2-4, E2-5, E2-7: 23 hechos de `hechos.csv` (estado, profesional histórico, servicio, reprogramación, mes, anticipación, versión) y particiones 2026-11 a 2027-02 |
| `test_scd2_y_dimensiones` | SCD2: las 7 versiones de `dim_profesional.csv`; claves de clínica y servicio; `dim_fecha` |
| `test_metricas_por_lote_y_cuarentena` | CA5, E2-6: métricas de los dos lotes, los 4 códigos de cuarentena y `ctl_estado_dw` |
| `test_version_atrasada_no_revierte_el_estado` | CA5, E2-8: #25 sigue `attended` |
| `test_repetir_el_lote_2_no_cambia_nada` | CA3: 12 leídos, 2 inválidos, 9 duplicados, 1 obsoleto, 0 aplicados; nada visible cambia |
| `test_reintentar_la_carga_reconoce_la_publicacion` | E2-8: un reintento de `load` no publica dos veces |
| `test_publicacion_interrumpida_queda_bloqueada_y_se_recupera` (4 casos) | CA4: caída tras bloquear, tras la 1.ª y la 3.ª partición y antes de liberar. Las vistas rechazan consultas, la recuperación completa, ninguna cita ajena al lote desaparece |
| `test_caida_antes_de_bloquear_no_cambia_lo_visible` | CA4: una caída en la preparación no cambia nada visible |
| `test_lote_sin_manifiesto_completo_no_existe`, `test_conteo_distinto_al_manifiesto_se_rechaza` | E2-3 del lado del consumidor |

Resultados del 6 de diciembre de 2026, con PySpark 3.5.3:

| Entorno | Resultado |
| --- | --- |
| Metastore Derby local (como en el contenedor de pruebas) | 13 pruebas aprobadas |
| **Hive Metastore 2.3.9 real con PostgreSQL 16** y el esquema de `metastore-schema.sql` (`MEDICITAS_METASTORE_URI` apuntando a él) | 13 pruebas aprobadas |
| Lector en **otro proceso**, configurado como Thrift Server (TTL de 2 s), consultando cada 0,5 s mientras se publicaban los dos lotes | Sin la espera: vio 16 de 17 y 18 de 23 citas (resultado parcial). Con la espera: 0 → error de compuerta → 17 → error de compuerta → 23, sin conteos intermedios |

El lector de la última fila reprodujo el problema que motivó la espera; no es una prueba automatizada del repositorio porque necesita un metastore compartido entre procesos.

### Sobre la pila real (CA1, CA2 y CA4)

Con la pila levantada (`COMPOSE_FILE=docker-compose.olap.yml`), en PowerShell 7:

```powershell
./scripts/verify-warehouse.ps1
```

Usa la API, Keycloak, Airflow, el ETL, Hive Metastore y Spark Thrift Server reales, con la Clínica Demo de la semilla. Crea citas nuevas en fechas futuras al azar, así que se puede repetir; no borra volúmenes ni datos y deja el DAG pausado o activo como estaba. Cada consulta al warehouse abre una sesión JDBC nueva contra Thrift Server, como Superset.

| Comprobación | Cubre | Qué hace |
| --- | --- | --- |
| `CA2 crear`, `CA2 cancelar`, `CA2 sin duplicados` | CA2, E2-1, E2-8 | Reserva una cita por la API como `reception`, corre el DAG y la busca en `fact_cita` como `booked`; la cancela, corre el DAG otra vez y comprueba que la **misma fila** pasa a `cancelled` con una versión mayor. El warehouse crece en una sola cita |
| `CA2 reprogramación`, `CA2 reprogramación sin fusionar` | CA2, E2-8 | Reprograma una cita ya cargada: la original queda `rescheduled` y la nueva es otra fila `booked` con `cita_original_id` apuntando a la original. El warehouse crece en dos citas |
| `CA1 reinicio` | CA1 | Reinicia `hive-metastore` y `spark-thrift` y, con una sesión nueva, consulta las mismas tablas: igual cantidad de citas, suma de versiones y último lote |
| `CA4 bloqueo tras matar load`, `CA4 recuperación` | CA4, E2-8 | Reserva una cita, corre el DAG y, cuando ve un plan de publicación `BLOQUEADA`, mata con `kill -9` el proceso de `load` dentro del scheduler. Mientras tanto consulta cada medio segundo: solo admite los datos anteriores completos o el rechazo de la compuerta, nunca un conteo intermedio. El reintento automático de Airflow completa la publicación y la cita nueva aparece sin perder ninguna |

`-SkipCA4` omite la última parte. Sale con código distinto de cero si alguna comprobación falla.

Resultado del 6 de diciembre de 2026 en la máquina del grupo (i3-9100F, Docker con 4 CPU y 7,7 GiB), **8 de 8 comprobaciones aprobadas**:

| Comprobación | Resultado |
| --- | --- |
| CA2 crear | La cita reservada por la API llegó al warehouse como `booked` |
| CA2 cancelar | La misma fila pasó a `cancelled`, versión 1 → 2 |
| CA2 sin duplicados | 114 → 115 citas |
| CA2 reprogramación | Original `rescheduled`; la nueva `booked` apunta a la original |
| CA2 reprogramación sin fusionar | 115 → 117 citas |
| CA1 reinicio | 117 citas antes y después de reiniciar el metastore y Thrift Server; 13 tablas y vistas registradas |
| CA4 bloqueo tras matar load | Tras `kill -9` en plena publicación, las consultas solo vieron el rechazo de la compuerta |
| CA4 recuperación | DAG en verde con 2 intentos de `load`; 117 → 118 citas; `ctl_estado_dw` en `DISPONIBLE` |

## Pendiente y límites

- **Recorrido en Docker verificado a mano el 6 de diciembre de 2026** en la máquina del grupo: el DAG terminó en verde, publicó 113 citas de la semilla y un incremental vacío, y Thrift Server rechazó con la compuerta una consulta hecha durante la publicación. `scripts/verify-warehouse.ps1` automatiza CA1, CA2 y CA4, y pasó completo ese mismo día (sección anterior).
- **Volumen del metastore creado antes de este cambio:** si `hive_metastore_db` se creó con la creación automática del esquema, el script ya no se ejecuta y el metastore puede quedar a medias. Se borra solo ese volumen (los metadatos se regeneran con `warehouse-init`; los Parquet viven en `olap_data`): `docker compose down`, `docker volume rm medicitas_hive_metastore_db` y `docker compose up -d`.
- E2-12 (optimización medida) está en [10-optimizacion.md](10-optimizacion.md). CA2 de extremo a extremo queda para la integración.
- La limpieza conserva la versión vigente y la anterior; no hay una política de retención configurable.
- `ctl_lote` guarda la ejecución que aplicó cada lote, no cada reproceso.
- El candado de publicación es un archivo del volumen compartido: sirve porque todo corre en una máquina.

**Trabajo futuro, fuera del alcance de esta etapa:** en un despliegue real se usaría Delta Lake o Iceberg para la publicación atómica y `MERGE`, y Terraform para crear la infraestructura en la nube. El enunciado los deja fuera a propósito.
