---
name: probar-scd2
description: Verifica la dimensión SCD tipo 2 dim_profesional y su uso en fact_cita (intervalos, es_actual, idempotencia, caso Dr. Mora) contra el conjunto de control. Úsalo cuando se pida probar, validar o depurar el SCD2.
argument-hint: "[ruta de dim_profesional / hechos a validar]"
allowed-tools: Read Grep Glob Bash(python *)
---

# Probar el SCD2 de `dim_profesional`

Reglas: `docs/03-etapa2/01-contratos.md` §3.1 (regla 4) y §3.2. Datos: `datos/control/esperado/dim_profesional.csv` (7 filas) y `hechos.csv`.

## Invariantes a comprobar sobre `$ARGUMENTS`

1. **Intervalos semiabiertos** `[vigente_desde, vigente_hasta)`: por `practitioner_id`, sin solapes ni huecos (el `vigente_hasta` de una versión = `vigente_desde` de la siguiente).
2. Primera versión: `vigente_desde = 1900-01-01T00:00:00Z`.
3. Versión vigente: `vigente_hasta = 9999-12-31T23:59:59Z` y `es_actual = true`; **exactamente una** por profesional.
4. Un cambio de `especialidad` cierra la versión vigente en `practitioners.updated_at` y abre otra en ese instante. Cambiar solo el `nombre` sobrescribe la vigente (no crea versión).
5. Idempotencia: aplicar el mismo cambio otra vez no crea versión (siguen 7 filas tras repetir el lote 2).
6. Un cambio con `updated_at` anterior a la versión vigente se ignora (límite declarado, sin correcciones retroactivas).
7. El hecho usa **`creada_en`** para elegir la versión, y el estado de la cita no la mueve a la versión actual.

## Caso de control (Dr. Mora)

- Pediatría `[1900-01-01, 2026-11-25T15:00:00Z)`, `es_actual=false`; Medicina general `[2026-11-25T15:00:00Z, 9999-12-31T23:59:59Z)`, `es_actual=true`.
- Citas #03, #05, #06 y #08 (creadas antes del cambio) conservan **Pediatría**; #09 (creada 2026-11-26) toma **Medicina general**. Los ids son `a9a9a9a9-0000-4000-8000-0000000000NN`.

## Pasos

1. Lee el README del control (§3 y §5) y los CSV esperados.
2. Valida cada invariante con un script de Python **temporal** (scratch, no en el repo) sobre el resultado a evaluar; compara por `practitioner_id` + `vigente_desde`, no por `profesional_sk`.
3. Informe en español: invariante, veredicto, evidencia (filas concretas). No modifiques datos de control ni el contrato.
