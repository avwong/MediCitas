---
name: conciliar-indicadores
description: Concilia los indicadores calculados (CSV, consulta Spark SQL o salida del dashboard) contra datos/control/esperado/indicadores.csv y las fórmulas de docs/03-etapa2/01-contratos.md §6. Úsalo cuando se pida verificar ausentismo, cancelación, anticipación o citas por estado.
argument-hint: "[ruta del CSV o resultado a comparar]"
allowed-tools: Read Grep Glob Bash(python *)
---

# Conciliar indicadores contra el conjunto de control

Compara `$ARGUMENTS` con `datos/control/esperado/indicadores.csv`. Contexto: `datos/control/README.md` (§6) y `docs/03-etapa2/01-contratos.md` (§6).

## Fórmulas (las razones van en [0, 1])

- Ausentismo = `no_show` / (`attended` + `no_show`); `NULL` si el denominador es 0.
- Cancelación = `cancelled` / (`booked` + `attended` + `no_show` + `cancelled`); **excluye** `rescheduled`; `NULL` si el denominador es 0.
- Anticipación promedio = promedio de `anticipacion_horas` de las citas con estado distinto de `rescheduled`; `NULL` si no hay citas.
- `rescheduled` es un estado independiente en el conteo por estado.

## Pasos

1. Lee `datos/control/esperado/indicadores.csv` (columnas: `clinic_id, mes_atencion, booked, attended, no_show, cancelled, rescheduled, ausentismo, cancelacion, anticipacion_promedio_horas`).
2. Lee el resultado a comparar. Si falta `$ARGUMENTS`, pregunta de dónde sale; no lo inventes.
3. Compara por clave de negocio (`clinic_id` + `mes_atencion`), **nunca por claves sustituyentes**.
   - Conteos: igualdad exacta.
   - Razones y promedios: tolerancia 1e-6 (el esperado de cancelación usa 6 decimales).
   - Celda vacía en el esperado = `NULL` en el resultado; un `0` ahí es un error.
4. Hay 8 combinaciones clínica-mes esperadas. Reporta filas faltantes, sobrantes y diferencias.
5. Si hay diferencias, intenta explicarlas con el README del control: frontera de mes por zona horaria (#16 Norte → 2026-11 y #26 Sur → 2026-12), reprogramaciones (#05→#06, #27→#28), versión obsoleta (#25), duplicados, cuarentena (#91–#94).
6. Para comprobar una cifra a mano usa `datos/control/esperado/hechos.csv` (23 citas) y un script de Python **temporal** en el directorio de scratch, no en el repo.

## Salida

Tabla en español: clínica, mes, indicador, esperado, obtenido, veredicto; luego causa probable de cada diferencia. No modifiques `esperado/`: si crees que el esperado está mal, repórtalo como hallazgo.
