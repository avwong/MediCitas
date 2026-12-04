# Pruebas

Este documento explica cómo ejecutar las pruebas y qué demuestra cada una. Incluye la trazabilidad de cada requisito funcional y cada invariante a las pruebas que lo cubren (sección 4).

## 1. Verificación completa con un solo comando

PowerShell:

~~~powershell
powershell -ExecutionPolicy Bypass -File .\scripts\verify-p1.ps1
~~~

Linux, macOS o Git Bash:

~~~bash
sh ./scripts/verify-p1.sh
~~~

El comando ejecuta, en orden:

1. las pruebas unitarias (`go test ./...`);
2. el análisis estático (`go vet ./...`);
3. la validación del Compose;
4. el arranque de la pila completa;
5. todas las pruebas de integración de la sección 3.

Ninguno de los dos scripts elimina los volúmenes de PostgreSQL. Usan un límite de paralelismo de Compose de uno, para que también funcionen en máquinas con pocos recursos.

## 2. Pruebas unitarias y comprobaciones estáticas

~~~bash
go test ./...
go vet ./...
docker compose config --quiet
~~~

Validan el comportamiento de los paquetes, las reglas de autorización, la lógica de transacciones y del outbox, las reglas de RF14 y RF15, y el modelo de Compose. Las pruebas unitarias aíslan la lógica con dobles falsos (almacén, transacción y auditoría), así que no necesitan Docker ni datos.

**Pacientes (RF14), en `internal/agenda/patients_test.go`.** Cada prueba indica en un comentario `Cubre` el requisito o invariante que sostiene (RF14, RF18, I5). Verifican, entre otras cosas:

- que una entrada inválida se rechace antes de abrir la transacción;
- que crear, actualizar y leer escriban el evento de auditoría correspondiente;
- que la operación falle, y no devuelva el contacto, si el evento de auditoría no se puede guardar;
- que el listado no audite;
- que todas las operaciones usen la clínica del actor y que ninguna entrada tenga un campo de clínica.

**Historial, agenda del día y conteo por estado (RF16, RF20, RF21), en `internal/agenda/reports_test.go`.** Cada prueba indica en un comentario `Cubre` el requisito o invariante que sostiene. Verifican, entre otras cosas:

- que las fechas, el estado, el profesional, el rango y el id del paciente se validen antes de abrir la transacción, incluido el límite de 366 días;
- que el historial de un paciente que no existe en la clínica sea 404 sin consultar sus citas, que el límite por defecto sea 50 y el máximo 200, y que el profesional lo consulte igual que los demás roles;
- que la agenda sin profesional sea la de toda la clínica, y que un profesional pedido que no existe en la clínica sea 404;
- que un profesional reciba su propia agenda por defecto y no pueda ver la de otro (403);
- que las horas salgan en la zona de la clínica;
- que el paciente de la agenda no tenga campos de contacto;
- que el conteo devuelva siempre los cinco estados, con cero cuando no hay citas, y sume el total;
- que todas las consultas usen la clínica del actor, en transacciones de solo lectura;
- los permisos de cada rol sobre el historial, la agenda y el conteo.

**Horarios, disponibilidad, citas y caché (RF5 a RF13), en `internal/agenda/scheduling_test.go`, `appointments_test.go` y `availability_cache_test.go`.** Cada prueba indica en un comentario `Cubre` lo que sostiene. Verifican, entre otras cosas:

- el cálculo de los espacios a partir del horario, los bloqueos, las citas y la duración del servicio, en la zona horaria de la clínica;
- la máquina de estados de la cita: desde `booked` hacia los cuatro estados finales, y ninguna salida de un estado final;
- que una reserva fuera del horario, dentro de un bloqueo o con un profesional que no atiende el servicio se rechace sin insertar nada;
- que reprogramar hacia otro profesional bloquee las dos filas en orden de id y cierre la cita anterior antes de crear la nueva;
- que una invalidación deje huérfanas las entradas anteriores de la caché, y que una lectura vieja no pueda pisar una invalidación;
- que, si Redis no responde al invalidar, esa agenda deje de servirse desde la caché hasta que la invalidación se logre.

**Notas clínicas (RF15).** Verifican, entre otras cosas:

- que solo el profesional autorizado llegue al verificador de Agenda;
- que una cita no atendida sea rechazada;
- que una cita de otro profesional no se revele;
- que clínica, paciente y profesional no puedan ser inventados desde el cuerpo de la petición;
- que la escritura genere `clinical_note.write` y la lectura `clinical_note.read`;
- que la lectura auditada utilice una transacción de lectura y escritura;
- que el token original del usuario se reenvíe al adaptador de Agenda.

