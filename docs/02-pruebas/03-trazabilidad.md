## 4. Trazabilidad

Las pruebas de integración se identifican por el nombre que imprimen; las unitarias, por el nombre de la función. `citascheck`, `agendacheck`, `leakcheck` y `p1check` son los programas de `cmd/`.

### 4.1 Requisitos funcionales

| Requisito | Pruebas |
|---|---|
| RF1, RF2 | Unitarias de `internal/tenancy` (saga de alta, compensaciones, roles, baja). `p1check`: permisos por rol sobre clínicas y usuarios |
| RF3, RF4 | Unitarias de `internal/agenda/catalog_test.go`. `p1check`: permisos y aislamiento del catálogo |
| RF5 | `citascheck`: `RF5 el horario admite varios bloques por día…`, `RF5 los horarios inválidos se rechazan`, `RF5 permisos…`, `RF5 cambiar el horario lista las citas que quedan fuera`. Unitaria: `TestNormalizeSchedule` |
| RF6 | `citascheck`: `RF6 I3 un bloqueo retira la disponibilidad…`, `RF6 un bloqueo no cancela las citas reservadas…`, `RF6 permisos y entradas inválidas de los bloqueos` |
| RF7 | `citascheck`: `RF7 la disponibilidad sale del horario y de la duración del servicio`, `RF7 las consultas inválidas…`. Unitarias: `TestAvailableSlots…`, `TestScheduleIsInTheClinicTimeZone` |
| RF8 | `citascheck`: `RF8 disponibilidad por servicio en un rango de fechas` |
| RF9 | `citascheck`: `RF9 reservar concede la cita`, `RF9 I1 un espacio tomado o solapado responde 409`, `RF9 las solicitudes inválidas…`, `RF9 permisos…`. Unitarias: `TestBookGrantsAValidSlot`, `TestBookRejectsInvalidInput` |
| RF10 | `citascheck`: `RF10 I7 reprogramar libera el espacio anterior…`, `RF10 si el espacio nuevo no está libre…`, `RF10 reprogramar con un profesional que no atiende el servicio…`. Unitarias: `TestRescheduleLocksPractitionersInIDOrder`, `TestRescheduleRejections` |
| RF11 | `citascheck`: `RF11 cancelar exige motivo y registra quién canceló`, `RF11 I7 el espacio cancelado vuelve a estar disponible…` |
| RF12 | `citascheck`: `RF12 el desenlace no se registra antes de la hora de inicio`, `RF12 RF13 desenlace de una cita ya iniciada, una sola vez` |
| RF13 | `citascheck`: `RF13 un estado final no admite ninguna transición`. Unitaria: `TestCanTransition` |
| RF14 | `agendacheck` (sección 3.5) y `internal/agenda/patients_test.go` |
| RF15 | `citascheck`: `RF15 una nota clínica sobre una cita atendida se acepta de punta a punta`, `RF15 la ruta interna de contexto de cita no se expone por el proxy`. Unitarias de `internal/expediente` |
| RF16 | `agendacheck`: las siete pruebas `RF16 …` (historial ordenado, motivo de cancelación y reprogramación, historial vacío, límite, permisos, entradas inválidas y zona horaria) y `I5 el historial no cruza clínicas`. Unitarias: `TestHistory…` de `internal/agenda/reports_test.go` |
| RF17 | `p1check`: 401 sin token, 403 con un rol que no corresponde y 200 con el adecuado. Unitarias de `internal/platform/auth`, entre ellas `TestPermissionMatrix` |
| RF18 | `agendacheck`: `RF18 cada acceso al contacto queda en la bitácora, y solo esos`. Pruebas de invariantes de auditoría y de entrega de relays (secciones 3.2 y 3.4) |
| RF19 | `agendacheck`: consulta de la bitácora por paciente. `leakcheck`: `RF19 Auditoría: solo el administrador de la clínica la consulta`. Unitarias de `internal/audit` |
| RF20 | `agendacheck`: las seis pruebas `RF20 …` (toda la clínica, un profesional, filtro por estado, solo la agenda propia, entradas inválidas y zona horaria) y `RF17 la agenda exige token…`. Unitarias: `TestAgenda…` de `internal/agenda/reports_test.go` |
| RF21 | `agendacheck`: las tres pruebas `RF21 …` (conteo contra la semilla, rango y estados en cero, entradas inválidas) y `RF17 el conteo exige token…`. Unitarias: `TestCountByStatus…` |

### 4.2 Invariantes

| Invariante | Pruebas |
|---|---|
| I1 | `citascheck`: `I1 carrera: muchos clientes por el último espacio, una sola reserva concedida`; `RF9 I1 un espacio tomado o solapado responde 409` |
| I2 | `citascheck`: `I2 el mismo paciente no puede tener dos citas solapadas con otro profesional`; `I2 carrera: el mismo paciente con dos profesionales a la vez…` |
| I3 | `citascheck`: `I3 no se reserva fuera del horario de atención`; `RF6 I3 un bloqueo retira la disponibilidad y rechaza reservas`. Unitarias: `TestWithinSchedule`, `TestBookRejectsUnavailableSlots` |
| I4 | `citascheck`: `I4 la duración la fija el servicio, no la petición` |
| I5 | `citascheck`: `I5 otra clínica no ve ni modifica citas, horarios, bloqueos ni disponibilidad`, `I5 un clinic_id falsificado…`. `agendacheck`: las seis pruebas `I5` de pacientes y bitácora, y las de historial, agenda y conteo. `p1check`: aislamiento en Tenancy y en el catálogo. `leakcheck`: las nueve pruebas `I5` de los cuatro servicios, entre ellas la matriz de las tres clínicas. `rls-test` (sección 3.8): el aislamiento lo hace el motor, aunque la consulta no filtre |
| I6 | Sección 3.2 (`audit-invariants-test`) y sección 3.1 (`db-security-test`) |
| I7 | `citascheck`: `RF10 I7 reprogramar libera el espacio anterior y ocupa el nuevo`; `RF11 I7 el espacio cancelado vuelve a estar disponible de inmediato` |
| I8 | `citascheck`: `I8 la disponibilidad no ofrece un espacio recién reservado, aunque estuviera en caché`; `I8 un cambio en los servicios del profesional también invalida la caché`. Unitarias: `TestInvalidateOrphansPreviousEntries`, `TestStaleReadCannotOverwriteAnInvalidation`, `TestFailedInvalidationDisablesTheCacheForThatAgenda` |
