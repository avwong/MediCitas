# MediCitas

Plataforma SaaS multi-tenant de gestión de citas médicas. Una empresa la vende como servicio a muchas clínicas a la vez, y los datos de cada clínica permanecen estrictamente aislados.

El sistema se compone de cuatro servicios en Go detrás de un proxy, con PostgreSQL, Redis y Keycloak (Etapa 1, núcleo transaccional). La Etapa 2 agrega una capa analítica por lotes: extracción, Airflow, Spark, un warehouse en Parquet catalogado en Hive Metastore, Spark Thrift Server y un dashboard en Superset (sección [Etapa 2](#etapa-2-capa-analítica)). El diseño completo, las alternativas consideradas y sus compromisos están en [`docs/README.md`](docs/README.md).

| Servicio | Responsabilidad | Requisitos | Base de datos |
|---|---|---|---|
| `tenancy` | Clínicas y cuentas de usuario; único con acceso a la API de administración de Keycloak | RF1, RF2 | `tenancy_db` |
| `agenda` | Catálogo, profesionales, horarios, bloqueos, pacientes, disponibilidad y citas | RF3–RF14, RF16, RF20, RF21 | `agenda_db` |
| `expediente` | Notas clínicas aisladas del resto del dominio | RF15 y productor RF18 | `expediente_db` |
| `audit` | Bitácora central append-only y consulta administrativa | RF18, RF19 | `audit_db` |

Keycloak es la fuente de verdad de la identidad: el rol y la clínica de cada usuario viajan firmados en el token, y **cada servicio valida el token por su cuenta**. El proxy (nginx) solo enruta.

## Arranque

Requisitos: Docker con Compose v2.

~~~bash
cp .env.example .env
docker compose up --build -d
~~~

Un solo comando levanta la pila completa de las dos etapas. Para el OLTP crea una base de datos y tres perfiles PostgreSQL de menor privilegio por servicio (`owner`, `app` y `readonly`), aplica las migraciones, carga los datos semilla e importa el realm de Keycloak con sus roles, clients y usuarios de prueba. Para la Etapa 2, `.env.example` activa `COMPOSE_FILE=docker-compose.olap.yml`: Airflow, el Hive Metastore con su esquema, el catálogo inicial del warehouse, Spark Thrift Server y Superset con su dashboard importado. Los servicios esperan a sus dependencias antes de arrancar; la primera vez tarda de 10 a 25 minutos. El DAG nace pausado. Versiones, puertos, recursos y persistencia están en [la página de la Etapa 2](docs/03-etapa2/00-arquitectura-y-entrega.md).

`audit_app` es todavía más restrictivo: la bitácora central solo necesita `SELECT` e `INSERT`.

| Componente | URL en el host |
|---|---|
| API (proxy) | http://localhost:8080 |
| Keycloak | http://localhost:8081 (consola: `admin` / `admin_dev`) |
| Airflow | http://localhost:8082 (`airflow` / `MEDICITAS_AIRFLOW_ADMIN_PASSWORD`) |
| Superset | http://localhost:8088 (`evaluador` / `SUPERSET_ADMIN_PASSWORD`; una cuenta por clínica) |

Para detener sin perder datos, usar `docker compose down` sin `-v`. No borrar volúmenes para resolver una migración: seguir la actualización indicada en la guía del entorno.

## Etapa 2: capa analítica

El recorrido es OLTP → extracción por lotes → Spark (transformación, validación y publicación) → Parquet catalogado en Hive Metastore → Spark Thrift Server → Superset, coordinado por el DAG `medicitas_olap` de Airflow. La arquitectura, las versiones, los cambios respecto de la Etapa 1 y la lista de entregables están en [`docs/03-etapa2/00-arquitectura-y-entrega.md`](docs/03-etapa2/00-arquitectura-y-entrega.md); el diagrama editable, en [`diagramas/etapa2-arquitectura.excalidraw`](diagramas/etapa2-arquitectura.excalidraw).

Del OLTP solo cambiaron una migración nueva (`0010`, versión y fecha de modificación de citas y profesionales) y los roles de solo lectura `agenda_etl` y `tenancy_etl`. Para actualizar un volumen existente **sin borrarlo**, seguir [la guía de origen y extracción](docs/03-etapa2/05-origen-extraccion.md).

| Tarea | Cómo |
| --- | --- |
| Cargar el warehouse | En http://localhost:8082, activar `medicitas_olap` y dispararlo (selector `{"mode": "auto"}`). Se puede reprocesar un lote o un periodo sin editar código ([guía de Airflow](docs/03-etapa2/06-airflow.md)) |
| Consultar el warehouse | `docker compose exec spark-thrift /opt/spark/bin/beeline -u jdbc:hive2://localhost:10000/medicitas_dw -e "SELECT estado, count(*) FROM fact_cita GROUP BY estado;"` |
| Ver los indicadores | Dashboard en http://localhost:8088 ([guía del dashboard](docs/03-etapa2/04-dashboard-superset.md)) |
| Generar volumen | [Generador de rendimiento](datos/rendimiento/README.md) |
| Probar sobre la pila real (CA1, CA2, CA4) | `pwsh -File ./scripts/verify-warehouse.ps1` |
| Experimento de optimización (E2-12) | `docker compose --profile experimento run --rm optimizacion --filas 2000000 --repeticiones 5` |
| Pruebas por componente | Extracción, Airflow, ETL, SCD2, indicadores y Superset: comandos en [la matriz de trazabilidad](docs/03-etapa2/11-trazabilidad-etapa2.md) |
| Regresión de la Etapa 1 (CA8) | `pwsh -File ./scripts/verify-p1-isolated.ps1` |
| Limpiar sin perder datos | `docker compose down` (sin `-v`) |

## Autenticación

Los tokens se piden a Keycloak con el client público `medicitas-cli`:

~~~bash
TOKEN=$(curl -s http://localhost:8081/realms/medicitas/protocol/openid-connect/token \
  -d grant_type=password -d client_id=medicitas-cli \
  -d username=clinic.admin -d password='Clinic123!' | jq -r .access_token)

curl -s http://localhost:8080/api/v1/me -H "Authorization: Bearer $TOKEN"
~~~

Usuarios de prueba:

| Usuario | Contraseña | Rol | Clínica |
|---|---|---|---|
| `platform.admin` | `Platform123!` | `platform_admin` | — |
| `clinic.admin` | `Clinic123!` | `clinic_admin` | Clínica Demo |
| `reception` | `Reception123!` | `reception` | Clínica Demo |
| `practitioner` | `Practitioner123!` | `practitioner` | Clínica Demo |
| `practitioner2` | `Practitioner123!` | `practitioner` | Clínica Demo |
| `practitioner3` | `Practitioner123!` | `practitioner` | Clínica Demo |
| `norte.admin` | `Norte123!` | `clinic_admin` | Clínica Norte |
| `norte.reception` | `Norte123!` | `reception` | Clínica Norte |
| `norte.practitioner1`, `norte.practitioner2`, `norte.practitioner3` | `Norte123!` | `practitioner` | Clínica Norte |
| `sur.admin` | `Sur123!` | `clinic_admin` | Clínica Sur |
| `sur.reception` | `Sur123!` | `reception` | Clínica Sur |
| `sur.practitioner1`, `sur.practitioner2`, `sur.practitioner3` | `Sur123!` | `practitioner` | Clínica Sur |

La semilla crea tres clínicas (Demo, Norte y Sur). Cada una tiene su administrador, su recepción y tres profesionales, y cada profesional atiende los servicios de su especialidad. Los profesionales de Agenda coinciden con usuarios de Tenancy y de Keycloak. La Clínica Sur usa la zona horaria `America/Bogota`, para probar que cada clínica respeta la suya.

También trae horarios semanales (jornadas corridas, partidas y con sábado), cuatro bloqueos de agenda y 39 citas que cubren los cinco estados en cada clínica. Las fechas son fijas: la semana del 9 al 14 de noviembre de 2026 tiene citas ya cerradas (atendidas, ausentes, canceladas y reprogramadas) y la del 16 al 20 tiene citas reservadas, con el 16 como día de más movimiento. Una cita reservada del 19 de noviembre cae dentro de un bloqueo de la Clínica Demo, para probar los conflictos de RF6.

Reglas que aplican todos los servicios:

- Sin token, o con un token inválido o vencido: **401**.
- Con un token válido pero sin el permiso requerido: **403**.
- La clínica **siempre** se toma del claim firmado `clinic_id`, nunca de la petición.
- Un recurso de otra clínica se trata como inexistente para no revelar información entre tenants.
- Los tokens duran 5 minutos: una baja o un cambio de rol surte efecto, como máximo, en ese plazo. Keycloak bloquea los inicios de sesión nuevos al instante.
- Cada servicio valida localmente firma, issuer, expiración y audience; nginx no autentica.

## Contrato de la API

Todas las rutas reciben y devuelven JSON. Los errores tienen la forma `{"error": "mensaje"}`. Códigos comunes a todas las rutas protegidas: `401` sin token válido, `403` sin permiso, `400` con un cuerpo o identificador mal formado.

### Tenancy

| Método y ruta | Rol | Entrada | Salida | Códigos |
|---|---|---|---|---|
| `GET /api/v1/me` | cualquiera | — | identidad del token y registro local | 200 |
| `POST /api/v1/platform/clinics` | `platform_admin` | `identifier`, `name`, `timezone`, `admin{username, email, first_name, last_name, password}` | `{clinic, admin}` | 201, 400, 409, 503 |
| `GET /api/v1/platform/clinics` | `platform_admin` | — | `{items: [clinic]}` | 200 |
| `POST /api/v1/users` | `clinic_admin` | `username`, `email`, `first_name`, `last_name`, `password`, `role` | usuario | 201, 400, 409, 503 |
| `GET /api/v1/users` | `clinic_admin` | — | `{items: [usuario]}` | 200 |
| `GET /api/v1/users/{id}` | `clinic_admin` | — | usuario | 200, 404 |
| `PATCH /api/v1/users/{id}/role` | `clinic_admin` | `role` | usuario | 200, 400, 404, 409, 503 |
| `DELETE /api/v1/users/{id}` | `clinic_admin` | — | — (baja lógica) | 204, 404, 409, 503 |

`role` acepta `clinic_admin`, `reception` o `practitioner`. Cuando un usuario deja de ser `practitioner`, por cambio de rol o por baja, Tenancy desactiva a su profesional en Agenda, y lo reactiva si vuelve a tener ese rol. Si Agenda no responde, la operación devuelve 503 y se puede repetir. El alta de una clínica usa una saga pequeña para mantener coordinados Tenancy, Keycloak y la proyección de Agenda.

### Agenda

Están implementados RF3 a RF14, RF16, RF20 y RF21. Catálogo y profesionales (RF3 y RF4):

| Método y ruta | Rol | Entrada | Salida | Códigos |
|---|---|---|---|---|
| `POST /api/v1/services` | `clinic_admin` | `name`, `duration_minutes` (1–480), `specialty` | servicio | 201, 400, 409 |
| `GET /api/v1/services` | personal de la clínica | — | `{items: [servicio]}` | 200 |
| `GET /api/v1/services/{id}` | personal de la clínica | — | servicio | 200, 404 |
| `DELETE /api/v1/services/{id}` | `clinic_admin` | — | — (baja lógica) | 204, 404 |
| `POST /api/v1/practitioners` | `clinic_admin` | `user_id`, `display_name`, `specialty`, `service_ids` | profesional | 201, 400, 404, 409 |
| `GET /api/v1/practitioners` | personal de la clínica | — | `{items: [profesional]}` | 200 |
| `GET /api/v1/practitioners/{id}` | personal de la clínica | — | profesional | 200, 404 |
| `PUT /api/v1/practitioners/{id}/services` | `clinic_admin` | `service_ids` | profesional | 200, 400, 404 |

Un profesional solo puede atender servicios activos de su clínica que requieran su especialidad; si algún servicio no cumple, la operación completa se rechaza.

La especialidad (`specialty`) se recibe como texto y se guarda en la tabla `specialties` de la clínica, sin distinguir mayúsculas: "Medicina general" y "medicina general" son la misma. Las respuestas incluyen `specialty` y `specialty_id`.

Pacientes (RF14):

| Método y ruta | Rol | Entrada | Salida | Códigos |
|---|---|---|---|---|
| `POST /api/v1/patients` | `clinic_admin`, `reception` | `identification`, `first_name`, `last_name`, `birth_date` (`AAAA-MM-DD`); opcionales `phone`, `email`, `address` | paciente | 201, 400, 409 |
| `PATCH /api/v1/patients/{id}` | `clinic_admin`, `reception` | cualquiera de los campos anteriores | paciente | 200, 400, 404, 409 |
| `GET /api/v1/patients` | personal de la clínica | `q` (búsqueda por prefijo) y `limit` (1–200, por defecto 50), opcionales | `{items: [resumen]}` | 200, 400 |
| `GET /api/v1/patients/{id}` | personal de la clínica | — | paciente | 200, 400, 404 |

Reglas de los pacientes:

- Recepción y administración escriben; el profesional solo lee (matriz de permisos).
- En `PATCH`, un campo ausente no se modifica y un dato de contacto enviado vacío se borra. Un cuerpo sin ningún campo responde 400.
- La identificación es única dentro de la clínica (409 si se repite) y puede repetirse entre clínicas.
- `birth_date` no puede ser futura ni anterior a 1900-01-01. `phone` admite dígitos, espacios, `+`, `-` y paréntesis. `email` debe ser una dirección válida.
- La clínica nunca viaja en la petición: se toma del `clinic_id` firmado. Un paciente de otra clínica responde 404.
- El listado devuelve un resumen **sin datos de contacto** (`id`, `identification`, `first_name`, `last_name`, `birth_date`, `active`), por lo que no se audita.
- Cada creación, actualización y lectura de un paciente con sus datos de contacto escribe `patient_contact.write` o `patient_contact.read` en `audit_outbox`, dentro de la misma transacción. Si el evento no se puede guardar, la operación no se completa. El evento lleva solo identificadores, nunca los valores de contacto.

La semilla incluye 13 pacientes de ejemplo: 6 en Clínica Demo, 3 en Clínica Norte y 4 en Clínica Sur. Expediente tiene su propia semilla, con 5 notas clínicas de citas ya atendidas (2 en Demo, 2 en Norte y 1 en Sur). Hacen falta porque la creación de notas por la API todavía depende de la ruta de Agenda que verifica la cita, y sin notas de ejemplo no habría nada que proteger en las pruebas de aislamiento.

Historial del paciente (RF16), agenda del día (RF20) y conteo de citas por estado (RF21):

| Método y ruta | Rol | Entrada | Salida | Códigos |
|---|---|---|---|---|
| `GET /api/v1/patients/{id}/history` | `clinic_admin`, `reception`, `practitioner` | `limit` (1–200, por defecto 50), opcional | `{patient, timezone, items: [cita]}` | 200, 400, 404 |
| `GET /api/v1/agenda` | `clinic_admin`, `reception`, `practitioner` | `date` (`AAAA-MM-DD`, obligatorio); opcionales `practitioner_id` y `status` | `{date, timezone, practitioner_id, items: [cita]}` | 200, 400, 403, 404 |
| `GET /api/v1/reports/appointments-by-status` | `clinic_admin` | `from` y `to` (`AAAA-MM-DD`, obligatorios) | `{from, to, timezone, counts, total}` | 200, 400 |

Reglas del historial:

- Devuelve las citas del paciente de la más reciente a la más antigua, con el estado de cada una. Las canceladas traen `cancellation_reason`, y la que reprograma a otra trae `rescheduled_from_id`.
- Lo leen los tres roles de la clínica, según la matriz del enunciado. El profesional no queda limitado a sus pacientes, porque ya puede leer todos (RF14).
- El paciente va **sin datos de contacto** (`id`, `identification`, `first_name`, `last_name`), por lo que consultar el historial no se audita.
- Las horas salen en la zona horaria de la clínica. Un paciente de otra clínica, o que no existe, responde 404. Un paciente sin citas devuelve `items` vacío.

Reglas de la agenda y el conteo:

- Sin `practitioner_id`, la agenda es la de toda la clínica, que es la vista de recepción. Con él, es la de ese profesional. Un `practitioner_id` que no existe en la clínica, o que es de otra, responde 404.
- El profesional solo ve su propia agenda: sin el parámetro recibe la suya, y si pide la de otro profesional responde 403.
- `status` filtra por `booked`, `attended`, `no_show`, `cancelled` o `rescheduled`. Sin él salen todas las citas del día, ordenadas por hora de inicio.
- Cada cita trae el paciente (`id`, `identification`, `first_name`, `last_name`), el profesional y el servicio. El paciente va **sin datos de contacto**, por lo que ver la agenda no se audita.
- El día de la agenda y el rango del conteo se interpretan en la zona horaria de la clínica, y las horas salen en esa zona. Una cita a las 23:30 de Costa Rica pertenece a ese día aunque en UTC ya sea el siguiente.
- El conteo incluye los dos extremos (`from` y `to` pueden ser el mismo día), cuenta por la hora de inicio de la cita y acepta un rango de hasta 366 días. Los cinco estados salen siempre, con cero cuando no hay citas.
- El conteo es de administración: no está en la matriz del enunciado, y se limitó a quien gestiona la clínica. La agenda tampoco está en la matriz y se concedió a los tres roles de clínica.
- La clínica nunca viaja en la petición: se toma del `clinic_id` firmado, y un `clinic_id` enviado en los parámetros se ignora.

Horarios y bloqueos (RF5 y RF6):

| Método y ruta | Rol | Entrada | Salida | Códigos |
|---|---|---|---|---|
| `GET /api/v1/practitioners/{id}/schedule` | personal de la clínica | — | `{blocks: [bloque]}` | 200, 400, 404 |
| `PUT /api/v1/practitioners/{id}/schedule` | `clinic_admin`; `practitioner` solo el propio | `blocks`: lista de `weekday` (1 lunes a 7 domingo), `start_time` y `end_time` (`HH:MM`) | `{blocks, conflicts: [cita]}` | 200, 400, 403, 404 |
| `POST /api/v1/practitioners/{id}/blocks` | `clinic_admin`; `practitioner` solo los propios | `starts_at`, `ends_at` (RFC 3339), `reason` | `{block, conflicts: [cita]}` | 201, 400, 403, 404 |
| `GET /api/v1/practitioners/{id}/blocks` | personal de la clínica | `from` y `to` (`AAAA-MM-DD`), opcionales | `{items: [bloqueo]}` | 200, 400, 404 |
| `GET /api/v1/practitioners/{id}/blocks/{block_id}/conflicts` | personal de la clínica | — | `{items: [cita]}` | 200, 400, 404 |
| `DELETE /api/v1/practitioners/{id}/blocks/{block_id}` | `clinic_admin`; `practitioner` solo los propios | — | — | 204, 400, 403, 404 |

- `PUT …/schedule` reemplaza el horario semanal completo. Un día admite varios bloques (por ejemplo mañana y tarde), que no pueden solaparse. Las horas están en la zona horaria de la clínica; `end_time` admite `24:00`.
- Ni un bloqueo ni un cambio de horario cancelan citas: las citas vigentes que quedan dentro del bloqueo, o fuera del horario nuevo, se devuelven en `conflicts` para que recepción las reprograme.

Disponibilidad (RF7 y RF8):

| Método y ruta | Rol | Entrada | Salida | Códigos |
|---|---|---|---|---|
| `GET /api/v1/practitioners/{id}/availability` | personal de la clínica | `service_id` y `date` (`AAAA-MM-DD`) | `{practitioner_id, service_id, date, slots: [{starts_at, ends_at}]}` | 200, 400, 404 |
| `GET /api/v1/availability` | personal de la clínica | `service_id`, `from` y `to` (`AAAA-MM-DD`, hasta 31 días) | `{items: [{practitioner_id, display_name, date, slots}]}` | 200, 400, 404 |

- Los espacios salen del horario del día, menos los bloqueos y las citas vigentes, divididos según la duración del servicio. Van en la hora local de la clínica y nunca incluyen espacios que ya empezaron.
- RF7 se sirve desde Redis. El encabezado `X-Cache` de la respuesta dice si salió de la caché (`hit`) o se calculó contra la base (`miss`).

Citas (RF9 a RF13):

| Método y ruta | Rol | Entrada | Salida | Códigos |
|---|---|---|---|---|
| `POST /api/v1/appointments` | `clinic_admin`, `reception` | `patient_id`, `practitioner_id`, `service_id`, `starts_at` (RFC 3339) | cita | 201, 400, 404, 409 |
| `GET /api/v1/appointments/{id}` | personal de la clínica | — | cita | 200, 400, 404 |
| `POST /api/v1/appointments/{id}/reschedule` | `clinic_admin`, `reception` | `starts_at`; `practitioner_id` opcional | cita nueva | 201, 400, 404, 409 |
| `POST /api/v1/appointments/{id}/cancel` | `clinic_admin`, `reception` | `reason` | cita | 200, 400, 404, 409 |
| `POST /api/v1/appointments/{id}/outcome` | personal de la clínica | `outcome`: `attended` o `no_show` | cita | 200, 400, 404, 409 |

La reserva distingue sus tres desenlaces:

- **201, concedida.** Devuelve la cita en estado `booked`.
- **409, espacio no disponible.** El mensaje dice por qué: `slot already taken` (otra cita vigente del profesional), `the patient already has an appointment at that time`, `the slot is outside the practitioner's schedule` o `the practitioner's agenda is blocked at that time`.
- **400, solicitud inválida.** Identificadores o fecha mal formados, o un inicio en el pasado. Un paciente, profesional o servicio que no existe en la clínica responde 404.

Reglas de las citas:

- La duración la fija el servicio: la petición no lleva hora de fin, y cualquier valor que se envíe se ignora.
- Los estados son `booked`, `attended`, `no_show`, `cancelled` y `rescheduled`. Desde `booked` se pasa a cualquiera de los otros cuatro, que son finales: cualquier operación sobre una cita en estado final responde 409.
- Reprogramar cierra la cita como `rescheduled` y crea una nueva, que la referencia en `rescheduled_from_id`, todo en una transacción. Si el espacio nuevo no se puede tomar, la cita original queda intacta.
- Cancelar exige un motivo y registra quién canceló (`closed_by`) y cuándo (`closed_at`).
- El desenlace solo se registra cuando ya pasó la hora de inicio de la cita.
- Cancelar o reprogramar libera el espacio de inmediato: la siguiente consulta de disponibilidad ya lo ofrece.

Cómo se resuelven dos reservas simultáneas por el mismo espacio, el nivel de aislamiento, los candados y la política de la caché están explicados en la sección 5 de [`docs/01-diseno/07-concurrencia-cache.md`](docs/01-diseno/07-concurrencia-cache.md).

### Expediente

RF15 está implementado como dominio independiente y usa `notes:own`, permiso exclusivo del rol `practitioner`.

| Método y ruta | Rol | Entrada | Salida | Códigos |
|---|---|---|---|---|
| `POST /api/v1/clinical-notes` | `practitioner` | `appointment_id`, `content` | nota clínica | 201, 400, 404, 409, 503 |
| `GET /api/v1/clinical-notes/{id}` | `practitioner` | — | nota clínica propia | 200, 400, 404 |

La clínica y el profesional nunca se reciben en el cuerpo de la petición. Se toman del token autenticado. El paciente se obtiene del contexto verificado de la cita.

La escritura solo se acepta para una cita `attended` que haya sido atendida por ese mismo profesional y que todavía no tenga nota.

La lectura se filtra simultáneamente por clínica, id de nota y subject del profesional.

La creación y cada lectura escriben respectivamente `clinical_note.write` y `clinical_note.read` en `audit_outbox` dentro de la misma transacción de `expediente_db`.

Antes de aceptar la nota, Expediente verifica la cita con Agenda por el contrato descrito en «Rutas internas».

### Auditoría

Auditoría centraliza los eventos de RF18 y expone RF19.

| Método y ruta | Rol | Entrada / filtros | Salida | Códigos |
|---|---|---|---|---|
| `GET /api/v1/audit` | `clinic_admin` | opcionales: `user` (subject o nombre de usuario), `patient_id`, `from` y `to` (RFC 3339, inclusivos), `limit` (1–500, por defecto 100) | `{items: [...]}` | 200, 400, 401, 403 |

La clínica del filtro nunca viene de la petición: se deriva del `clinic_id` firmado del administrador.

Los eventos se entregan de forma asíncrona desde los outboxes de los servicios productores. La entrega es al menos una vez y Audit deduplica por `event_id`.

`audit_log` y los `audit_outbox` están protegidos contra UPDATE y DELETE en PostgreSQL. Las identidades con las que corren los servicios tampoco reciben permisos de mutación innecesarios sobre esas tablas.

### Rutas internas

Las rutas `/internal/...` solo existen dentro de la red de Compose. nginx responde 404 si un cliente externo intenta usarlas.

Agenda actualmente expone:

- `PUT /internal/clinics/{id}`
- `DELETE /internal/clinics/{id}`
- `PUT /internal/practitioners/by-user/{user_id}/active`, con el cuerpo `{"active": true|false}`
- `GET /internal/appointments/{id}/clinical-note-context`

Tenancy utiliza esas rutas con su cuenta de servicio: las dos primeras para aprovisionar clínicas y la tercera para que el profesional de Agenda refleje el estado de su usuario. Es idempotente y responde 204 aunque el usuario no tenga profesional registrado.

Expediente usa la última para verificar la cita antes de aceptar una nota clínica (RF15). Esa llamada reenvía **el token original del profesional**, no un `clinic_id` en encabezados ni parámetros. Agenda valida el token, exige el permiso `notes:own` y devuelve únicamente el contexto de una cita de esa clínica; una cita de otra clínica responde 404.

Respuesta, con el estado `attended` para una cita atendida:

~~~json
{
  "appointment_id": "uuid",
  "clinic_id": "uuid",
  "patient_id": "uuid",
  "practitioner_subject": "keycloak-subject",
  "status": "attended"
}
~~~

Reglas del contrato:

- Agenda deriva la clínica del token autenticado, nunca de parámetros ni de encabezados de quien llama.
- Solo devuelve una cita visible para esa clínica.
- `practitioner_subject` es el subject de Keycloak del profesional que atendió la cita.
- Agenda puede implementar sus tablas de citas como prefiera mientras se respete este contrato HTTP.

Expediente acepta la nota solo si:

1. quien llama tiene `notes:own`;
2. la cita existe en la clínica de quien llama;
3. Agenda informa la cita como `attended`;
4. la cita la atendió el subject de quien llama;
5. la cita todavía no tiene nota (hay una nota por cita).

La cita de otro profesional se responde como inexistente, para no revelar que existe.

Audit recibe eventos de sus productores mediante:

- `POST /internal/audit/events`

Agenda y Expediente utilizan cuentas de servicio independientes y OAuth 2.0 client credentials para ese relay.

## Pruebas

Las pruebas unitarias y el análisis estático necesitan Go 1.27 o superior instalado; las de integración solo necesitan Docker.

Verificación completa con un solo comando. Ejecuta las pruebas unitarias, el análisis estático y todas las pruebas de integración contra la pila real, y no borra los volúmenes:

~~~powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify-p1.ps1
~~~

~~~bash
sh ./scripts/verify-p1.sh
~~~

Por separado:

~~~bash
go test ./...
go vet ./...
docker compose config --quiet
docker compose --profile test run --rm db-security-test
docker compose --profile test run --rm rls-test
docker compose --profile test run --rm audit-invariants-test
docker compose --profile test run --build --rm p1-api-integration-test
docker compose --profile test run --rm audit-relay-test
docker compose --profile test run --build --rm agenda-api-integration-test
docker compose --profile test run --build --rm leak-integration-test
docker compose --profile test run --build --rm citas-api-integration-test
~~~

Lo que demuestra cada una, y qué prueba cubre cada requisito y cada invariante, está en [`docs/02-pruebas/`](docs/README.md#pruebas-02-pruebas) (la trazabilidad, en [`docs/02-pruebas/03-trazabilidad.md`](docs/02-pruebas/03-trazabilidad.md)).

## Estructura

~~~
cmd/<servicio>/          binario de cada servicio
internal/platform/       auth, DB/TxManager, HTTP, outbox, clientes internos
internal/tenancy/        RF1 y RF2
internal/agenda/         catálogo, pacientes, horarios, disponibilidad, citas, historial, agenda del día y reportes
internal/expediente/     RF15
internal/audit/          RF19 y almacén RF18
migrations/<servicio>/   migraciones por base de datos
seed/                    datos de prueba
keycloak/                realm, roles y clients
deploy/                  PostgreSQL, pruebas de infraestructura, proxy, Hive Metastore y Thrift Server
extract/                 extractor por lotes (Etapa 2)
airflow/                 DAG medicitas_olap y su coordinación
spark/jobs/              ETL con PySpark (medicitas_etl) y SCD2 de profesional
warehouse/ddl/           tablas y vistas con compuerta del warehouse
superset/                consultas de los indicadores, dashboard, importación automática, roles y RLS
datos/                   conjunto de control (control/) y generador de volumen (rendimiento/)
tests/                   pruebas de la Etapa 2 por componente y sobre la pila real
scripts/                 verificación de la Etapa 1 y de la pila completa
diagramas/               diagrama editable de la arquitectura de la Etapa 2
docs/                    diseño (01-diseno/), pruebas (02-pruebas/) y Etapa 2 (03-etapa2/); índice en docs/README.md
~~~

## Estado

| Implementado | Fuera del alcance |
|---|---|
| RF1 a RF17, RF19, RF20 y RF21 | — |
| RF15 de punta a punta: BD, autorización, API, aislamiento lógico, auditoría de lectura y escritura y verificación de la cita en Agenda | — |
| Infraestructura RF18: outbox transaccional, relay, bitácora central idempotente e inmutable, y productor de contacto de pacientes en Agenda, con pruebas de integración | — |
| Bases por servicio, owner/app/readonly y aislamiento de credenciales, y Row-Level Security en `agenda_db` como segunda capa de I5, medido contra el filtro `clinic_id` | Roles de dominio alineados con la matriz |
| JWT/OIDC, permisos, `clinic_id` firmado, saga RF1 y clientes entre servicios | — |
| Disponibilidad, reserva y ciclo de vida de la cita con sus invariantes (I1, I2, I3, I4, I7), caché de disponibilidad en Redis (I8) y medición con y sin caché, y datos de ejemplo de horarios, bloqueos y citas | — |
| Pruebas reales de privilegios, invariantes de auditoría, JWT/proxy, aislamiento multi-tenant, entrega de relays, citas, carrera, caché, historial, agenda del día, conteo por estado y fuga entre clínicas en los cuatro servicios | — |
| Etapa 2: extracción incremental con corte consistente y recuperación, DAG de Airflow, ETL con PySpark (cuarentena, deduplicación y control de versiones), warehouse en Parquet y Hive Metastore con publicación recuperable, SCD tipo 2, cuatro indicadores en Spark SQL, dashboard de Superset con roles y RLS, y optimización medida | — |
| Pruebas de la Etapa 2 por componente y sobre la pila real (CA1 a CA8); ver la [matriz de trazabilidad](docs/03-etapa2/11-trazabilidad-etapa2.md) | — |

## Declaración de uso de inteligencia artificial

Se usó Claude como asistente durante el proyecto: propuso alternativas de diseño y nos brindó información para la toma de decisiones, ayudó a repartir las tareas entre los integrantes, ayudó a generar código, redactó la documentación, comentó los archivos y ejecutó pruebas para comprobar que todo funcionara.

### Etapa 2

**Herramientas.** Uso de Claude (Anthropic). El repositorio incluye en `.claude/` y `.agents/` las instrucciones y habilidades que usamos con el agente para revisar contratos, conciliar indicadores, probar el SCD2 y revisar los PR; no forman parte del sistema en ejecución.

**Dónde se usó.**

- ETL, warehouse y optimización: Claude propuso alternativas (dónde ejecutar Spark, Delta Lake e Iceberg, Terraform, nube) con sus ventajas y costos; las decisiones las tomó el grupo. Claude escribió el código de `spark/jobs/medicitas_etl/`, `warehouse/ddl/`, `deploy/warehouse/`, `docker-compose.warehouse.yml`, `tests/etl/`, `scripts/verify-warehouse.ps1` y sus guías.
- Origen, extracción, Airflow y entorno, y contratos, SCD2, indicadores y Superset: apoyo en el diseño, el código, las pruebas y la documentación de cada componente.

**Qué verificamos nosotros.**

- Corrimos la pila completa en nuestra máquina con `docker compose up --build -d`, disparamos el DAG desde Airflow y consultamos el warehouse por Spark Thrift Server.
- Ejecutamos `scripts/verify-warehouse.ps1` contra la pila real: 8 de 8 comprobaciones de CA1, CA2 y CA4, incluida la recuperación tras matar el proceso de publicación.
- Corrimos el experimento de optimización en nuestra máquina y comparamos sus métricas con las del entorno de Claude.
- Los resultados esperados del conjunto de control (`datos/control/esperado/`) se calcularon a mano y no se modificaron para que pasaran las pruebas.
- Cada integrante revisó las decisiones y el código de su componente para poder sostenerlos en la defensa.