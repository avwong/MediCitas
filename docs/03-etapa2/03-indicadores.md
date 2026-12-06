# Indicadores en Spark SQL

Los cuatro indicadores del enunciado (E2-9) se calculan con Spark SQL sobre el warehouse. Las fórmulas oficiales están en [`01-contratos.md`](01-contratos.md), sección 6; este documento describe cómo se implementaron, qué representa cada uno y cómo se prueban.

## 1. Dónde están

| Archivo | Indicador |
| --- | --- |
| `superset/consultas/01_citas_por_estado.sql` | a) Cantidad de citas por estado y periodo |
| `superset/consultas/02_ausentismo.sql` | b) Tasa de ausentismo |
| `superset/consultas/03_cancelacion.sql` | c) Tasa de cancelación |
| `superset/consultas/04_anticipacion.sql` | d) Anticipación promedio de las reservas |
| `tests/indicadores/test_indicadores.py` | Pruebas contra `datos/control/esperado/indicadores.csv` |

Las consultas leen `fact_cita`, `dim_clinica`, `dim_profesional` y `dim_servicio` por nombre, sin vistas temporales, de modo que corren igual sobre el warehouse registrado en Hive Metastore y sobre las tablas de prueba.

## 2. Forma de las consultas

Cada consulta devuelve una fila por clínica y mes de atención, y además los desgloses por profesional y por servicio. La columna `nivel` indica por qué se agrupó:

| `nivel` | Una fila por | Columnas con valor |
| --- | --- | --- |
| `clinica` | clínica y mes | `clinic_id`, `clinica`, `mes_atencion` |
| `profesional` | clínica, mes y profesional | además `practitioner_id`, `profesional` |
| `servicio` | clínica, mes y servicio | además `service_id`, `servicio` |

Se usa `GROUPING SETS`, así el hecho se recorre una sola vez para los tres niveles. Para filtrar basta una condición sobre `clinic_id`, `mes_atencion` y `nivel`.

Un profesional con varias versiones del SCD2 se cuenta como uno solo: se agrupa por `practitioner_id` y se muestra el nombre de su versión más reciente. Si se agrupara por clave sustituta, el mismo profesional aparecería partido en dos filas por cada cambio de especialidad.

## 3. Qué representa cada indicador

| Indicador | Fórmula | Columnas |
| --- | --- | --- |
| a) Citas por estado | Conteo por estado; `rescheduled` es un estado independiente | `booked`, `attended`, `no_show`, `cancelled`, `rescheduled`, `total` |
| b) Ausentismo | `no_show` / (`attended` + `no_show`) | `ausentes`, `denominador`, `ausentismo` |
| c) Cancelación | `cancelled` / (`booked` + `attended` + `no_show` + `cancelled`); no cuenta `rescheduled` | `canceladas`, `denominador`, `cancelacion` |
| d) Anticipación | Promedio de horas entre creación y atención programada, sin las `rescheduled` | `horas_total`, `citas_base`, `anticipacion_promedio_horas` |

Las razones van en el intervalo [0, 1]; el dashboard las muestra como porcentaje.

### Denominador en cero

Si el denominador es 0 el resultado es `NULL` ("sin datos"), nunca 0: la división se escribe como `numerador / NULLIF(denominador, 0)`. Un `0` solo aparece cuando hay citas en el denominador y ninguna cuenta en el numerador. En el conjunto de control, Demo 2026-12 tiene ausentismo `NULL` (no hubo atendidas ni ausentes) y Norte 2026-11 tiene ausentismo `0,0` (cinco atendidas, ninguna ausente).

### Numerador y denominador por separado

Una razón no se puede promediar entre periodos o clínicas. Por eso cada consulta devuelve también el numerador y el denominador (o la suma y la cantidad); el dashboard calcula la razón de varios periodos como `SUM(numerador) / SUM(denominador)`.

## 4. Limitaciones

- Se analiza el último estado confirmado de cada cita, no el historial de cambios.
- Una cita `booked` puede ser futura o estar pendiente de cierre; el indicador de cancelación la cuenta en el denominador.
- La anticipación de una cita nacida de una reprogramación usa su propia fecha de creación, no la de la cita original.
- No se calcula ocupación de agenda: requiere un modelo de capacidad que esta etapa no incluye.
- Los indicadores reflejan la última carga completada, no el tiempo real.

## 5. Cómo se prueban

```powershell
docker compose -f tests/indicadores/docker-compose.yml run --rm --build pruebas-indicadores
```

La tabla de hechos de prueba sale de `datos/control/esperado/hechos.csv`, a la que se le agregan las claves sustitutas con los nombres y relaciones del contrato 2. Las consultas se ejecutan tal como están en `superset/consultas/`.

| Prueba | Qué demuestra |
| --- | --- |
| `test_citas_por_estado_coincide_con_el_esperado` | Los conteos por estado de las 8 combinaciones clínica-mes coinciden con el CSV |
| `test_reprogramada_es_un_estado_independiente` | `rescheduled` no se suma a `cancelled` |
| `test_ausentismo_coincide_y_denominador_cero_es_nulo` | Valores esperados y `NULL` en los 4 periodos con denominador 0 |
| `test_cancelacion_coincide_y_excluye_reprogramadas` | Valores esperados y `NULL` cuando solo hay reprogramadas |
| `test_anticipacion_coincide_y_sin_citas_es_nulo` y `test_la_anticipacion_ignora_las_reprogramadas` | Promedios esperados, sin contar las reprogramadas |
| `test_desglose_por_profesional_calculado_a_mano` y `test_desglose_por_servicio_calculado_a_mano` | Resultados de un profesional y de un servicio calculados a mano |
| `test_los_desgloses_suman_el_total_de_la_clinica` | Los desgloses suman el total de cada clínica y mes |
| `test_cada_nivel_solo_trae_su_propio_nombre` | En `clinica` no hay profesional ni servicio, y cada nivel trae solo su propio nombre |
| `test_un_profesional_con_dos_versiones_aparece_una_sola_vez` | El cambio de especialidad no parte al profesional en dos filas |
| `test_un_periodo_vacio_no_devuelve_filas` y `test_filtrar_por_clinica_no_incluye_otras` | Un periodo sin datos no devuelve filas y el filtro por clínica no mezcla otras |

Para confirmar que las pruebas detectan errores, se alteraron temporalmente las consultas: se envolvió el ausentismo en `coalesce(..., 0)` y se incluyó `rescheduled` en el denominador de la cancelación. Fallaron `test_ausentismo_coincide_y_denominador_cero_es_nulo`, `test_cancelacion_coincide_y_excluye_reprogramadas` y `test_desglose_por_profesional_calculado_a_mano`.

Las pruebas comparan por clave de negocio (`clinic_id` y `mes_atencion`), nunca por claves sustitutas, y aceptan una diferencia de 1e-6 porque el CSV esperado redondea a seis decimales.
