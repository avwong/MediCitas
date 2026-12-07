# Matriz requisito–prueba–evidencia de la Etapa 2

Relaciona cada requisito (E2-n), criterio de aceptación (CAn) y el módulo de SCD tipo 2 con la prueba automatizada que lo cubre, cómo prepararla, qué resultado se espera y dónde queda la evidencia. La trazabilidad de la Etapa 1 (RFn e invariantes) está en [`../02-pruebas/03-trazabilidad.md`](../02-pruebas/03-trazabilidad.md).

Todas las pruebas usan datos sintéticos. Los resultados esperados del conjunto de control están calculados a mano en [`datos/control/README.md`](../../datos/control/README.md) y no se modifican para ajustar una implementación.

## 1. Requisitos E2

| Requisito | Prueba | Preparación | Resultado esperado | Evidencia |
| --- | --- | --- | --- | --- |
| E2-1 Datos de origen | `tests/extract/test_extract.py::test_historical_schema_privacy_and_full_dimensions`, `tests/origen/run.sh` | [05-origen-extraccion.md](05-origen-extraccion.md) | Esquema del contrato, versión monotónica por cita, sin columnas prohibidas; backfill correcto de las citas históricas | Salida de ambas pruebas; contrato en [01-contratos.md](01-contratos.md) |
| E2-2 Selección incremental y punto de control | `test_new_modified_rescheduled_and_rollback`, `test_timestamp_ties_across_chunks_and_exclusive_lower_bound`, `test_late_commit_and_late_rollback`, `test_writes_after_barrier_wait_and_appear_in_next_batch`, `test_lock_timeout_does_not_advance` | Igual | Cambios en citas existentes, empates y confirmaciones tardías sin huecos; el punto de control no avanza ante un fallo | Pruebas con PostgreSQL real; descripción en [05-origen-extraccion.md](05-origen-extraccion.md) |
| E2-3 Lotes recuperables | `test_process_kill_during_write_before_publish_and_after_publish`, `test_recover_initial_publication_without_checkpoint`, `test_corrupt_pending_publication_cannot_advance_checkpoint`, `test_bad_manifest_missing_file_corruption_and_broken_chain_fail_closed`, `test_z_pyspark_reads_real_parquet_including_empty_batch` | Igual | Un lote incompleto no cuenta como listo; la recuperación no pierde ni duplica; PySpark lee el Parquet real | Pruebas con matado real del proceso |
| E2-4 Carga inicial e incremental | `tests/etl/test_etl_control.py::test_dos_lotes_reproducen_el_resultado_esperado` (lote inicial y luego incremental, con el inicial omitido por estar `COMPLETADO`); `scripts/verify-warehouse.ps1` (incrementales reales desde la API) | `docker compose -f tests/etl/docker-compose.yml run --rm --build pruebas-etl`; pila levantada para el script | Las 23 citas de `hechos.csv` tras los dos lotes; en la pila, cada cambio de la API llega en el lote siguiente sin recargar todo | [08-etl-warehouse.md](08-etl-warehouse.md), sección de pruebas |
| E2-5 Transformaciones con PySpark | `test_metricas_por_lote_y_cuarentena`, `test_version_atrasada_no_revierte_el_estado`, `test_repetir_el_lote_2_no_cambia_nada`, `test_conteo_distinto_al_manifiesto_se_rechaza` | Igual | Esquema explícito, cuarentena con los 4 códigos esperados, deduplicación entre ejecuciones (9 duplicados al repetir el lote 2) y una versión vieja que no revierte el estado | [08-etl-warehouse.md](08-etl-warehouse.md) |
| E2-6 DAG de Airflow | `tests/airflow/test_airflow.py` (12 pruebas: estructura, selectores, ejecución manual y programada, reproceso por lote y por periodo, reintento real, una ejecución activa, recuperación) | [06-airflow.md](06-airflow.md), sección de pruebas aisladas | Tareas distinguibles, dependencias que propagan el fallo, reintentos y reproceso sin tocar el crudo | [06-airflow.md](06-airflow.md) y [07-entorno-reproducible.md](07-entorno-reproducible.md) |
| E2-7 Warehouse | `test_dos_lotes_reproducen_el_resultado_esperado`, `test_scd2_y_dimensiones`; `CA1 reinicio` de `scripts/verify-warehouse.ps1` | `docker compose -f tests/etl/docker-compose.yml run --rm --build pruebas-etl`; pila levantada | Estrella con claves sustitutas estables, `dim_fecha` en dos roles, particiones por mes de atención en la zona de la clínica (2026-11 a 2027-02), tablas consultables por nombre desde una sesión nueva | [08-etl-warehouse.md](08-etl-warehouse.md), [10-optimizacion.md](10-optimizacion.md) (justificación medida de la partición) |
| E2-8 Actualizaciones idempotentes | `test_repetir_el_lote_2_no_cambia_nada`, `test_reintentar_la_carga_reconoce_la_publicacion`, `test_publicacion_interrumpida_queda_bloqueada_y_se_recupera` (4 puntos de caída), `test_caida_antes_de_bloquear_no_cambia_lo_visible`; `CA2` y `CA4` de `scripts/verify-warehouse.ps1` | Igual | Una cancelación actualiza la misma fila; repetir un lote no agrega citas; la reprogramación conserva las dos identidades; solo se reconstruyen las particiones afectadas; ante una caída las consultas quedan bloqueadas hasta completar | [08-etl-warehouse.md](08-etl-warehouse.md), protocolo de publicación |
| E2-9 Indicadores | `tests/indicadores/test_indicadores.py` (17 pruebas), `tests/e2e/test_dashboard_superset.py` (7 pruebas) | `docker compose -f tests/indicadores/docker-compose.yml run --rm --build pruebas-indicadores`; pila de Superset arriba y variables de `.env` | Los cuatro indicadores coinciden con `datos/control/esperado/indicadores.csv`; denominador cero llega como sin datos; el dashboard muestra los mismos valores | [03-indicadores.md](03-indicadores.md) y [04-dashboard-superset.md](04-dashboard-superset.md) |
| E2-10 Aislamiento y privacidad | `tests/origen/run.sh` (privilegios ETL), `tests/rendimiento/test_generate.py::test_actual_etl_role_cannot_read_synthetic_patients`, `tests/e2e/test_seguridad_superset.py` | Cada una en su guía | Los roles ETL no leen pacientes ni notas; las cuentas de clínica no ven datos ajenos | [05-origen-extraccion.md](05-origen-extraccion.md), [09-seguridad-superset.md](09-seguridad-superset.md) |
| E2-11 Ejecución local | Arranque con `.env.example` (pila completa por `COMPOSE_FILE=docker-compose.olap.yml`), `scripts/verify-olap-isolated.ps1`, `tests/infra/check.py`, `docker-compose.superset.yml` con `superset/docker-init.sh` | [07-entorno-reproducible.md](07-entorno-reproducible.md) y [04-dashboard-superset.md](04-dashboard-superset.md) | Arranque desde cero, persistencia tras recrear contenedores, importación automática del dashboard | Mediciones registradas en ambas guías |
| E2-12 Optimización medida | `tests/etl/test_optimizacion.py`; `docker compose --profile experimento run --rm optimizacion --filas 2000000 --repeticiones 5` | [10-optimizacion.md](10-optimizacion.md) | Mismo resultado en las dos variantes; la particionada poda (36 archivos frente a 1, 45 veces menos bytes) | Informe y JSON crudos en [`evidencias/`](evidencias/) |

## 2. Criterios de aceptación

| Criterio | Prueba | Resultado esperado | Evidencia |
| --- | --- | --- | --- |
| CA1 Instalación limpia | `scripts/verify-warehouse.ps1` (`CA1 reinicio`); `scripts/verify-olap-isolated.ps1` | Tras reiniciar Hive Metastore y Spark Thrift Server, una sesión nueva consulta las mismas tablas sin reconstruir vistas | [08-etl-warehouse.md](08-etl-warehouse.md), [07-entorno-reproducible.md](07-entorno-reproducible.md) |
| CA2 Recorrido real | `scripts/verify-warehouse.ps1` (`CA2 crear`, `CA2 cancelar`, `CA2 sin duplicados`, `CA2 reprogramación`, `CA2 reprogramación sin fusionar`) | Crear y cancelar desde la API cambia el warehouse al correr el DAG; la reprogramación concilia las dos identidades | [08-etl-warehouse.md](08-etl-warehouse.md) |
| CA3 Repetición | `test_repetir_el_lote_2_no_cambia_nada`, `test_reintentar_la_carga_reconoce_la_publicacion` | Ejecutar dos veces el mismo lote deja iguales hechos, dimensiones y control | [08-etl-warehouse.md](08-etl-warehouse.md) |
| CA4 Recuperación (extracción) | `test_process_kill_during_write_before_publish_and_after_publish`, `test_concurrent_runs_fail_without_touching_checkpoint`, `test_late_commit_and_late_rollback` | Interrumpir la escritura de un lote no pierde cambios ni deja listo un archivo incompleto | [05-origen-extraccion.md](05-origen-extraccion.md) |
| CA4 Recuperación (publicación) | `test_publicacion_interrumpida_queda_bloqueada_y_se_recupera`, `test_caida_antes_de_bloquear_no_cambia_lo_visible`; `scripts/verify-warehouse.ps1` (`CA4 bloqueo tras matar load`, `CA4 recuperación`, con `kill -9` real) | Mientras la publicación queda a medias las consultas se rechazan; la recuperación la completa sin que desaparezca ninguna cita ajena al lote | [08-etl-warehouse.md](08-etl-warehouse.md) |
| CA5 Calidad y orden | `test_metricas_por_lote_y_cuarentena`, `test_version_atrasada_no_revierte_el_estado` | Los inválidos quedan en cuarentena con su motivo; la versión 1 de #25 no revierte su estado `attended` | [08-etl-warehouse.md](08-etl-warehouse.md) |
| CA6 Conciliación | `test_citas_por_estado_coincide_con_el_esperado`, `test_ausentismo_coincide_y_denominador_cero_es_nulo`, `test_cancelacion_coincide_y_excluye_reprogramadas`, `test_anticipacion_coincide_y_sin_citas_es_nulo`, `test_un_periodo_vacio_no_devuelve_filas`; en Superset, `test_los_indicadores_del_dataset_coinciden_con_el_esperado` | Los cuatro indicadores coinciden con el conjunto de control, incluidos periodos vacíos y denominadores nulos | [03-indicadores.md](03-indicadores.md) |
| CA7 Aislamiento | `tests/e2e/test_seguridad_superset.py` (15 pruebas) | Con cuentas restringidas, parámetros o `WHERE` manipulados, consultas de dataset y caché no revelan otra clínica; SQL Lab bloqueado; sin acceso a tablas base | [09-seguridad-superset.md](09-seguridad-superset.md) |
| CA8 Regresión de Etapa 1 | `scripts/verify-p1.sh` o `scripts/verify-p1-isolated.ps1`: `go test`, `go vet` y las ocho suites (API, Agenda, citas y carrera de reserva, fugas entre clínicas, privilegios, RLS, auditoría inmutable, entrega del relay) | Todas pasan | Resultado de la ejecución en la sección 4 |

## 3. Módulo de SCD tipo 2 (dimensión de profesional)

Prueba: `tests/scd2/test_dim_profesional.py` (16 pruebas). Preparación y diseño en [02-scd2-profesional.md](02-scd2-profesional.md).

```powershell
docker compose -f tests/scd2/docker-compose.yml run --rm --build pruebas-scd2
```

| Propiedad exigida | Prueba |
| --- | --- |
| Una versión por profesional y cambio de especialidad modelado | `test_carga_inicial_una_version_por_profesional`, `test_mora_tiene_dos_versiones_consecutivas`, `test_coincide_con_el_esperado` |
| Intervalos sin solapes ni huecos, una sola versión actual | `test_sin_solapes_ni_huecos`, `test_una_sola_version_actual_por_profesional`, `test_frontera_exacta_del_cambio` |
| Claves sustitutas únicas y estables | `test_claves_sustitutas_unicas_y_estables` |
| Idempotencia: repetir el cambio o el lote no crea versiones | `test_repetir_el_cambio_no_crea_otra_version`, `test_repetir_varias_veces_el_lote_inicial` |
| Una foto vieja no revierte el cambio | `test_una_foto_vieja_no_revierte_el_cambio` |
| Cada cita conserva su versión histórica y actualizar su estado no la mueve | `test_cada_cita_conserva_su_version_historica`, `test_actualizar_el_estado_no_mueve_la_cita_de_version` |
| Parquet y reconstrucción sin cambiar claves | `test_ciclo_completo_con_parquet` |
| Casos límite (nombre, profesional nuevo, ausente en la foto) | `test_cambio_de_nombre_no_genera_version`, `test_profesional_nuevo_en_un_lote_posterior`, `test_profesional_que_no_viene_en_la_foto_se_conserva` |

Con el pipeline completo (OLTP → DAG → warehouse → Spark Thrift Server): `tests/scd2_etl/test_scd2_en_el_warehouse.py` (3 pruebas), descrita en la sección 6 de [02-scd2-profesional.md](02-scd2-profesional.md).

```powershell
python -m pytest tests/scd2_etl -v -p no:cacheprovider
```

| Propiedad exigida | Prueba |
| --- | --- |
| Primera carga: una versión vigente desde 1900-01-01 hasta 9999-12-31 y la cita la usa | `test_1_primera_carga_crea_una_version_y_la_cita_la_usa` |
| El cambio de especialidad en el OLTP abre una versión nueva en el instante exacto del cambio, sin solapes ni huecos | `test_2_el_cambio_abre_una_version_y_cada_cita_conserva_la_suya` |
| La cita anterior al cambio conserva la versión 1 aunque luego se cancele; la posterior toma la versión 2 | `test_2_el_cambio_abre_una_version_y_cada_cita_conserva_la_suya` |
| Claves sustitutas estables entre ejecuciones del DAG | `test_2_el_cambio_abre_una_version_y_cada_cita_conserva_la_suya`, `test_3_repetir_el_cambio_y_el_lote_no_crea_versiones_ni_mueve_citas` |
| Repetir el cambio y el lote no crea versiones ni mueve citas | `test_3_repetir_el_cambio_y_el_lote_no_crea_versiones_ni_mueve_citas` |

## 4. Resultados obtenidos

Ejecuciones del 6 de diciembre de 2026 sobre Windows con Docker Desktop.

| Conjunto | Resultado |
| --- | --- |
| SCD2 (`pruebas-scd2`) | 16 aprobadas |
| SCD2 con el pipeline completo (`tests/scd2_etl`) | 3 aprobadas (tres ejecuciones reales del DAG, 11 min 24 s) |
| Indicadores (`pruebas-indicadores`) | 17 aprobadas |
| Superset (`tests/e2e`, dashboard, exportación y seguridad) | 28 aprobadas |
| Etapa 1 (`verify-p1.sh`) | `go test`, `go vet` y las ocho suites de integración aprobadas |
| ETL y publicación (`pruebas-etl`) | 15 aprobadas con metastore Derby (13 del ETL y 2 de la optimización); las 13 del ETL también contra un Hive Metastore 2.3.9 real sobre PostgreSQL. |
| Pila real (`scripts/verify-warehouse.ps1`) | 8 de 8 comprobaciones de CA1, CA2 y CA4 en la máquina del grupo |
| Optimización (E2-12) en la máquina del grupo | Resultados iguales; mediana 2,46 veces menor; 36 frente a 1 archivo leído |

Para comprobar que las pruebas detectan errores se alteraron temporalmente las consultas de indicadores y el SCD2; los fallos observados están descritos en [03-indicadores.md](03-indicadores.md) y [02-scd2-profesional.md](02-scd2-profesional.md).
