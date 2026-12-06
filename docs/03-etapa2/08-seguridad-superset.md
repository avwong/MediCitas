# Seguridad de Superset

Aislamiento entre clínicas en el dashboard (CA7): cada cuenta de clínica solo ve sus propios datos en gráficos, datasets y caché, no puede ejecutar SQL libre y no tiene acceso directo a las tablas base del warehouse. Las fórmulas y el dashboard están en [`03-indicadores.md`](03-indicadores.md) y [`04-dashboard-superset.md`](04-dashboard-superset.md).

## 1. Qué se crea

Todo lo crea `superset/seguridad.py`, que `superset/docker-init.sh` ejecuta después de importar el dashboard. Es idempotente: repetirlo no duplica roles, reglas ni usuarios.

| Elemento | Nombre | Detalle |
| --- | --- | --- |
| Rol | `clinica_demo`, `clinica_norte`, `clinica_sur` | Lista cerrada de permisos de solo lectura |
| Regla RLS | `rls_clinica_<clínica>` | Tipo `Regular`, cláusula `clinic_id = '<uuid de la clínica>'`, sobre el dataset `indicadores_citas`, aplicada solo a su rol |
| Usuario | `clinica.demo`, `clinica.norte`, `clinica.sur` | Una cuenta por clínica con su rol; la contraseña sale de `SUPERSET_CLINICA_<CLÍNICA>_PASSWORD` en el entorno |

La cuenta administradora (`SUPERSET_ADMIN_USER`) no tiene regla RLS y ve todas las clínicas.

## 2. Cómo se aísla cada capa

### Gráficos y datasets: RLS

Superset añade la cláusula de la regla a **toda** consulta que el rol haga contra `indicadores_citas`, venga del dashboard, de un filtro nativo o de una petición directa a la API. Pedir otra clínica, varias clínicas o inyectar un `WHERE` o una métrica SQL no salta la regla: la cláusula se agrega con `AND` a lo que se envíe.

### Sin SQL libre

El rol no tiene los permisos de SQL Lab ni de ejecución de SQL (`can_sql_json`, `can_execute_sql_query`, `can_csv`, `can_explore`, `can_explore_json`) ni los menús de SQL Lab, Bases de datos y Datasets. El rol se arma con una lista cerrada (lista blanca) de permisos de lectura de dashboards, gráficos y datasets, más los que el dashboard necesita para cargar (consultar datos, estado de filtros, menú). Al terminar, `seguridad.py` comprueba que ninguno de los permisos prohibidos quedó en el rol y falla si alguno está.

### Sin acceso a tablas base

El rol solo puede leer los datasets `indicadores_citas` y `ctl_estado_dw`. Si en Superset existe un dataset distinto de esos dos, `seguridad.py` aborta: así nadie queda con acceso a `fact_cita` o a las dimensiones por una conexión que se registró por error. La tabla `ctl_estado_dw` no tiene datos de clínicas, solo el estado y la hora de la última carga.

### Caché

La clave de caché de Superset incluye las reglas RLS que aplican a quien consulta, por lo que una respuesta guardada para una clínica no se sirve a otra. La tarjeta de última carga no se cachea (`cache_timeout = -1`); el resto usa el TTL de `SUPERSET_CACHE_TTL` (60 s por defecto).

## 3. Cómo se prueban

Requieren la pila levantada (`docker compose -f docker-compose.superset.yml up -d`) y las variables de `.env` en el entorno.

```powershell
python -m pytest tests/e2e/test_seguridad_superset.py -v -p no:cacheprovider
```

Las pruebas inician sesión con cada cuenta y consultan la API de Superset como lo haría el navegador. Los resultados esperados salen de `datos/control/esperado/indicadores.csv`.

| Prueba | Qué demuestra |
| --- | --- |
| `test_los_graficos_solo_traen_la_clinica_de_la_cuenta` | Cada cuenta solo recibe filas de su clínica |
| `test_los_indicadores_de_la_cuenta_coinciden_con_su_esperado` | Los valores de cada cuenta coinciden con el CSV de control |
| `test_el_desglose_por_profesional_tampoco_filtra_otras_clinicas` | Los niveles de desglose también respetan la regla |
| `test_filtrar_por_la_clinica_ajena_no_devuelve_filas` | Pedir otra clínica da vacío |
| `test_pedir_varias_clinicas_devuelve_solo_la_propia` | Pedir varias devuelve solo la propia |
| `test_una_clausula_where_manipulada_no_salta_la_regla` | Un `WHERE` inyectado no amplía el alcance |
| `test_una_metrica_o_columna_sql_manipulada_no_salta_la_regla` | Una métrica o columna SQL a medida tampoco |
| `test_ctl_estado_dw_no_trae_datos_de_clinicas` | La tarjeta de última carga no expone datos de clínicas |
| `test_la_cache_no_mezcla_cuentas` | La respuesta cacheada de una cuenta no se sirve a otra |
| `test_sql_lab_esta_bloqueado` | SQL Lab y la ejecución de SQL responden denegado |
| `test_no_puede_ver_ni_editar_conexiones_datasets_ni_reglas` | Sin acceso a conexiones, datasets ni reglas RLS |
| `test_solo_ve_los_datasets_expuestos_nunca_las_tablas_base` | Solo ve los dos datasets expuestos |
| `test_una_tabla_base_registrada_por_la_administradora_sigue_fuera_de_alcance` | Un dataset base creado a propósito no queda accesible |
| `test_no_ve_otros_dashboards` | No lista dashboards ajenos |
| `test_si_puede_abrir_su_dashboard` | Su dashboard sigue funcionando |

## 4. Alcance

- El aislamiento por RLS depende de que `indicadores_citas` conserve la columna `clinic_id`; el consumo de datos de una clínica nueva requiere agregar su rol y su regla en `CLINICAS` de `seguridad.py`.
- La cuenta administradora ve todo y debe usarse solo para operar la pila.
- Las contraseñas de las cuentas salen del entorno; ninguna está en el repositorio.
- Las pruebas verifican el comportamiento por la API; que un permiso prohibido no esté en el rol se comprueba al inicializar, en `seguridad.py`.
