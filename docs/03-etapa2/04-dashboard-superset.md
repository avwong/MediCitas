# Dashboard de Superset

Dashboard obligatorio de la Etapa 2 (E2-9 y E2-11): los cuatro indicadores, filtros, última carga e importación automática. Las fórmulas están en [`03-indicadores.md`](03-indicadores.md) y los contratos de las tablas que consulta, en [`01-contratos.md`](01-contratos.md).

## 1. Qué incluye

| Elemento | Detalle |
| --- | --- |
| Título | **MediCitas · Indicadores de citas** (`/superset/dashboard/indicadores-citas/`) |
| Gráficos | Última carga completada, Citas por estado, Anticipación promedio, Tasa de ausentismo, Tasa de cancelación |
| Filtros | **Clínica** (varias), **Mes de atención** (varios) y **Desglose** (obligatorio, por defecto `clinica`) |
| Actualización | El dashboard se refresca solo cada 60 segundos |

El filtro **Desglose** elige el nivel de las consultas (`clinica`, `profesional` o `servicio`). Los gráficos separan sus series por la columna `segmento`: el nombre de la clínica, del profesional o del servicio según el nivel. Es obligatorio porque sin un valor se mezclarían los tres niveles y los conteos se triplicarían.

Los títulos, unidades (porcentaje, horas, citas) y ejes están en español. Los estados se guardan en inglés en el warehouse y solo se traducen aquí.

### Dónde sale cada gráfico

| Gráfico | Dataset | Métrica |
| --- | --- | --- |
| Citas por estado | `indicadores_citas` | `SUM(booked)`, `SUM(attended)`, `SUM(no_show)`, `SUM(cancelled)`, `SUM(rescheduled)`, apiladas |
| Tasa de ausentismo | `indicadores_citas` | `SUM(ausentes) / NULLIF(SUM(denominador_ausentismo), 0)` |
| Tasa de cancelación | `indicadores_citas` | `SUM(canceladas) / NULLIF(SUM(denominador_cancelacion), 0)` |
| Anticipación promedio | `indicadores_citas` | `SUM(horas_total) / NULLIF(SUM(citas_base), 0)` |
| Última carga completada | `ctl_estado_dw` | Columnas `estado`, `ultimo_lote_id` y `ultima_carga_terminada_en` |

Las razones se calculan como suma de numeradores entre suma de denominadores, de modo que al juntar varios meses o clínicas el resultado es una razón correcta y no un promedio de razones. Un mes sin denominador aparece **sin dato**, no como cero.

## 2. Un solo dataset para los cuatro indicadores

`indicadores_citas` es un dataset virtual cuyo SQL une las cuatro consultas de `superset/consultas/` por su clave de grupo (`nivel`, `clinic_id`, `mes_atencion`, `practitioner_id`, `service_id`) con igualdad que tolera `NULL`. Se hizo así porque los filtros nativos de Superset solo actúan sobre los gráficos del mismo dataset: con un dataset por indicador, filtrar por clínica dejaba sin filtrar a tres de los cuatro gráficos.

El costo es que cada consulta del dashboard recorre el hecho cuatro veces. Con el volumen de esta etapa no es perceptible; si creciera, la alternativa es una consulta única que calcule los cuatro indicadores en una sola pasada.

`ctl_estado_dw` va aparte a propósito: la tarjeta de última carga no debe filtrarse por clínica ni por mes.

## 3. Última carga

La tarjeta lee la fila única de `ctl_estado_dw`: `estado` (`DISPONIBLE` o `BLOQUEADO`), `ultimo_lote_id` y `ultima_carga_terminada_en` en UTC. Su dataset y su gráfico tienen `cache_timeout = -1`, así que **nunca se sirven desde caché**.

## 4. Caché

| Capa | Política |
| --- | --- |
| Resultados de los gráficos de indicadores | Redis, expiran a los 60 s (`SUPERSET_CACHE_TTL`) |
| Última carga | Sin caché |
| Estado de filtros y de la exploración | Redis, 24 h (es estado de la interfaz, no datos) |

No hay invalidación activa: un lote nuevo se refleja cuando expira la caché, como máximo 60 segundos después de publicarse, y el refresco automático del dashboard lo muestra sin recargar. El contrato del warehouse exige que durante una publicación o recuperación las consultas no devuelvan resultados parciales; una consulta que falla no se guarda en la caché de Superset, de modo que ningún resultado parcial queda almacenado. Lo que sí puede verse hasta 60 segundos es el último resultado completo anterior.

## 5. Importación automática

Todo se crea sin usar la consola web:

1. `superset-init` migra los metadatos, crea la cuenta administradora (reservada al evaluador), crea los roles base e importa el paquete de `superset/exportacion/`.
2. `superset` arranca cuando `superset-init` terminó bien.

El paquete (conexión, 2 datasets, 5 gráficos y el dashboard) se **genera** con `python superset/generar_exportacion.py` y se versiona. El generador es la única fuente: lee las consultas de `superset/consultas/`, así que el dashboard y las pruebas usan el mismo SQL. Los identificadores son fijos, por lo que reimportar actualiza los objetos y no los duplica.

| Archivo | Contenido |
| --- | --- |
| `docker-compose.superset.yml` | PostgreSQL de metadatos, Redis, `superset-init` y `superset` |
| `superset/Dockerfile` | Superset 4.1.1 con el driver para Spark Thrift Server |
| `superset/superset_config.py` | Caché, seguridad y metadatos; los secretos llegan por entorno |
| `superset/docker-init.sh`, `superset/empaquetar.py` | Inicialización e importación |
| `superset/generar_exportacion.py`, `superset/exportacion/` | Generador y su resultado |

## 6. Cómo ejecutarlo

Requisitos: Docker con Compose v2 y `.env` creado desde `.env.example`.

```powershell
# 1. Warehouse de prueba con el conjunto de control (sustituye al ETL)
docker compose -f superset/dev/docker-compose.dw-prueba.yml up -d

# 2. Superset
docker compose -f docker-compose.superset.yml up --build -d
```

Superset queda en `http://localhost:8088`. El usuario y la contraseña de la cuenta administradora son `SUPERSET_ADMIN_USER` y `SUPERSET_ADMIN_PASSWORD` del `.env`. Los servicios se comunican por la red `medicitas-analitica`.

Para limpiar el entorno:

```powershell
docker compose -f docker-compose.superset.yml down -v
docker compose -f superset/dev/docker-compose.dw-prueba.yml down -v
```

### Warehouse de prueba

`superset/dev/` levanta Spark Thrift Server (servicio `spark-thrift`, puerto 10000, base `medicitas_dw`) con las tablas del contrato 2 cargadas desde `datos/control/`. La dimensión de profesional se construye con el módulo SCD2 real. Usa un metastore Derby embebido en un volumen; el warehouse de la pila completa usa Hive Metastore. Superset solo necesita que exista un servicio `spark-thrift` en la red `medicitas-analitica` con esas tablas, de modo que no cambia al pasar al warehouse real.

### Versiones, puertos y recursos

| Componente | Versión | Puerto en el host | Memoria medida en reposo |
| --- | --- | --- | --- |
| Superset | 4.1.1 | 8088 (`SUPERSET_PORT`) | 372 MiB |
| PostgreSQL de Superset | 17 | — | 29 MiB |
| Redis de Superset | 7 | — | 4 MiB |
| Spark Thrift Server (warehouse de prueba) | Spark 3.5.3 | — (red interna) | 1,46 GiB |

Medido con Docker Desktop de 8 GB y 8 CPU. Las imágenes ocupan unos 1,4 GB (Superset) y 1,6 GB (Spark).

## 7. Cómo se prueba

```powershell
$env:SUPERSET_ADMIN_USER="evaluador"; $env:SUPERSET_ADMIN_PASSWORD="<la del .env>"
python -m pytest tests/e2e -q
```

Las pruebas consultan a Superset por su API con el mismo dataset y las mismas métricas que usan los gráficos, y comparan con `datos/control/esperado/`.

| Prueba | Qué demuestra |
| --- | --- |
| `test_los_objetos_se_importaron_una_sola_vez` | Reimportar no duplica el dashboard, los datasets ni los gráficos |
| `test_los_indicadores_del_dataset_coinciden_con_el_esperado` | Las 8 combinaciones clínica-mes coinciden con `indicadores.csv` |
| `test_denominador_cero_llega_como_sin_datos` | Los denominadores en cero llegan como `NULL` hasta Superset |
| `test_el_filtro_por_clinica_no_trae_otras` | Filtrar por clínica no mezcla otras |
| `test_el_desglose_por_profesional_no_parte_al_profesional` | El cambio de especialidad no parte al profesional |
| `test_ultima_carga_sale_de_ctl_estado_dw` | La tarjeta muestra el último lote completado |
| `test_el_dashboard_tiene_sus_filtros_y_cinco_graficos` | Los tres filtros y los cinco gráficos están en el dashboard |
| `test_la_exportacion_versionada_coincide_con_el_generador` | La exportación versionada es la que produce el generador |

Tras reiniciar los contenedores de Superset (sin borrar volúmenes) el dashboard y su configuración siguen ahí, porque los metadatos viven en el volumen `superset_db_data`.

## 8. Limitaciones

- El estado `BLOQUEADO` de `ctl_estado_dw` se muestra, pero Superset no lo usa para ocultar gráficos: el bloqueo real lo hace el warehouse rechazando las consultas.
- Las pruebas verifican datos y estructura por API; el aspecto de los gráficos se comprueba a ojo en el navegador.
- La seguridad por clínica (roles, filas y SQL Lab) se documenta aparte.
