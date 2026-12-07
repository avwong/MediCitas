# Optimización medida (E2-12): poda de particiones

Componente de Andrés. Código: `spark/jobs/medicitas_etl/optimizacion.py`. Prueba: `tests/etl/test_optimizacion.py`. Mediciones crudas: [`evidencias/`](evidencias/).

## Cuello de botella

La consulta que más se repite en el dashboard es la de los indicadores de **una clínica en un periodo** (contrato, sección 6). Sin partición, el plan de Spark lo muestra así:

```
FileScan parquet [...] PartitionFilters: [], PushedFilters: [..., EqualTo(clinic_id, ...)]
```

`PartitionFilters` está vacío: Spark abre **todos** los archivos de la tabla y descarta las filas de los otros meses después de leerlas. Para pedir un mes lee los 36. El costo crece con la historia acumulada, aunque la pregunta sea siempre sobre un mes.

## Mejora

Particionar `fact_cita` por `mes_atencion`, como ya hace el warehouse ([08-etl-warehouse.md](08-etl-warehouse.md)). El filtro del mes pasa a ser un `PartitionFilters` y Spark solo lista y abre el directorio de ese mes:

```
FileScan parquet [...] PartitionFilters: [isnotnull(mes_atencion), (mes_atencion = 2025-11)], PushedFilters: [..., EqualTo(clinic_id, ...)]
```

Este experimento es además la justificación medida de la partición que pide E2-7.

## Cómo se mide

| Condición | Cómo se controla |
| --- | --- |
| Mismos datos | Las dos variantes se escriben a partir del **mismo** DataFrame: sintético con semilla fija, o el `fact_cita` publicado (`--origen warehouse`) |
| Misma forma física | Igual cantidad de archivos (uno por mes en total). En A cada archivo mezcla meses, como una tabla cargada lote a lote; en B cada archivo vive en el directorio de su mes |
| Misma consulta | La misma SQL de indicadores (conteo por estado, ausentismo, cancelación y anticipación), con la clínica y el mes de más citas: el caso menos favorable para B |
| Mismo hardware y configuración | Una sola sesión de Spark local para las dos variantes |
| Plan estable | AQE desactivado, para que el plan y las métricas del escaneo sean comparables |
| Caché de Spark | `spark.catalog.clearCache()` antes de cada corrida |
| Caché del sistema operativo y calentamiento de la JVM | No se pueden apagar. La primera corrida de cada variante (en frío) se informa aparte y no entra en la estadística, y las corridas se **intercalan** (A, B, B, A, A, B…) para que ambas variantes reciban el mismo calentamiento |
| Repeticiones | `--repeticiones` (5 por defecto; el enunciado pide al menos 3) |
| Equivalencia | Se comparan las filas de resultado de A y B; si difieren, el comando sale con código 1. Una variante más rápida con otro resultado no cuenta |

Por cada corrida se guarda el tiempo y las métricas del nodo de escaneo del plan ejecutado: archivos leídos, bytes leídos y filas que salen del escaneo.

## Ejecución

Con la pila levantada:

```powershell
docker compose --profile experimento run --rm optimizacion --filas 2000000 --semilla 2026 --repeticiones 5
# Sobre el warehouse publicado (después de correr el DAG):
docker compose --profile experimento run --rm optimizacion --origen warehouse --repeticiones 5
```

Imprime el resumen en Markdown y deja `informe.json` (corridas crudas, plan y condiciones) e `informe.md` en `/data/experimentos/particiones/<fecha>/`, dentro del volumen `olap_data`. Para copiarlo a la carpeta del proyecto:

```powershell
[Console]::OutputEncoding = [Text.UTF8Encoding]::new()
docker compose --profile experimento run --rm --entrypoint cat optimizacion /data/experimentos/particiones/<fecha>/informe.json | Set-Content -Encoding utf8 docs/03-etapa2/evidencias/e2-12-<nombre>.json
```

La primera línea hace que PowerShell lea la salida de Docker como UTF-8; sin ella, las tildes del informe llegan rotas (`sint├®ticos`).

Sin Docker: `MEDICITAS_DATA_DIR=<carpeta> PYTHONPATH=spark/jobs python -m medicitas_etl.optimizacion ...`.

## Resultados

### Entorno de desarrollo de Claude (6 de diciembre de 2026)

Linux, 2 vCPU, 7 GB de RAM; Java 21, Python 3.13 y PySpark 3.5.3 en modo `local[2]`. Datos sintéticos: 2 000 000 de citas, semilla 2026, 36 meses y 3 clínicas. Consulta: clínica `aaaaaaaa-…` en `2025-11`. JSON: [`evidencias/e2-12-particiones-sintetico-2M-entorno-claude.json`](evidencias/e2-12-particiones-sintetico-2M-entorno-claude.json).

| Métrica | A: sin partición | B: particionada | B frente a A |
| --- | --- | --- | --- |
| Mediana de 5 corridas | 0,381 s | 0,128 s | **2,98× más rápida** |
| Media ± desvío | 0,375 ± 0,040 s | 0,128 ± 0,013 s | |
| Mínimo / máximo | 0,319 / 0,412 s | 0,113 / 0,147 s | |
| Primera corrida, en frío | 0,667 s | 0,199 s | 3,4× |
| Archivos leídos | 36 | 1 | 36 veces menos |
| Bytes leídos | 92,6 MB | 2,1 MB | 45 veces menos |
| Filas que salen del escaneo | 2 000 000 | 55 555 | 36 veces menos |
| Resultado | igual | igual | equivalentes |

| Corrida | R0 (frío) | R1 | R2 | R3 | R4 | R5 |
| --- | --- | --- | --- | --- | --- | --- |
| A | 0,667 | 0,411 | 0,412 | 0,381 | 0,352 | 0,319 |
| B | 0,199 | 0,147 | 0,120 | 0,131 | 0,113 | 0,128 |

### Pila del proyecto (6 de diciembre de 2026)

Windows, Intel Core i3-9100F a 3,60 GHz (4 núcleos), 15,9 GB de RAM; Docker con 4 CPU y 7,7 GiB. Comando: `docker compose --profile experimento run --rm optimizacion --filas 2000000 --repeticiones 5`, en la imagen de Airflow (Java 21, PySpark 3.5.3, `local[2]`), **con toda la pila de MediCitas levantada**. Mismos datos y misma consulta que la medición anterior. JSON: [`evidencias/e2-12-particiones-sintetico-2M-pila.json`](evidencias/e2-12-particiones-sintetico-2M-pila.json) (se corrigieron las tildes del campo `datos`, que llegaron rotas al copiarlo desde PowerShell).

| Métrica | A: sin partición | B: particionada | B frente a A |
| --- | --- | --- | --- |
| Mediana de 5 corridas | 0,447 s | 0,182 s | **2,46× más rápida** |
| Media ± desvío | 0,584 ± 0,241 s | 0,183 ± 0,035 s | |
| Mínimo / máximo | 0,388 / 0,909 s | 0,129 / 0,225 s | |
| Primera corrida, en frío | 0,602 s | 0,182 s | 3,3× |
| Archivos leídos | 36 | 1 | 36 veces menos |
| Bytes leídos | 92,6 MB | 2,1 MB | 45 veces menos |
| Filas que salen del escaneo | 2 000 000 | 55 555 | 36 veces menos |
| Resultado | igual | igual | equivalentes |

| Corrida | R0 (frío) | R1 | R2 | R3 | R4 | R5 |
| --- | --- | --- | --- | --- | --- | --- |
| A | 0,602 | 0,400 | 0,388 | 0,774 | 0,909 | 0,447 |
| B | 0,182 | 0,129 | 0,182 | 0,225 | 0,179 | 0,202 |

Resultado de la consulta en ambas variantes: 27 982 citas (11 259 atendidas, 8319 reservadas, 2802 ausentes, 2798 canceladas, 2804 reprogramadas); ausentismo 0,199, cancelación 0,111 y anticipación promedio de 361,9 horas.

## Interpretación

- **El ahorro de lectura es lineal en la cantidad de meses:** con 36 meses, B lee una partición de 36. Eso se ve en archivos, bytes y filas, que son métricas deterministas: no cambian entre corridas ni entre máquinas.
- **El tiempo mejora menos (unas 3×) que los bytes (45×)** porque, con este volumen, buena parte de cada consulta es costo fijo: planificar, lanzar el trabajo y agregar. Ese costo es igual en A y en B. Con más historia, o con discos más lentos que la caché de memoria, la diferencia de tiempo crece hacia la de lectura.
- **Calentamiento:** A baja de 0,41 a 0,32 s a lo largo de las corridas (compilación JIT y caché de disco del sistema), y la primera corrida es la más lenta en ambas. Por eso R0 se excluye y las corridas se intercalan.
- **Dispersión:** en el entorno de Claude el desvío fue de 0,04 s en A y 0,01 s en B, chico frente a la diferencia entre medianas (0,25 s). En la pila del proyecto A tuvo dos corridas lentas (0,77 y 0,91 s) y un desvío de 0,24 s: la máquina compartía CPU con Airflow, Superset, Thrift Server y los servicios de la Etapa 1. Por eso la comparación usa la **mediana**, que no se mueve con esos picos. B, que lee 45 veces menos, se vio mucho menos afectada (desvío 0,035 s).
- **Reproducibilidad:** las dos máquinas leyeron exactamente los mismos archivos, bytes y filas, y obtuvieron la misma relación de tiempos (2,5–3×). Los tiempos absolutos cambian con el hardware y la carga; la reducción de lectura no.
- **Caché:** las corridas calientes leen del caché de páginas del sistema operativo, no del disco. Mide CPU y decodificación de Parquet, que es lo que paga una consulta repetida del dashboard. En frío la ventaja fue de 3,4×.

## Límites

- Datos sintéticos con meses uniformes; en el warehouse real los meses tienen tamaños distintos y la ganancia depende del mes consultado.
- Una sola máquina, Spark en modo local y tiempos absolutos de décimas de segundo, sensibles a otros procesos de la máquina.
- La poda ayuda a las consultas que filtran por mes. Una consulta sobre toda la historia lee todo en ambas variantes, y una partición muy fina (por día) generaría archivos diminutos, por eso se eligió mes ([08-etl-warehouse.md](08-etl-warehouse.md#decisiones)).
