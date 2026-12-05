# Conjunto de control (contrato 3)

Datos pequeños, inventados y reproducibles, con el resultado esperado calculado a mano. Sirven para comprobar que la extracción, el ETL, el SCD2 y los indicadores funcionan. No son el volumen de la Etapa 2.

Referencia: [`docs/03-etapa2/01-contratos.md`](../../docs/03-etapa2/01-contratos.md), sección 4.

## 1. Archivos

```
datos/control/
├── README.md
├── entrada/                       (forma exacta del contrato 1)
│   ├── clinicas.csv               3 clínicas
│   ├── servicios.csv              8 servicios
│   ├── profesionales_lote1.csv    6 profesionales (foto del lote 1)
│   ├── profesionales_lote2.csv    6 profesionales (foto del lote 2)
│   ├── citas_lote1.csv            20 filas (carga inicial)
│   └── citas_lote2.csv            12 filas (incremental)
└── esperado/                      (estado tras cargar los dos lotes)
    ├── hechos.csv                 23 citas
    ├── dim_profesional.csv        7 versiones
    └── indicadores.csv            8 combinaciones clínica-mes
```

| Lote | `batch_id` | Tipo | Ventana |
| --- | --- | --- | --- |
| 1 | `lote_20261120T000000Z` | `initial` | hasta 2026-11-20T00:00:00Z (inclusive) |
| 2 | `lote_20261202T000000Z` | `incremental` | (2026-11-20T00:00:00Z, 2026-12-02T00:00:00Z] |

Los `id` de las citas son `a9a9a9a9-0000-4000-8000-0000000000NN`; abajo se citan solo como `#NN`. Los UUID de clínicas, servicios y profesionales siguen el patrón de la semilla de la Etapa 1.

## 2. Clínicas

| Clínica | Prefijo | Zona horaria |
| --- | --- | --- |
| Demo | `aaaa…` | America/Costa_Rica (UTC−6) |
| Norte | `bbbb…` | America/Costa_Rica (UTC−6) |
| Sur | `cccc…` | America/Bogota (UTC−5) |

## 3. Qué prueba cada caso

| Escenario | Citas | Resultado esperado |
| --- | --- | --- |
| Los cinco estados | #01–#28 | Los cinco aparecen en `hechos.csv` |
| Tres clínicas, varias especialidades | todas | Medicina general, Pediatría, Ginecología y Odontología |
| Reprogramación | #05 → #06 (Demo), #27 → #28 (Sur) | Dos filas por reprogramación; la nueva guarda `cita_original_id` |
| Duplicado dentro del lote | #01 aparece dos veces en el lote 1 | Una sola fila; cuenta como duplicado |
| Relectura en otro lote | #11 reaparece en el lote 2 con la misma versión | Duplicado; no cambia nada |
| Versión obsoleta | #25 llega en el lote 2 con versión 1 (`booked`) y ya está aplicada la 2 (`attended`) | Obsoleto; queda `attended` |
| Actualización por versión mayor | #06 y #08 (versión 1 → 2) | Quedan `attended` y `cancelled`; la fila se actualiza, no se agrega |
| Inválido: clínica vacía | #91 (lote 1) | Cuarentena `CLINICA_NULA` |
| Inválido: estado desconocido | #92 (lote 1, estado `confirmed`) | Cuarentena `ESTADO_DESCONOCIDO` |
| Inválido: fin antes de inicio | #93 (lote 2) | Cuarentena `FIN_ANTES_DE_INICIO` |
| Dimensión inexistente | #94 (lote 2, profesional `c9c9…0009`) | Cuarentena `PROFESIONAL_INEXISTENTE` |
| SCD2 | Dr. Mora: Pediatría → Medicina general el 2026-11-25T15:00:00Z | Dos versiones; #03, #05, #06 y #08 (creadas antes) conservan Pediatría; #09 (creada el 2026-11-26) toma Medicina general |
| Frontera de mes por zona horaria | #16 (Norte) y #26 (Sur), ambas a 2026-12-01T05:30:00Z | Norte (UTC−6): 2026-11, el 30 de noviembre a las 23:30. Sur (UTC−5): 2026-12, el 1 de diciembre a las 00:30 |
| Partición nueva por lote | #27, #28 | Aparecen las particiones 2027-01 y 2027-02 |
| Denominador cero | Ver sección 6 | Indicador `NULL` (celda vacía) |
| Meses sin datos de un estado | Demo 2026-12, Norte 2026-12, Sur 2027-01 y 2027-02 | `NULL` donde el denominador es 0 |

## 4. Métricas esperadas por lote

Se cumple `leidos = invalidos + duplicados + obsoletos + aplicados` y `aplicados = nuevos + actualizados`.

| Ejecución | leídos | inválidos | duplicados | obsoletos | aplicados | nuevos | actualizados |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Lote 1 | 20 | 2 (#91, #92) | 1 (#01) | 0 | 17 | 17 | 0 |
| Lote 2 | 12 | 2 (#93, #94) | 1 (#11) | 1 (#25) | 8 | 6 | 2 (#06, #08) |
| Repetir el lote 2 | 12 | 2 | 9 | 1 | 0 | 0 | 0 |

- Lote 2, nuevos: #09, #15, #16, #26, #27 y #28. Actualizados: #06 y #08.
- Al repetir el lote 2, los 8 registros ya aplicados pasan a ser duplicados (8) más #11 (9). Los hechos y los indicadores no cambian.
- Después del lote 1 hay 17 hechos; después del lote 2, 23 (17 + 6 nuevos).

### Cuarentena esperada

| Lote | Cita | Código |
| --- | --- | --- |
| 1 | #91 | `CLINICA_NULA` |
| 1 | #92 | `ESTADO_DESCONOCIDO` |
| 2 | #93 | `FIN_ANTES_DE_INICIO` |
| 2 | #94 | `PROFESIONAL_INEXISTENTE` |

Repetir el lote 2 no agrega filas a `ctl_cuarentena`.

## 5. Estado esperado

### Particiones (`mes_atencion`)

| Después de | Particiones |
| --- | --- |
| Lote 1 | 2026-11, 2026-12 |
| Lote 2 | 2026-11, 2026-12, 2027-01, 2027-02 |

En el lote 2 se reescriben 2026-11 (#06, #08, #16), 2026-12 (#09, #15, #26) y se crean 2027-01 y 2027-02.

### Estados finales (23 citas)

| Estado | Cantidad |
| --- | --- |
| `attended` | 11 |
| `no_show` | 3 |
| `cancelled` | 3 |
| `rescheduled` | 2 |
| `booked` | 4 |

### `dim_profesional`

7 filas: 6 profesionales y una versión extra por el cambio de Mora. Para Mora:

| Especialidad | `vigente_desde` | `vigente_hasta` | `es_actual` |
| --- | --- | --- | --- |
| Pediatría | 1900-01-01T00:00:00Z | 2026-11-25T15:00:00Z | false |
| Medicina general | 2026-11-25T15:00:00Z | 9999-12-31T23:59:59Z | true |

Intervalos semiabiertos: la versión nueva empieza exactamente donde termina la anterior, sin hueco ni solape.

## 6. Indicadores esperados

Fórmulas (ver `docs/03-etapa2/01-contratos.md`, sección 6):

- Ausentismo = `no_show` / (`attended` + `no_show`)
- Cancelación = `cancelled` / (`booked` + `attended` + `no_show` + `cancelled`); no cuenta `rescheduled`
- Anticipación promedio = promedio de horas entre `creada_en` y `atencion_programada`, sin las `rescheduled`

| Clínica | Mes | booked | attended | no_show | cancelled | rescheduled | Ausentismo | Cancelación | Anticipación (h) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Demo | 2026-11 | 0 | 3 | 1 | 2 | 1 | 1/4 = 0,25 | 2/6 = 0,333333 | 870/6 = 145,0 |
| Demo | 2026-12 | 2 | 0 | 0 | 0 | 0 | NULL | 0/2 = 0,0 | 552/2 = 276,0 |
| Norte | 2026-11 | 0 | 5 | 0 | 0 | 0 | 0/5 = 0,0 | 0/5 = 0,0 | 570/5 = 114,0 |
| Norte | 2026-12 | 1 | 0 | 0 | 0 | 0 | NULL | 0/1 = 0,0 | 313,0 |
| Sur | 2026-11 | 0 | 2 | 2 | 1 | 0 | 2/4 = 0,5 | 1/5 = 0,2 | 691/5 = 138,2 |
| Sur | 2026-12 | 0 | 1 | 0 | 0 | 0 | 0/1 = 0,0 | 0/1 = 0,0 | 157,5 |
| Sur | 2027-01 | 0 | 0 | 0 | 0 | 1 | NULL | NULL | NULL |
| Sur | 2027-02 | 1 | 0 | 0 | 0 | 0 | NULL | 0/1 = 0,0 | 1703,0 |

Horas de anticipación por cita (sin las reprogramadas):

| Clínica y mes | Citas (horas) |
| --- | --- |
| Demo 2026-11 | #01 167, #02 119, #03 50, #04 146, #06 170, #08 218 |
| Demo 2026-12 | #07 359, #09 193 |
| Norte 2026-11 | #11 169, #12 49, #13 96,5, #14 97, #16 158,5 |
| Norte 2026-12 | #15 313 |
| Sur 2026-11 | #21 143, #22 142, #23 142, #24 96, #25 168 |
| Sur 2026-12 | #26 157,5 |
| Sur 2027-02 | #28 1703 |


## 7. Cómo se usan

1. **Extractor:** se carga en una base de prueba con los mismos datos y se comprueba que el lote producido coincide con `entrada/` (columnas, tipos, `row_count`).
2. **ETL:** las pruebas convierten `entrada/` a Parquet con el esquema del contrato 1, ejecutan los dos lotes y comparan las tablas con `esperado/` y las métricas de la sección 4. Después repiten el lote 2 y comprueban que nada cambia.
3. **Indicadores y Superset:** se comparan los resultados de las consultas con `esperado/indicadores.csv`.
4. **Pruebas de extremo a extremo:** son el insumo de los criterios CA3 a CA7.

Las comparaciones se hacen por clave de negocio (`appointment_id`, `practitioner_id` + `vigente_desde`, `clinic_id` + `mes_atencion`), nunca por claves sustituyentes.