## 3. Pruebas de integración contra la pila real

Todas usan el Compose real: Keycloak emite tokens reales, cada servicio los valida y las peticiones pasan por el proxy.

### 3.1 Fronteras de privilegios de PostgreSQL

~~~bash
docker compose --profile test run --rm db-security-test
~~~

Verifica operaciones permitidas y prohibidas contra una instancia real:

- los perfiles `owner`, `app` y `readonly` no tienen atributos elevados (superusuario, creación de bases o de roles, replicación, omisión de RLS);
- el perfil `owner` solo puede hacer DDL en su propia base;
- los perfiles de aplicación no pueden hacer DDL ni crear tablas, ni siquiera temporales, ni asumir el rol del dueño;
- los perfiles de aplicación sí pueden hacer el DML que necesitan;
- los perfiles de solo lectura pueden consultar pero no escribir;
- las credenciales de un servicio no pueden conectarse a la base de otro;
- las tablas que solo admiten `SELECT` e `INSERT` conservan esos privilegios aunque el trabajo idempotente `db-init` se ejecute de nuevo;
- `audit_app` puede insertar y leer, pero no actualizar ni borrar;
- `expediente_app` no puede hacer `UPDATE`, `DELETE` ni `TRUNCATE` sobre `clinical_notes`.

El script termina con error en cuanto una operación prohibida tiene éxito. Última línea esperada: `All database privilege checks passed.`

### 3.2 Inmutabilidad e idempotencia de la auditoría (I6)

~~~bash
docker compose --profile test run --rm audit-invariants-test
~~~

Verifica que los outbox de los productores y la bitácora central no se pueden modificar con las identidades de la aplicación, y que reenviar un mismo evento produce una sola fila central. Última línea esperada: `All audit idempotency and immutability checks passed.`

### 3.3 Autenticación real, permisos y aislamiento entre clínicas

~~~bash
docker compose --profile test run --build --rm p1-api-integration-test
~~~

Verifica que:

- un token ausente o mal formado recibe 401;
- un usuario sin el permiso requerido recibe 403;
- un encabezado `X-Clinic-Id` o un parámetro `clinic_id` falsificados no sustituyen al `clinic_id` firmado del token;
- los servicios y usuarios de otra clínica se comportan como inexistentes (404), en Agenda y en Tenancy;
- las rutas de Expediente están restringidas a profesionales;
- nginx no expone las rutas `/internal`, ni siquiera a una cuenta de servicio válida.

Usa las clínicas Demo y Norte de la semilla. Última línea esperada: `All P1 API integration checks passed.`

### 3.4 Entrega real de los relays hacia Auditoría

~~~bash
docker compose --profile test run --rm audit-relay-test
~~~

Inserta eventos sintéticos en los outbox reales de Agenda y Expediente. Los relays en ejecución deben descubrir el evento pendiente, obtener su token de cuenta de servicio, llamar a la ruta privada de Auditoría, guardar el evento en `audit_log` y registrar la entrega por separado en `audit_outbox_delivered`. Los eventos sintéticos usan una clínica de prueba que no es una de las clínicas de la semilla, así que no aparecen en las demostraciones normales de RF19. Última línea esperada: `All audit relay delivery checks passed.`

### 3.5 Agenda: pacientes, historial, agenda del día, conteo por estado e I5

~~~bash
docker compose --profile test run --build --rm agenda-api-integration-test
~~~

Son 44 comprobaciones sobre la API (`cmd/agendacheck`): 23 de pacientes, 8 del historial y 13 de la agenda y el conteo. Cada una lleva en su nombre el requisito o invariante que sostiene. Se pueden repetir sin preparar datos, porque cada ejecución usa identificaciones únicas. Las de RF16, RF20 y RF21 se apoyan en las citas de `seed/agenda.sql`. Las de pacientes verifican:

- los permisos por rol (recepción y administración escriben, el profesional solo lee, la administración de plataforma no accede) y el 401 sin token;
- las validaciones, el conflicto por identificación repetida y que las tildes se conserven;
- que el `PATCH` cambie un dato, borre otro y conserve el resto;
- que otra clínica no vea ni modifique un paciente, ni con un `clinic_id` manipulado en el cuerpo o en la consulta;
- que el listado no exponga datos de contacto;
- que la bitácora central tenga **exactamente** los accesos al contacto que se hicieron, y que las operaciones rechazadas no dejen eventos;
- que la bitácora de otra clínica no muestre esos eventos.

Las del historial verifican:

- que traiga las citas del paciente de la más reciente a la más antigua, con su estado, y sin datos de contacto del paciente;
- que una cita cancelada traiga su motivo y que la que reprograma a otra apunte a la original;
- que un paciente sin citas devuelva una lista vacía, y que el límite devuelva las citas más recientes;
- que lo lean administración, recepción y profesionales (401 sin token, 403 para la administración de plataforma);
- las entradas inválidas (400), el 404 de un paciente inexistente y las horas de pared de la clínica (las 08:00 de Bogotá);
- que otra clínica no vea el historial de un paciente (404), ni con un `clinic_id` manipulado en los parámetros.

Las de la agenda y el conteo verifican:

- la agenda de toda la clínica y la de un profesional, con las citas de la semilla, ordenadas por hora y sin datos de contacto del paciente;
- el filtro por estado, y que el profesional vea solo su agenda (403 si pide la de otro);
- las horas de pared de cada clínica: las 08:00 de Costa Rica (`-06:00`) y las 08:00 de Bogotá (`-05:00`);
- que el conteo de cada clínica coincida con la semilla, que un rango de un solo día sea válido y que los estados sin citas salgan en cero;
- las entradas inválidas (400), el 401 sin token y el 403 de los roles que no corresponden;
- que otra clínica no vea la agenda ni los conteos, ni con un `practitioner_id` ajeno ni con un `clinic_id` manipulado en los parámetros.

Última línea esperada: `All Agenda integration checks passed.`

### 3.6 Fuga entre clínicas en los cuatro servicios (I5)

~~~bash
docker compose --profile test run --build --rm leak-integration-test
~~~

Son 12 comprobaciones (`cmd/leakcheck`) sobre Tenancy, Agenda, Expediente y Auditoría, con tokens reales de las tres clínicas de la semilla. Cada una intenta alcanzar datos de otra clínica por rutas, ids ajenos, cuerpos y filtros manipulados. Se apoyan en `seed/tenancy.sql`, `seed/agenda.sql` y `seed/expediente.sql`. Verifican:

- **un control:** que cada clínica lea sus propios recursos en los cuatro servicios (200). Sin él, un 404 en las demás pruebas podría significar que la ruta no existe;
- que las rutas de los cuatro servicios respondan 401 sin token y con un token falso;
- que las rutas `/internal/...` no se alcancen por el proxy (404), ni con el token de un administrador;
- **Tenancy:** que cada administrador liste solo a los usuarios de su clínica, que un alta con otra clínica en el cuerpo, la consulta y la cabecera quede en la del token, y que solo la plataforma liste las clínicas;
- **Agenda:** que los listados de servicios, profesionales y pacientes no traigan datos de otra clínica, y que un profesional de una clínica no pueda atender un servicio ni ligarse a un usuario de otra;
- **la matriz de las tres clínicas:** desde cada clínica, 12 intentos de leer o modificar los recursos de las otras dos (servicios, profesionales, pacientes, historial, agenda, usuarios y notas), cada uno repetido con un `clinic_id` y una cabecera `X-Clinic-Id` manipulados, y al final que los recursos atacados no hayan cambiado;
- **Expediente:** que solo el dueño lea su nota, y no otro profesional de la misma clínica, ni los de otras clínicas, ni administración, recepción o la plataforma;
- **Auditoría:** que cada administrador vea solo eventos de su clínica (esperando a que el relay entregue las lecturas de las notas), también con filtros de otra clínica, y que solo el administrador la consulte.

Se pueden repetir sin preparar datos. La prueba de alta crea un usuario con un nombre único por ejecución y lo da de baja al terminar, así que quedan usuarios inactivos con el prefijo `fuga-`. Última línea esperada: `All tenant isolation leak checks passed.`

### 3.7 Agenda: horarios, disponibilidad, citas, carrera y caché

~~~bash
docker compose --profile test run --build --rm citas-api-integration-test
~~~

Son 33 comprobaciones sobre la API (`cmd/citascheck`). Cada una lleva en su nombre el requisito o invariante que sostiene. No dependen de la semilla de horarios ni de citas: fijan el horario de dos profesionales de la clínica Demo, trabajan sobre fechas lejanas elegidas al azar y, al terminar, cancelan las citas que quedaron vigentes, borran sus bloqueos y restauran los horarios que había. Se pueden repetir sin preparar datos. Verifican:

- **el ciclo de la cita** (criterio de aceptación 2): reservar, reprogramar, cancelar y registrar el desenlace, con sus códigos, y el rechazo de toda transición desde un estado final;
- **los tres desenlaces de la reserva**: concedida (201), espacio no disponible (409, con el motivo) y solicitud inválida (400);
- **la carrera** (criterio 6): en cada una de 20 rondas queda un solo espacio libre, 12 clientes lo piden a la vez y debe haber exactamente un 201 y once 409. Todos los clientes esperan la misma señal antes de enviar, así que la coincidencia no depende de la suerte. Una segunda carrera reserva al mismo paciente con dos profesionales a la vez;
- **la caché** (criterio 5): consultar, reservar uno de los espacios devueltos y volver a consultar. La segunda respuesta no trae el espacio y no sale de una entrada anterior al cambio. Lo mismo al cancelar, al reprogramar y al cambiar los servicios del profesional;
- **los horarios y los bloqueos**: varios bloques por día, validaciones, la regla de que el profesional solo administra los propios, y que un bloqueo o un cambio de horario no cancelen citas sino que las listen como conflictos;
- **el aislamiento** (I5): otra clínica recibe 404 en las trece rutas de citas, horarios, bloqueos y disponibilidad, también con un `clinic_id` falsificado en el cuerpo o en la consulta;
- **RF15 de punta a punta**: Expediente acepta la nota de una cita atendida, rechaza la de una cita sin atender y no revela la cita de otro profesional.

Una prueba necesita una cita cuya hora de inicio ya pasó (RF12). Como no se puede reservar en el pasado, abre por un momento el horario a las 24 horas, reserva una cita que empieza en tres segundos y espera a que empiece.

Última línea esperada: `All appointment integration checks passed.`

### 3.8 Row-Level Security de Agenda (I5)

~~~bash
docker compose --profile test run --rm rls-test
~~~

Se conecta a `agenda_db` con los roles reales (`agenda_app`, `agenda_readonly` y `agenda_owner`) y **no usa ningún filtro de clínica en las lecturas**: lo que se prueba es que el motor aísla aunque la consulta lo olvide. Verifica que:

- los roles de la aplicación son `NOBYPASSRLS`, y las nueve tablas con datos de clínica tienen RLS y son de `agenda_owner`;
- `audit_outbox` queda fuera de RLS, como excepción documentada;
- sin `app.clinic_id`, el rol de la aplicación no ve ninguna fila de ninguna tabla, y `current_clinic_id()` es `NULL`;
- con una clínica fijada, cada clínica ve **exactamente** sus filas en las nueve tablas, y entre todas suman el total real de cada tabla. Se comprueba además que la prueba no sea vacía (hay pacientes y citas);
- desde una clínica no se puede insertar un paciente en otra, ni sin clínica en la sesión, ni mover un paciente propio hacia otra. Modificar pacientes, borrar horarios o cancelar citas de otra clínica no toca ninguna fila, y no queda ningún cambio;
- `agenda_readonly` queda igual de aislado;
- `practitioner_clinic_of_user` devuelve la clínica sin necesitar una en la sesión, no abre la tabla `practitioners`, y `agenda_readonly` no puede ejecutarla.

Última línea esperada: `All Row-Level Security checks passed.`

Las pruebas de integración de las secciones 3.3, 3.5, 3.6 y 3.7 corren ya con RLS activo, y demuestran que la aplicación funciona bajo las políticas.

