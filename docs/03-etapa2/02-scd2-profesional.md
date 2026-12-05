# Dimensión de profesional con SCD tipo 2

Módulo adicional de la Etapa 2 (grupos de tres). Las reglas de la dimensión están en el contrato: [`01-contratos.md`](01-contratos.md), sección 3.2. Este documento explica cómo se implementó y cómo se prueba.

## 1. Qué problema resuelve

Una cita se analiza por la especialidad que tenía el profesional **cuando se creó la cita**. Si el Dr. Mora pasa de Pediatría a Medicina general el 25 de noviembre, las citas creadas antes siguen contando como Pediatría. Una dimensión que sobrescribe la especialidad (SCD tipo 1) perdería esa historia; por eso se guarda una fila por versión (tipo 2).

## 2. Dónde está

| Archivo | Contenido |
| --- | --- |
| `spark/jobs/scd2_profesional.py` | `aplicar_instantanea(dim_actual, instantanea)`: función pura sobre DataFrames. No lee ni escribe archivos. |
| `tests/scd2/test_dim_profesional.py` | 16 pruebas contra `datos/control/esperado/dim_profesional.csv` |
| `tests/scd2/Dockerfile`, `tests/scd2/docker-compose.yml` | Entorno con Java 17 y PySpark 3.5.3 para correr las pruebas |

La función recibe la dimensión actual (vacía en la primera carga) y la foto completa de `practitioners` de un lote, y devuelve la dimensión nueva. El ETL decide dónde guardar el Parquet y cómo registrarlo en Hive Metastore; el módulo no depende de eso.

## 3. Cómo decide cada profesional

Se compara la foto del lote con la versión vigente (`es_actual = true`):

| Situación | Resultado |
| --- | --- |
| El profesional no está en la dimensión | Primera versión: `vigente_desde = 1900-01-01`, `vigente_hasta = 9999-12-31T23:59:59Z` |
| Misma especialidad | No hay versión nueva; `nombre` y `clinic_id` se sobrescriben |
| Especialidad distinta y `updated_at` posterior al inicio de la versión vigente | Se cierra la vigente con `vigente_hasta = updated_at` y se abre otra con `vigente_desde = updated_at` |
| Especialidad distinta y `updated_at` no posterior | Se ignora (corrección retroactiva, límite declarado) |
| No viene en la foto | Sin cambios |

Las claves sustitutas nuevas son `max(sk) + 1, + 2, …` en orden de (`practitioner_id`, `vigente_desde`). Las existentes nunca cambian.

**Idempotencia:** después de aplicar un cambio, la versión vigente ya tiene la especialidad nueva, así que reaplicar la misma foto cae en el caso "misma especialidad" y no crea nada.

## 4. Límites declarados

- No se resuelven correcciones retroactivas: un cambio con `updated_at` anterior o igual a la versión vigente se ignora.
- Solo `especialidad` genera versiones. El nombre se sobrescribe sin historia.
- Si un profesional cambia dos veces entre dos lotes (A → B → A), solo se ve el estado final del lote; no se reconstruye la versión intermedia porque el extractor entrega el último estado confirmado.
- La ventana que asigna claves usa una sola partición. Es adecuado para una dimensión pequeña y solo recorre las versiones nuevas.

## 5. Cómo se prueba

```powershell
docker compose -f tests/scd2/docker-compose.yml run --rm --build pruebas-scd2
```

| Prueba | Qué demuestra |
| --- | --- |
| `test_coincide_con_el_esperado` | Las 7 versiones coinciden con el CSV calculado a mano |
| `test_sin_solapes_ni_huecos`, `test_una_sola_version_actual_por_profesional` | Intervalos continuos y una sola versión actual |
| `test_claves_sustitutas_unicas_y_estables` | Una clave por versión; las existentes no cambian |
| `test_repetir_el_cambio_no_crea_otra_version` y `test_repetir_varias_veces_el_lote_inicial` | Idempotencia exacta, incluidas las claves |
| `test_una_foto_vieja_no_revierte_el_cambio` | Una foto atrasada no deshace un cambio |
| `test_ciclo_completo_con_parquet` | La dimensión se guarda y se retoma desde Parquet |
| `test_cada_cita_conserva_su_version_historica` | Las 23 citas del control caen en la versión esperada según `created_at` |
| `test_actualizar_el_estado_no_mueve_la_cita_de_version` | #06 y #08 (actualizadas después del cambio) siguen en Pediatría |
| `test_frontera_exacta_del_cambio` | `created_at` igual al cambio pertenece a la versión nueva (inicio inclusivo, fin exclusivo) |

El cruce de referencia de esas dos últimas pruebas vive en el propio archivo de pruebas y es independiente del cruce del ETL. La prueba que compara las asociaciones de los hechos cargados por el ETL con este resultado es una prueba de integración aparte.

Para confirmar que las pruebas detectan errores, se desactivó temporalmente la regla de cierre de versiones (`cambia = F.lit(False)`) y fallaron `test_coincide_con_el_esperado`, `test_mora_tiene_dos_versiones_consecutivas` y `test_cada_cita_conserva_su_version_historica`.
