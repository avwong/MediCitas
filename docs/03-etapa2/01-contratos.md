# Contratos de datos — MediCitas, Etapa 2 (OLAP)

## 0. Qué es este documento

MediCitas es un sistema de gestión de citas para clínicas. La Etapa 1 es su base transaccional (OLTP); la Etapa 2 agrega una capa analítica (OLAP) que extrae los datos por lotes, los transforma con PySpark, los guarda como un esquema en estrella en Parquet registrado en Hive Metastore y los muestra en un dashboard de Superset.

Un contrato fija la forma exacta de los datos que pasan de un componente a otro: nombres de columnas, tipos, rutas y formato de los archivos. Así cada componente se puede construir y probar con datos de prueba sin esperar a los demás.

| # | Contrato | Lo produce | Lo consume | Sección |
| --- | --- | --- | --- | --- |
| 1 | Lote crudo de la extracción | El extractor | El ETL | 2 |
| 2 | Warehouse dimensional | El ETL | Los indicadores, el SCD2 y el dashboard | 3 |
| 3 | Conjunto de control | Datos de prueba | Todos los componentes | 4 |
| 4 | Convenciones | — | Todos los componentes | 1 |

Principios:

- El contrato dice **qué** se entrega, no **cómo** se implementa. El diseño interno de cada componente (corte consistente, publicación de particiones, SCD2) se documenta junto a ese componente.
- Un contrato cambia solo mediante una nueva versión, registrada en el historial de la sección 8.
- El conjunto de control (`datos/control/`) es la referencia para comprobar el cumplimiento de los contratos 1 y 2.

## 1. Convenciones (contrato 4)

### 1.1 Datos

| Tema | Regla |
| --- | --- |
| Zona horaria | Todo timestamp crudo y almacenado va en **UTC**. La fecha y el mes de atención se calculan en la zona horaria de la clínica (`clinics.timezone`). |
| Nombres | La capa cruda conserva los nombres del OLTP (inglés). El warehouse usa español, `snake_case` y sin tildes. |
| Estados de la cita | `booked`, `attended`, `no_show`, `cancelled`, `rescheduled`, tal como en el OLTP. El dashboard los muestra con etiquetas en español; el warehouse no. |
| Identificadores | UUID en minúsculas, almacenados como texto. |
| Nulos | Un valor ausente es `NULL` en Parquet y celda vacía en los CSV. Nunca una cadena como `"null"` ni un cero engañoso. |
| Privacidad | No se extrae ni se guarda en la capa analítica ninguna identificación, contacto, nota clínica ni `patient_id`. Solo datos sintéticos. |

### 1.2 Volúmenes y rutas

Todos los servicios del pipeline montan el mismo volumen persistente en `/data`.

| Ruta | Contenido | Escribe |
| --- | --- | --- |
| `/data/raw/` | Lotes crudos completos (contrato 1) | Extractor |
| `/data/state/` | Punto de control de la extracción | Extractor |
| `/data/staging/` | Zona de preparación de la publicación | ETL |
| `/data/warehouse/<tabla>/` | Tablas Parquet del warehouse (contrato 2) | ETL |

### 1.3 Acceso a las bases operativas

| Elemento | Valor |
| --- | --- |
| Servidor | `postgres:5432` (solo dentro de la red de Compose; no se publica al host) |
| Bases | `agenda_db` (citas, profesionales, servicios, especialidades, clínicas) y `tenancy_db` (nombre de la clínica) |
| Roles | `agenda_etl` y `tenancy_etl`, de solo lectura y con permisos mínimos (sección 5) |
| Variables de entorno | `AGENDA_ETL_DB_PASSWORD`, `TENANCY_ETL_DB_PASSWORD` (definidas en `.env.example`) |

### 1.4 Códigos de cuarentena

Un registro inválido no se descarta: va a `ctl_cuarentena` con uno de estos códigos. Si un registro incumple varias reglas, se registra la **primera** de la lista, en este orden:

| Orden | Código | Regla incumplida |
| --- | --- | --- |
| 1 | `ID_NULO` | `id` vacío |
| 2 | `CLINICA_NULA` | `clinic_id` vacío |
| 3 | `ESTADO_DESCONOCIDO` | `status` fuera de los cinco estados |
| 4 | `FECHA_INVALIDA` | `starts_at`, `ends_at` o `created_at` ausente o ilegible |
| 5 | `FIN_ANTES_DE_INICIO` | `ends_at` no es posterior a `starts_at` |
| 6 | `VERSION_INVALIDA` | `version` ausente o menor que 1 |
| 7 | `CLINICA_INEXISTENTE` | La clínica no está en `clinics` del lote |
| 8 | `PROFESIONAL_INEXISTENTE` | El profesional no está en `practitioners` del lote |
| 9 | `SERVICIO_INEXISTENTE` | El servicio no está en `services` del lote |

### 1.5 Organización del repositorio

| Componente | Carpetas |
| --- | --- |
| Extracción y orquestación | `extract/`, `airflow/`, `migrations/agenda/` (migración nueva), `docker-compose.airflow.yml` |
| ETL y warehouse | `spark/jobs/`, `warehouse/ddl/`, `docker-compose.warehouse.yml` |
| Indicadores, SCD2 y dashboard | `superset/`, `tests/e2e/`, `docker-compose.superset.yml` |
| Documentación y datos de prueba | `docs/`, `datos/` |

Los archivos de Compose de cada componente se unen al archivo principal con `include`.

## 2. Contrato 1: lote crudo

Lo produce el extractor y lo lee el ETL.

### 2.1 Estructura en el volumen

```
/data/raw/batch_id=<batch_id>/
    appointments/part-*.parquet
    clinics/part-*.parquet
    practitioners/part-*.parquet
    services/part-*.parquet
    _MANIFEST.json            <- lo último que se escribe
```

- `batch_id` tiene la forma `lote_<corte UTC>`, por ejemplo `lote_20261120T000000Z`. Ordenados alfabéticamente quedan en orden cronológico.
- El extractor escribe en `/data/raw/_tmp/<batch_id>/`, valida y recién entonces renombra la carpeta a `batch_id=<batch_id>`. Un lote sin `_MANIFEST.json` con `status = COMPLETE` **no existe** para el ETL.
- Un lote completo no se modifica ni se borra: se conserva para auditoría y reprocesamiento.

### 2.2 Manifiesto

Ejemplo (corresponde al lote 2 del conjunto de control, ver sección 4):

```json
{
  "batch_id": "lote_20261202T000000Z",
  "kind": "incremental",
  "window_from": "2026-11-20T00:00:00Z",
  "window_to": "2026-12-02T00:00:00Z",
  "extracted_at": "2026-12-02T00:05:12Z",
  "schema_version": "1",
  "previous_batch_id": "lote_20261120T000000Z",
  "entities": {
    "appointments": {"row_count": 12, "files": ["appointments/part-00000.parquet"]},
    "clinics": {"row_count": 3, "files": ["clinics/part-00000.parquet"]},
    "practitioners": {"row_count": 6, "files": ["practitioners/part-00000.parquet"]},
    "services": {"row_count": 8, "files": ["services/part-00000.parquet"]}
  },
  "status": "COMPLETE"
}
```

| Campo | Tipo | Significado |
| --- | --- | --- |
| `batch_id` | texto | Identificador del lote |
| `kind` | texto | `initial` (carga histórica) o `incremental` |
| `window_from` | timestamp UTC o `null` | Límite inferior **exclusivo**. `null` en el lote inicial |
| `window_to` | timestamp UTC | Corte: límite superior **inclusivo** |
| `extracted_at` | timestamp UTC | Cuándo terminó de escribirse |
| `schema_version` | texto | Versión de este contrato (`"1"`) |
| `previous_batch_id` | texto o `null` | Lote anterior en la cadena |
| `entities.<tabla>.row_count` | entero | Filas escritas; el ETL comprueba que coincida con los archivos |
| `status` | texto | `COMPLETE` solo cuando todo está escrito y validado |

### 2.3 Tablas y columnas

Los tipos son los de Parquet. "Origen" indica la tabla de la que sale cada dato.

**`appointments`** (origen: `agenda_db.appointments`)

| Columna | Tipo | Nulo | Nota |
| --- | --- | --- | --- |
| `id` | texto | no | Identificador de la cita |
| `clinic_id` | texto | no | |
| `practitioner_id` | texto | no | |
| `service_id` | texto | no | |
| `starts_at` | timestamp UTC | no | Inicio programado |
| `ends_at` | timestamp UTC | no | Inicio más la duración del servicio |
| `status` | texto | no | Uno de los cinco estados |
| `rescheduled_from_id` | texto | sí | En una cita nueva por reprogramación, el `id` de la original |
| `created_at` | timestamp UTC | no | |
| `closed_at` | timestamp UTC | sí | Solo en estados finales |
| `version` | entero | no | Empieza en 1 y sube en cada cambio confirmado |
| `updated_at` | timestamp UTC | no | Momento de la última modificación confirmada |

`version` y `updated_at` no existen en el OLTP original: los agrega la migración descrita en la sección 5.

Columnas de `appointments` que **no** se extraen: `patient_id`, `created_by`, `closed_by` y `cancellation_reason` (no son necesarias para los indicadores y pueden identificar personas o contener texto libre).

**`clinics`** (origen: `agenda_db.clinics` y `tenancy_db.clinics`, unidas por `id`)

| Columna | Tipo | Nulo | Nota |
| --- | --- | --- | --- |
| `id` | texto | no | |
| `name` | texto | no | Viene de `tenancy_db`; `agenda_db` no guarda el nombre |
| `timezone` | texto | no | Nombre IANA, por ejemplo `America/Costa_Rica` |

**`practitioners`** (origen: `agenda_db.practitioners` y `agenda_db.specialties`)

| Columna | Tipo | Nulo | Nota |
| --- | --- | --- | --- |
| `id` | texto | no | |
| `clinic_id` | texto | no | |
| `display_name` | texto | no | |
| `specialty` | texto | no | Nombre de la especialidad (`specialties.name`) |
| `active` | booleano | no | |
| `updated_at` | timestamp UTC | no | Momento del último cambio del profesional |

`practitioners.updated_at` no existe en el OLTP original: lo agrega la migración de la sección 5.

**`services`** (origen: `agenda_db.services` y `agenda_db.specialties`)

| Columna | Tipo | Nulo | Nota |
| --- | --- | --- | --- |
| `id` | texto | no | |
| `clinic_id` | texto | no | |
| `name` | texto | no | |
| `duration_minutes` | entero | no | |
| `specialty` | texto | no | Nombre de la especialidad |
| `active` | booleano | no | |

### 2.4 Qué filas contiene un lote

- **`appointments`**
  - Lote inicial: todas las citas con `updated_at <= window_to`.
  - Lote incremental: las citas con `updated_at > window_from` y `updated_at <= window_to`.
  - Trae el **último estado confirmado** de cada cita, no el historial.
- **`clinics`, `practitioners` y `services`:** siempre una **foto completa** de la tabla en el corte, sin filtrar por ventana. Son pequeñas.
- **Un lote puede repetir filas.** Se admiten relecturas: una misma cita puede venir en un lote y otra vez en el siguiente, o llegar una versión más vieja que una ya aplicada. El orden de las filas dentro de un archivo no está garantizado. Por eso el consumidor decide qué aplicar según `version`, no según el orden de llegada.
- La elección del corte, la prevención de huecos por transacciones concurrentes y el avance del punto de control son diseño interno del extractor y se documentan junto a él.

## 3. Contrato 2: warehouse

Lo produce el ETL. Lo consumen los indicadores, el SCD2, el dashboard y las pruebas.

- Base de Hive: `medicitas_dw`. Cada tabla vive en `/data/warehouse/<tabla>/` en formato Parquet y está registrada en Hive Metastore.
- Los consumidores leen los nombres `fact_cita`, `dim_*` y `ctl_*`. El mecanismo que impide ver resultados parciales durante una publicación o recuperación es interno del ETL y debe conservar esos nombres. Si requiere objetos intermedios (por ejemplo vistas), se documentan en este contrato.
- Objetos intermedios: `fact_cita`, `dim_clinica`, `dim_servicio` y `dim_profesional` son **vistas** sobre las tablas físicas `fact_cita_datos`, `dim_clinica_datos`, `dim_servicio_datos` y `dim_profesional_datos`, con las mismas columnas. Fallan con un mensaje claro mientras `ctl_estado_dw` no esté `DISPONIBLE`. `dim_fecha` y las `ctl_*` son tablas. Los consumidores siguen usando los nombres del contrato; el detalle está en [09-etl-warehouse.md](09-etl-warehouse.md).
- Las claves sustituyentes son enteros positivos, asignados en secuencia, **estables** entre cargas y nunca reutilizados. Las pruebas no dependen del valor numérico de una clave: comparan por clave de negocio.

### 3.1 Hecho: `fact_cita`

**Granularidad:** una fila por cita (`clinic_id` + `appointment_id`). Es un snapshot acumulativo: la fila se actualiza cuando la cita cambia de estado; las versiones no generan filas nuevas. Partición: `mes_atencion`.

| Columna | Tipo | Nota |
| --- | --- | --- |
| `appointment_id` | texto | `appointments.id` |
| `clinic_id` | texto | Clave de negocio de la clínica |
| `clinica_sk` | entero | → `dim_clinica` |
| `profesional_sk` | entero | → `dim_profesional`, la versión vigente en `creada_en` |
| `servicio_sk` | entero | → `dim_servicio` |
| `fecha_creacion_sk` | entero | → `dim_fecha`, fecha local de `creada_en` |
| `fecha_atencion_sk` | entero | → `dim_fecha`, fecha local de `atencion_programada` |
| `estado` | texto | Uno de los cinco estados |
| `cita_original_id` | texto | `rescheduled_from_id`; nulo si no nació de una reprogramación |
| `creada_en` | timestamp UTC | `created_at` |
| `atencion_programada` | timestamp UTC | `starts_at` |
| `atencion_termina` | timestamp UTC | `ends_at` |
| `cerrada_en` | timestamp UTC | `closed_at`; nulo mientras la cita está `booked` |
| `anticipacion_horas` | doble | (`atencion_programada` − `creada_en`) en horas, con fracción |
| `version_aplicada` | entero | Versión de la cita que está reflejada en la fila |
| `lote_id` | texto | Último lote que modificó la fila |
| `cargado_en` | timestamp UTC | Cuándo se aplicó |
| `mes_atencion` | texto | `AAAA-MM`, mes de `atencion_programada` en la zona de la clínica. **Columna de partición** |

Reglas del hecho:

1. **Orden por versión.** Un registro entrante se aplica solo si su `version` es **mayor** que `version_aplicada`. Si es igual es un *duplicado* y si es menor es *obsoleto*; en ambos casos no cambia nada.
2. **Repetir un lote no cambia el resultado.** Aplicar dos veces el mismo lote deja los hechos y los indicadores iguales.
3. **La reprogramación conserva ambas citas.** La original queda en `rescheduled`; la nueva es otra fila con `cita_original_id` apuntando a ella. Nunca se unen en una sola.
4. **El profesional no se mueve.** `profesional_sk` se fija con la versión de la dimensión vigente en `creada_en`. Cambiar el estado de la cita no la pasa a la versión actual del profesional.
5. **Dimensión faltante.** Si la clínica, el profesional o el servicio no existen, el registro va a cuarentena (`*_INEXISTENTE`); no se inserta con una clave "desconocida". Se reprocesa cuando la dimensión exista.

### 3.2 Dimensiones

**`dim_clinica`** (SCD tipo 1: se sobrescribe)

| Columna | Tipo |
| --- | --- |
| `clinica_sk` | entero |
| `clinic_id` | texto |
| `nombre` | texto |
| `zona_horaria` | texto |

**`dim_servicio`** (SCD tipo 1)

| Columna | Tipo |
| --- | --- |
| `servicio_sk` | entero |
| `service_id` | texto |
| `clinic_id` | texto |
| `nombre` | texto |
| `duracion_minutos` | entero |
| `especialidad` | texto |
| `activo` | booleano |

**`dim_profesional`** (SCD tipo 2 sobre `especialidad`)

| Columna | Tipo | Nota |
| --- | --- | --- |
| `profesional_sk` | entero | Una clave por **versión** |
| `practitioner_id` | texto | Clave de negocio |
| `clinic_id` | texto | |
| `nombre` | texto | Se sobrescribe en la versión vigente |
| `especialidad` | texto | Atributo que genera versiones nuevas al cambiar |
| `vigente_desde` | timestamp UTC | Inicio, **inclusivo** |
| `vigente_hasta` | timestamp UTC | Fin, **exclusivo** |
| `es_actual` | booleano | Verdadero en una sola versión por profesional |

Reglas del SCD2:

- **Intervalos semiabiertos** `[vigente_desde, vigente_hasta)`. Los de un mismo `practitioner_id` no se solapan ni dejan huecos.
- **Primera versión** de un profesional: `vigente_desde = 1900-01-01T00:00:00Z`, para que cubra citas creadas antes de que el sistema lo conociera.
- **Versión vigente:** `vigente_hasta = 9999-12-31T23:59:59Z` y `es_actual = true`.
- **Cambio de especialidad:** la versión vigente se cierra (`vigente_hasta` = `practitioners.updated_at` del cambio, `es_actual = false`) y se abre otra con `vigente_desde` igual a ese instante.
- **Instante de negocio:** el hecho usa `creada_en` para elegir la versión.
- **Idempotencia:** repetir el mismo cambio no crea otra versión.
- **Límite declarado:** no se resuelven correcciones retroactivas del historial. Un cambio con `updated_at` anterior a la versión vigente se ignora.

**`dim_fecha`** (estática)

| Columna | Tipo | Nota |
| --- | --- | --- |
| `fecha_sk` | entero | `AAAAMMDD`, por ejemplo `20261121` |
| `fecha` | fecha | |
| `anio` | entero | |
| `mes` | entero | 1 a 12 |
| `dia` | entero | |
| `dia_semana` | entero | 1 = lunes … 7 = domingo |
| `anio_mes` | texto | `AAAA-MM` |

Cubre del 2020-01-01 al 2035-12-31. Se usa con dos roles: `fecha_creacion_sk` y `fecha_atencion_sk`. La fecha es la **local de la clínica**, no la UTC.

### 3.3 Tablas de control

**`ctl_lote`**: una fila por lote procesado.

| Columna | Tipo |
| --- | --- |
| `lote_id` | texto |
| `tipo` | texto (`initial` / `incremental`) |
| `ventana_desde`, `ventana_hasta` | timestamp UTC |
| `leidos`, `invalidos`, `duplicados`, `obsoletos`, `nuevos`, `actualizados`, `aplicados` | entero |
| `estado` | texto (`EN_CURSO`, `COMPLETADO`, `FALLIDO`) |
| `iniciado_en`, `terminado_en` | timestamp UTC |

Se cumple siempre `leidos = invalidos + duplicados + obsoletos + aplicados` y `aplicados = nuevos + actualizados`.

**`ctl_cuarentena`**

| Columna | Tipo |
| --- | --- |
| `lote_id` | texto |
| `entidad` | texto |
| `registro_id` | texto |
| `motivo_codigo` | texto (sección 1.4) |
| `motivo_detalle` | texto |
| `registro` | texto (la fila original en JSON) |
| `registrado_en` | timestamp UTC |

Reprocesar un lote no duplica filas: la clave es (`lote_id`, `entidad`, `registro_id`, `motivo_codigo`).

**`ctl_publicacion`**: estado de cada partición durante una publicación.

| Columna | Tipo |
| --- | --- |
| `lote_id` | texto |
| `particion` | texto (`mes_atencion`) |
| `estado` | texto (`PENDIENTE`, `PUBLICADA`) |
| `actualizado_en` | timestamp UTC |

**`ctl_estado_dw`**: una sola fila, que el dashboard muestra como "última actualización".

| Columna | Tipo | Nota |
| --- | --- | --- |
| `estado` | texto | `DISPONIBLE` o `BLOQUEADO` (publicación o recuperación en curso) |
| `ultimo_lote_id` | texto | Último lote **completado** |
| `ultima_carga_terminada_en` | timestamp UTC | |
| `actualizado_en` | timestamp UTC | |

## 4. Contrato 3: conjunto de control

Un conjunto pequeño y reproducible, con resultados esperados que se pueden verificar a mano. Está en `datos/control/` y su descripción completa, con los cálculos, en [`datos/control/README.md`](../../datos/control/README.md).

| Carpeta | Contenido |
| --- | --- |
| `datos/control/entrada/` | CSV con la forma exacta del contrato 1: `clinicas.csv`, `servicios.csv`, `profesionales_lote1.csv`, `profesionales_lote2.csv`, `citas_lote1.csv`, `citas_lote2.csv` |
| `datos/control/esperado/` | Resultado esperado tras cargar los dos lotes: `hechos.csv`, `dim_profesional.csv`, `indicadores.csv` |

- **Dos lotes:** `lote_20261120T000000Z` (inicial) y `lote_20261202T000000Z` (incremental).
- Las pruebas convierten los CSV a Parquet según el contrato 1 y comparan el warehouse con `esperado/`. Los motivos de cuarentena y las métricas por lote están en el README del conjunto de control.
- Las tablas de control (`ctl_*`) se comparan por conteos, no por tiempos.

## 5. Cambios en el OLTP

El contrato exige modificar la base de la Etapa 1 solo en lo siguiente: una migración nueva en `migrations/agenda/` (la `0010`) y cambios en la inicialización de roles.

**`appointments`**

- Se agregan `version INTEGER NOT NULL` y `updated_at TIMESTAMPTZ NOT NULL`.
- Un trigger `BEFORE INSERT OR UPDATE` los mantiene en la misma transacción de negocio: `version = 1` al insertar y `version = OLD.version + 1` al actualizar; `updated_at` con la hora de la modificación.
- Relleno de las filas existentes: `version = 1` si la cita está `booked`, `2` en cualquier otro caso; `updated_at = COALESCE(closed_at, created_at)`.
- El trigger `appointments_guard_update` existente solo compara columnas concretas, así que no se ve afectado.
- Un índice sobre (`updated_at`, `id`) para la selección incremental.
- Las citas no se borran físicamente: la Etapa 1 ya lo cumple (`ON DELETE RESTRICT`).

**`practitioners`**

- Se agrega `updated_at TIMESTAMPTZ NOT NULL`, mantenido por trigger en cada `UPDATE` (relleno: `created_at`). Sin esta columna, la vigencia del SCD2 sería la fecha del lote que detectó el cambio y no la del cambio real.

**Roles** (`deploy/postgres/init-databases.sh` y `.env.example`)

- `agenda_etl`: `SELECT` solo sobre `appointments`, `clinics`, `practitioners`, `services` y `specialties`. Sin acceso a `patients`.
- Las tablas de `agenda_db` tienen RLS y los roles son `NOBYPASSRLS`; sin `app.clinic_id` no ven filas. Cada tabla que lee el ETL tiene una política `FOR SELECT TO agenda_etl USING (true)`. No se usa `BYPASSRLS`.
- `tenancy_etl`: `GRANT SELECT (id, name)` sobre `tenancy_db.clinics`, nada más.
- Las contraseñas se pasan por entorno (`AGENDA_ETL_DB_PASSWORD`, `TENANCY_ETL_DB_PASSWORD`), nunca en el repositorio.

## 6. Indicadores

Se calculan sobre `fact_cita` con Spark SQL, por clínica y por `mes_atencion`, con desglose por profesional o servicio. Las razones se expresan en el intervalo [0, 1]; el dashboard las muestra como porcentaje.

| Indicador | Fórmula | Sin datos |
| --- | --- | --- |
| a) Citas por estado | Cantidad de citas por `estado`; `rescheduled` es un estado independiente | — |
| b) Ausentismo | `no_show` / (`attended` + `no_show`) | `NULL` si el denominador es 0 |
| c) Cancelación | `cancelled` / (`booked` + `attended` + `no_show` + `cancelled`); se excluyen las `rescheduled` | `NULL` si el denominador es 0 |
| d) Anticipación promedio | Promedio de `anticipacion_horas` sobre las citas con estado distinto de `rescheduled`; la cita nueva por reprogramación usa su propia `creada_en` | `NULL` si no hay citas |

Límites que se documentan junto al tablero:

- Se analiza el último estado confirmado de cada cita, no el historial de cambios.
- Una cita `booked` puede ser futura o estar pendiente de cierre; el indicador de cancelación la cuenta en el denominador.
- No se calcula ocupación de agenda: requiere un modelo de capacidad que esta etapa no incluye.

## 7. Decisiones de diseño

Criterios adoptados en este contrato y su motivo.

| Decisión | Motivo |
| --- | --- |
| Omitir `patient_id` de la capa analítica | Se prohíbe copiar identificaciones y contactos de pacientes, y ningún indicador lo necesita |
| Agregar `practitioners.updated_at` | La vigencia del SCD2 debe ser la del cambio real, no la del lote que lo detectó |
| Leer el nombre de la clínica desde `tenancy_db` con un rol limitado (`tenancy_etl`) | `agenda_db` solo guarda `id` y `timezone` |
| Primera versión de un profesional con `vigente_desde = 1900-01-01` | Cubre las citas creadas antes de que el sistema conociera al profesional |
| Dimensión faltante: cuarentena, no "miembro desconocido" | Evita ocultar datos incompletos; el registro se reprocesa cuando la dimensión exista |
| `batch_id` con la forma `lote_<corte UTC>` | Es legible y su orden alfabético es cronológico |