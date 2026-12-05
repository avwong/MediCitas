### 1.3 Normalización hasta la tercera forma normal

#### Criterio

| Forma | Qué exige | Cómo se comprobó |
|---|---|---|
| **1FN** | Valores atómicos, sin grupos repetidos | Ninguna columna guarda listas. Las relaciones muchos a muchos tienen su propia tabla (`practitioner_services`) |
| **2FN** | Ningún atributo depende de solo una parte de la clave | Se revisó cada tabla con clave compuesta. Hay una excepción deliberada (ver 1.4) |
| **3FN** | Ningún atributo no clave depende de otro atributo no clave | Se escribieron las dependencias funcionales de cada tabla y se buscó si un atributo no clave determina a otro |

#### Caso trabajado: las especialidades

Es el paso de normalización que se hizo sobre el esquema original (migración `0003_specialties`).

**Antes.** `services` y `practitioners` guardaban `specialty` como texto libre:

```
services(id, clinic_id, name, duration_minutes, specialty, ...)
practitioners(id, clinic_id, display_name, specialty, ...)
```

El nombre de una especialidad es un hecho sobre la especialidad, no sobre el servicio ni sobre el profesional. Guardarlo en cada fila provoca anomalías:

| Anomalía | Ejemplo |
|---|---|
| **Actualización** | Corregir "Pediatria" a "Pediatría" obliga a modificar todas las filas de `services` y `practitioners` que lo repiten. Si se olvida una, queda inconsistente |
| **Inserción** | No existe una especialidad sin un servicio o profesional que la use |
| **Borrado** | Eliminar el único servicio de una especialidad hace desaparecer la especialidad |
| **Inconsistencia** | "Medicina general" y "medicina general" se tratan como dos especialidades distintas |

Esto es una **dependencia transitiva**: `servicio → especialidad → nombre de la especialidad`. Viola la 3FN.

**Después.** El nombre vive una sola vez en su propia tabla y las demás referencian su identificador:

```
specialties(id, clinic_id, name)              -- único por (clinic_id, lower(name))
services(id, clinic_id, ..., specialty_id)    -- FK compuesta (clinic_id, specialty_id)
practitioners(id, clinic_id, ..., specialty_id)
```

Qué se ganó:

- El nombre depende de la clave de `specialties`, y nada más.
- La unicidad sin distinguir mayúsculas elimina la inconsistencia.
- La comparación "el servicio requiere la especialidad del profesional" (RF4) se hace por identificador y no por texto.
- La llave foránea compuesta impide asignar la especialidad de otra clínica (I5).

Qué se sacrificó: las consultas de lectura necesitan un `JOIN` con `specialties` para mostrar el nombre. Es un costo pequeño, porque la unión es por clave y está cubierta por índice.

#### Análisis por tabla

La columna "Determinantes" lista las claves candidatas. Todas las demás columnas dependen únicamente de ellas.

**Tenancy**

| Tabla | Determinantes | Veredicto |
|---|---|---|
| `roles` | `code` | 3FN. La descripción depende solo del código. Separar la tabla evita repetir la descripción en cada usuario |
| `clinics` | `id`, `identifier` | 3FN |
| `users` | `id`, `keycloak_subject`, `username` | 3FN. `role_code` referencia a `roles`, en lugar de guardar la descripción del rol |

**Agenda**

| Tabla | Determinantes | Veredicto |
|---|---|---|
| `clinics` | `id` | 3FN. Es una proyección de la clínica de Tenancy (ver 1.4) |
| `specialties` | `id`, `(clinic_id, lower(name))` | 3FN |
| `services` | `id`, `(clinic_id, name)` | 3FN. La especialidad se referencia por `specialty_id` |
| `practitioners` | `id`, `user_id`, `user_subject` | 3FN. `user_id` y `user_subject` son claves candidatas entre sí, no una dependencia transitiva |
| `practitioner_services` | `(practitioner_id, service_id)` | 1FN y 3FN, con una **excepción de 2FN deliberada**: `clinic_id` depende solo de una parte de la clave (ver 1.4) |
| `patients` | `id`, `(clinic_id, identification)` | 3FN. El contacto (teléfono, correo, dirección) depende del paciente, no de otro atributo |
| `schedules` | `id` | 3FN. Cada fila es un bloque de atención; una restricción de exclusión impide que dos bloques del mismo profesional se solapen en un día |
| `blocks` | `id` | 3FN |
| `appointments` | `id` | 3FN, con una **excepción deliberada**: `ends_at` se deriva de `starts_at` y de la duración del servicio (ver 1.4) |
| `audit_outbox` | `event_id` | Excepción deliberada: `resource_type` y `source_service` se derivan de `action` (ver 1.4) |
| `audit_outbox_delivered` | `event_id` | 3FN |

**Expediente**

| Tabla | Determinantes | Veredicto |
|---|---|---|
| `clinical_notes` | `id`, `(clinic_id, appointment_id)` | Excepción deliberada: `patient_id` y `practitioner_subject` se derivan de la cita (ver 1.4) |
| `audit_outbox`, `audit_outbox_delivered` | Igual que en Agenda | Igual que en Agenda |

**Auditoría**

| Tabla | Determinantes | Veredicto |
|---|---|---|
| `audit_log` | `event_id` | Excepción deliberada: `resource_type` y `source_service` se derivan de `action` (ver 1.4) |

### 1.4 Desnormalizaciones deliberadas

El enunciado exige documentar cada desnormalización con su motivo. Estas son todas las que existen:

| # | Dónde | Qué se repite o se deriva | Motivo | Cómo se mantiene consistente |
|---|---|---|---|---|
| 1 | `practitioner_services.clinic_id` | Depende de `practitioner_id` (y de `service_id`), o sea de parte de la clave. Viola 2FN | Permite que las dos llaves foráneas sean **compuestas** `(clinic_id, id)`, y así el motor impide asociar un profesional con un servicio de otra clínica (I5) | Las dos llaves foráneas compuestas obligan a que el `clinic_id` coincida con el del profesional y con el del servicio |
| 2 | `agenda.clinics.timezone` | Copia del `timezone` de `tenancy.clinics` | Agenda necesita la zona horaria de cada clínica para calcular horarios, disponibilidad y agenda del día sin llamar a Tenancy en cada consulta | Tenancy es la fuente de verdad y la proyecta a Agenda al crear la clínica (saga con compensación). Esa ruta interna es idempotente |
| 3 | `tenancy.users.role_code` | Copia del rol de realm de Keycloak | Tenancy muestra y filtra usuarios por rol sin consultar a Keycloak | Keycloak es la fuente de verdad. Tenancy lo actualiza después de Keycloak en cada cambio de rol |
| 4 | `clinical_notes.patient_id` y `practitioner_subject` | Se derivan de la cita (`appointment_id`), que vive en Agenda | Expediente debe autorizar ("solo el profesional de la cita") y auditar sin llamar a Agenda en cada lectura. Los datos se toman del contexto verificado de la cita en el momento de escribir la nota | Se escriben una sola vez, junto con la nota, y la nota no se modifica (el rol de la aplicación solo tiene `SELECT` e `INSERT`) |
| 5 | `audit_log` y `audit_outbox`: `resource_type` y `source_service` | Se derivan de `action` | La bitácora es un registro **inmutable** de hechos. Guardar el valor evita una tabla de acciones y un `JOIN` en cada consulta de auditoría | La migración fija con `CHECK` qué combinaciones son válidas, y el contrato del evento lo asigna el escritor del outbox |
| 6 | `audit_log.actor_username` y `audit_outbox.actor_username` | Copia del nombre de usuario en el momento del evento | La bitácora conserva quién actuó aunque el usuario cambie o se dé de baja. La identidad estable es `actor_subject` | Es una instantánea de solo escritura, que el trigger de inmutabilidad impide modificar |
| 7 | `audit_outbox.patient_id`, `clinic_id` (sin llave foránea) | Referencia lógica a `patients` | El outbox es append-only y no debe depender de que el paciente exista ni bloquear su escritura. En Expediente el mismo campo referencia a una base distinta | La aplicación escribe el evento dentro de la misma transacción que la operación sobre el paciente |
| 8 | `appointments.ends_at` | Se deriva de `starts_at` y de `services.duration_minutes` | Las restricciones de exclusión de I1 e I2 necesitan el intervalo completo en la propia fila. Además fija la duración en el momento de reservar: si después cambia la duración del servicio, las citas ya reservadas conservan la suya | Un trigger lo calcula al insertar e ignora el valor que envíe la aplicación; otro trigger impide modificarlo después (I4) |

> **Nota.** Los motivos de las filas 3 a 7 se leyeron de las migraciones y de los comentarios del código de Tenancy, Expediente y Auditoría, que no son de quien escribe este documento. Conviene confirmarlos con quien los diseñó antes de defenderlos.

### 1.5 Índices por especialidad: medición

La migración `0003` crea dos índices sobre `(clinic_id, specialty_id)`: `idx_services_specialty` en `services` e `idx_practitioners_specialty` en `practitioners`. Su comentario dice que sirven para buscar por especialidad y para validar que un servicio requiere la especialidad del profesional (RF4). Se midió si eso es cierto.

**Cómo se midió.** En `agenda_db`, dentro de una transacción que se deshace al terminar, con `EXPLAIN (ANALYZE)` y `ANALYZE` previo. El conjunto de datos de la primera consulta es de una clínica con 5.000 servicios y 1.500 profesionales; el del borrado, 100 clínicas con 53.191 servicios y 20.570 profesionales. Cada plan se comparó con y sin los índices (`DROP INDEX` dentro de la misma transacción). Es una sola ejecución por caso, así que sirve para el orden de magnitud y no para una cifra exacta.

| Consulta | Con los índices | Sin los índices | Qué muestra |
|---|---|---|---|
| Listar el catálogo de una clínica (`ListServices`), 5.000 servicios | 10,0 ms, recorrido secuencial y `Hash Join` | 10,2 ms, el mismo plan | No usa el índice: lee toda la clínica, y para eso el recorrido secuencial es lo mejor |
| Asociar servicios a un profesional (`insertPractitionerServices`) | 0,190 ms | 0,093 ms | No ayuda: `id = ANY(...)` es mucho más selectivo, y el plan sin el índice usa `services_clinic_id_unique` y es más rápido |
| Verificación de `services_specialty_fk` al borrar una especialidad | 0,29 ms | 1,48 ms | El índice la acelera unas 5 veces |
| Verificación de `practitioners_specialty_fk` al borrar una especialidad | 0,22 ms | 0,72 ms | El índice la acelera unas 3 veces |

**Decisión: se conservan, pero por otra razón de la que decía el comentario.** Son los índices del lado que referencia en las llaves foráneas compuestas hacia `specialties`. PostgreSQL indexa el lado referenciado (la clave de `specialties`), no el que referencia. Sin estos índices, borrar o cambiar una especialidad obliga a recorrer todos los servicios y profesionales de la tabla para comprobar `ON DELETE RESTRICT`, y esa comprobación crece con el tamaño de las tablas. Cuestan 16 kB cada uno con los datos de ejemplo, y mantenerlos en cada alta es despreciable.

**Lo que no justifican.** Ninguna consulta de la aplicación se apoya hoy en ellos. La afirmación de la migración sobre buscar por especialidad y validar RF4 no se confirma con la medición, y ninguna ruta borra especialidades todavía. Si el grupo prefiere un esquema sin índices que ninguna ruta usa, se pueden quitar con una migración nueva sin perder funcionalidad. Se conservan porque el borrado es la única operación del esquema que los necesita para ser barata.

> **Advertencia sobre los contadores.** `pg_stat_user_indexes` muestra cientos de usos de ambos índices después de correr las pruebas. Esa cifra no prueba que sean útiles: con tablas de decenas de filas, el optimizador elige el plan casi sin diferencia de costo, y cualquier plan es igual de rápido.

