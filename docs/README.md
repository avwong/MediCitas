# Documentación de MediCitas

Índice de la documentación. Los textos de cada documento son los originales; solo se dividieron por tema para que sea más fácil navegar y buscar. La numeración de las secciones (1 a 5 del diseño, 1 a 4 de las pruebas) se conserva.

## Diseño (`01-diseno/`)

| Documento | Qué contiene |
|---|---|
| [00-introduccion.md](01-diseno/00-introduccion.md) | Presentación del documento de diseño y tabla de estado por sección. |
| [01-modelo-datos.md](01-diseno/01-modelo-datos.md) | Sección 1.1 y 1.2: visión general y diagramas entidad-relación (tenancy, agenda, expediente, auditoría). |
| [02-normalizacion-indices.md](01-diseno/02-normalizacion-indices.md) | Secciones 1.3 a 1.5: normalización hasta 3FN, desnormalizaciones deliberadas e índices por especialidad (medición). |
| [03-diccionario-datos.md](01-diseno/03-diccionario-datos.md) | Sección 1.6: diccionario de datos de `tenancy_db`, `agenda_db`, `expediente_db` y `audit_db`. |
| [04-multitenancy.md](01-diseno/04-multitenancy.md) | Sección 2: estrategias consideradas, decisión, compromisos y RLS en `agenda_db`. |
| [05-arquitectura.md](01-diseno/05-arquitectura.md) | Sección 3: servicios, invariantes, identidad y autorización, consistencia entre servicios. |
| [06-seguridad-bd.md](01-diseno/06-seguridad-bd.md) | Sección 4: perfiles de PostgreSQL, aislamiento entre bases y auditoría append-only. |
| [07-concurrencia-cache.md](01-diseno/07-concurrencia-cache.md) | Sección 5: nivel de aislamiento, candados, ciclo de vida de la cita, disponibilidad y caché. |

## Pruebas (`02-pruebas/`)

| Documento | Qué contiene |
|---|---|
| [01-verificacion-unitarias.md](02-pruebas/01-verificacion-unitarias.md) | Secciones 1 y 2: verificación completa con un comando, pruebas unitarias y comprobaciones estáticas. |
| [02-integracion.md](02-pruebas/02-integracion.md) | Sección 3 (3.1 a 3.8): pruebas de integración contra la pila real. |
| [03-trazabilidad.md](02-pruebas/03-trazabilidad.md) | Sección 4: qué prueba cubre cada requisito funcional y cada invariante. |

## Etapa 2 (`03-etapa2/`)

Empezar por [00-arquitectura-y-entrega.md](03-etapa2/00-arquitectura-y-entrega.md): arquitectura, versiones, arranque, cambios respecto de la Etapa 1 y entregables. El diagrama editable está en [`diagramas/etapa2-arquitectura.excalidraw`](../diagramas/etapa2-arquitectura.excalidraw).

| Documento | Qué contiene |
|---|---|
| [00-arquitectura-y-entrega.md](03-etapa2/00-arquitectura-y-entrega.md) | Arquitectura implementada, versiones y puertos, arranque, recursos, cambios respecto de la Etapa 1 y dónde está cada entregable. |
| [01-contratos.md](03-etapa2/01-contratos.md) | Contratos de datos de la Etapa 2 (OLAP): lote crudo, warehouse, conjunto de control, cambios en el OLTP e indicadores. |
| [02-scd2-profesional.md](03-etapa2/02-scd2-profesional.md) | Dimensión de profesional con SCD tipo 2: reglas aplicadas, límites y pruebas. |
| [03-indicadores.md](03-etapa2/03-indicadores.md) | Los cuatro indicadores en Spark SQL: fórmulas, denominador nulo, desgloses, límites y pruebas. |
| [04-dashboard-superset.md](03-etapa2/04-dashboard-superset.md) | Dashboard de Superset: gráficos, filtros, última carga, caché, importación automática y ejecución. |
| [05-origen-extraccion.md](03-etapa2/05-origen-extraccion.md) | Versionado y roles ETL, extracción histórica/incremental, corte consistente, Parquet, recuperación, comandos y pruebas aisladas con PySpark. |
| [06-airflow.md](03-etapa2/06-airflow.md) | DAG, selección y reproceso, reintentos, métricas, ejecución real y conexión con los jobs de Spark. |
| [07-entorno-reproducible.md](03-etapa2/07-entorno-reproducible.md) | Arranque, persistencia, verificación aislada y evidencia de arranque y volumen. |
| [08-etl-warehouse.md](03-etapa2/08-etl-warehouse.md) | ETL con PySpark, warehouse en Hive, publicación recuperable por particiones, Thrift Server, comandos y pruebas (incluidas CA1, CA2 y CA4 sobre la pila real). |
| [09-seguridad-superset.md](03-etapa2/09-seguridad-superset.md) | Seguridad de Superset: roles por clínica, RLS, sin SQL Lab, sin tablas base y pruebas CA7. |
| [10-optimizacion.md](03-etapa2/10-optimizacion.md) | Optimización medida (E2-12): poda de particiones por mes, condiciones, resultados e interpretación. |
| [11-trazabilidad-etapa2.md](03-etapa2/11-trazabilidad-etapa2.md) | Matriz requisito–prueba–evidencia de la Etapa 2: E2, CA y SCD tipo 2 con su preparación y resultado. |
| [Generador de rendimiento](../datos/rendimiento/README.md) | Volumen, semilla, periodos, carga sintética aislada y reproducción de mediciones. |

`01-contratos.md` va en `03-etapa2/` y no en `01-diseno/` porque pertenece a otra etapa del proyecto (OLAP), que tiene sus propios documentos (ETL, warehouse, Superset); así `01-diseno/` queda solo con el OLTP. El conjunto de control está descrito en [`datos/control/README.md`](../datos/control/README.md).

## Si buscas X, ve a Y

| Si buscas… | Ve a |
|---|---|
| Diagramas ER de una tabla o servicio | [01-modelo-datos.md](01-diseno/01-modelo-datos.md) |
| Por qué se normalizó o desnormalizó algo | [02-normalizacion-indices.md](01-diseno/02-normalizacion-indices.md) |
| Medición de índices por especialidad | [02-normalizacion-indices.md](01-diseno/02-normalizacion-indices.md) (sección 1.5) |
| Columnas, tipos y restricciones de una tabla | [03-diccionario-datos.md](01-diseno/03-diccionario-datos.md) |
| Cómo se aíslan las clínicas (I5), RLS | [04-multitenancy.md](01-diseno/04-multitenancy.md) |
| Qué servicios existen y qué hace cada uno | [05-arquitectura.md](01-diseno/05-arquitectura.md) |
| Roles/perfiles de PostgreSQL, auditoría inmutable | [06-seguridad-bd.md](01-diseno/06-seguridad-bd.md) |
| Doble reserva, candados, deadlocks, aislamiento | [07-concurrencia-cache.md](01-diseno/07-concurrencia-cache.md) |
| Caché de disponibilidad, Redis, invalidación | [07-concurrencia-cache.md](01-diseno/07-concurrencia-cache.md) (sección 5.6) |
| Cómo ejecutar todas las pruebas | [01-verificacion-unitarias.md](02-pruebas/01-verificacion-unitarias.md) |
| Qué demuestra cada prueba de integración | [02-integracion.md](02-pruebas/02-integracion.md) |
| Qué prueba cubre el requisito RFn o el invariante In | [03-trazabilidad.md](02-pruebas/03-trazabilidad.md) |
| Arquitectura de la Etapa 2, arranque y entregables | [03-etapa2/00-arquitectura-y-entrega.md](03-etapa2/00-arquitectura-y-entrega.md) |
| Formato del lote crudo, warehouse, indicadores (OLAP) | [03-etapa2/01-contratos.md](03-etapa2/01-contratos.md) |
| Historial de versiones del profesional (SCD2) | [03-etapa2/02-scd2-profesional.md](03-etapa2/02-scd2-profesional.md) |
| Fórmulas y consultas de los indicadores | [03-etapa2/03-indicadores.md](03-etapa2/03-indicadores.md) |
| Dashboard, filtros, caché y cómo levantar Superset | [03-etapa2/04-dashboard-superset.md](03-etapa2/04-dashboard-superset.md) |
| Roles, RLS y aislamiento entre clínicas en Superset | [03-etapa2/09-seguridad-superset.md](03-etapa2/09-seguridad-superset.md) |
| Cómo se transforma, valida y publica el warehouse; recuperación | [03-etapa2/08-etl-warehouse.md](03-etapa2/08-etl-warehouse.md) |
| Qué prueba cubre cada requisito E2 y criterio CA | [03-etapa2/11-trazabilidad-etapa2.md](03-etapa2/11-trazabilidad-etapa2.md) |
| Experimento de rendimiento de Spark (E2-12) | [03-etapa2/10-optimizacion.md](03-etapa2/10-optimizacion.md) |
| Datos de control y resultados esperados | [../datos/control/README.md](../datos/control/README.md) |
