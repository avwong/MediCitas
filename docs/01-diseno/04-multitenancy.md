## 2. Multi-tenancy

### 2.1 Qué debe lograr

El invariante **I5** dice: ningún dato de una clínica resulta accesible desde otra, por ninguna ruta ni combinación de parámetros. Es el corazón del producto, porque una fuga entre clínicas expone datos clínicos de personas.

Hay tres cosas que la estrategia debe resistir:

1. **Un error del programador:** una consulta que olvida filtrar por clínica.
2. **Un cliente malicioso:** quien manipula un identificador o un parámetro para alcanzar otra clínica.
3. **Un servicio comprometido:** un servicio que intenta leer datos que no son suyos.

### 2.2 Estrategias consideradas

| Estrategia | Cómo funciona |
|---|---|
| **A. Esquema (o base) por tenant** | Cada clínica tiene su propio esquema con sus propias tablas. Las consultas se dirigen al esquema de la clínica |
| **B. Columna discriminadora** | Todas las clínicas comparten las tablas, y cada fila lleva `clinic_id`. Cada consulta filtra por esa columna. Las llaves foráneas compuestas `(clinic_id, id)` impiden relacionar filas de clínicas distintas |
| **C. Row-Level Security (RLS)** | Todas las clínicas comparten las tablas, y el motor aplica una política que oculta las filas que no son de la clínica de la sesión, sin importar lo que diga la consulta |

#### Comparación

| Criterio | A. Esquema por tenant | B. Columna discriminadora | C. RLS |
|---|---|---|---|
| **Aislamiento ante un error de consulta** | Alto: una consulta sin filtro solo ve su esquema | **Bajo por sí solo:** una consulta sin `WHERE clinic_id` ve todo | Alto: el motor filtra aunque la consulta no lo haga |
| **Aislamiento relacional** (una fila no apunta a otra clínica) | Natural, porque no comparten tablas | Se logra con llaves foráneas compuestas | No lo da por sí solo, porque las políticas filtran lecturas y escrituras, pero no relaciones |
| **Costo operativo con muchas clínicas** | Alto: cada clínica nueva crea tablas, y cada migración se aplica N veces | **Bajo:** una migración sirve a todas | Bajo: una migración sirve a todas |
| **Alta de una clínica** | Crea un esquema y todas sus tablas | **Una fila** | Una fila |
| **Migraciones de esquema** | Hay que recorrer todos los esquemas y se puede dejar a unos desactualizados | **Una sola vez** | Una sola vez |
| **Consultas entre clínicas** (administración de plataforma, métricas) | Difíciles: hay que unir esquemas | **Simples** | Simples, con un rol que omite la política |
| **Conexiones y caché de planes** | Cada esquema tiene sus propios objetos, lo que reduce el aprovechamiento de planes y conexiones | **Aprovecha un solo conjunto de tablas** | Igual que B |
| **Riesgo de fuga por descuido del programador** | Bajo | **El más alto: depende de no olvidar el filtro en cada consulta** | Bajo |
| **Respaldo o restauración de una sola clínica** | **Fácil** | Difícil: hay que extraer sus filas | Difícil |
| **Rendimiento** | Bueno | Bueno, con índices que empiezan por `clinic_id` | Depende: el motor evalúa la política en cada fila. **Medido:** con el filtro explícito, de 0,02 a 0,06 ms más por consulta rápida y sin diferencia medible en las largas (sección 2.7) |

### 2.3 Decisión

**Mecanismo principal: B, columna discriminadora, reforzada con llaves foráneas compuestas y con el `clinic_id` tomado del token firmado.** **Como segunda estrategia, comparada y activable: C, RLS**, que se implementa en paralelo y se mide sobre las mismas consultas (módulo del grupo de tres).

Esta decisión es la misma que sostiene I5 en la sección 3.4. Aquí se justifica.

**Por qué B y no A**

- **El producto es SaaS con muchas clínicas.** Con esquema por tenant, cada clínica nueva obliga a crear y migrar un esquema completo. El alta de una clínica es una fila (RF1) y es parte de una saga que debe ser simple y con compensación.
- **Las migraciones se aplican una sola vez.** Con A habría que aplicarlas a cada esquema, y un fallo a mitad deja clínicas con versiones distintas.
- **La administración de plataforma necesita ver todas las clínicas** (listarlas y aprovisionarlas), algo que con A obliga a unir esquemas.
- **Las llaves foráneas compuestas dan el aislamiento relacional** que A daría de forma natural, y lo hacen dentro de un mismo conjunto de tablas.

**Por qué no basta B por sí solo**

El punto débil de B es que el aislamiento depende de que **cada consulta** incluya el filtro. Un solo `SELECT` sin `WHERE clinic_id` es una fuga. Por eso B se combina con otras capas (sección 2.4), y por eso existe RLS como segunda estrategia: lo que B deja en manos del programador, RLS lo deja en manos del motor.

**Por qué RLS como segunda estrategia y no como principal**

- Su rendimiento depende de las políticas y de los índices. Se midió (sección 2.7): con el filtro explícito el costo es mínimo, y sin él es mayor y más variable.
- No resuelve el aislamiento relacional entre tablas, que sí resuelven las llaves foráneas compuestas.
- Se implementó y se midió antes de decidir si pasa a ser obligatorio. El resultado está en la sección 2.7.

### 2.4 Cómo se implementa

La protección tiene varias capas independientes. Si una falla, las otras siguen:

| Capa | Mecanismo | Dónde |
|---|---|---|
| **1. Identidad** | El `clinic_id` viaja **firmado** en el token de Keycloak. Los servicios validan la firma, el emisor, la expiración y el destinatario | `internal/platform/auth` |
| **2. La clínica no viene de la petición** | La clínica sale del actor autenticado. Las entradas de las rutas no tienen un campo de clínica, y un `clinic_id` falsificado en el cuerpo o en la consulta se ignora | Servicios y *handlers* |
| **3. Filtro en cada consulta** | Toda consulta recibe la clínica del actor y filtra por `clinic_id` junto con el identificador del recurso | Almacenes (`store`) |
| **4. Transacción con clínica** | Toda operación corre dentro de `TxManager` con `ClinicID`, que fija `app.clinic_id` solo durante la transacción (`set_config` local). Así una conexión del pool nunca arrastra una clínica a otra petición, y las políticas de RLS pueden leerla | `internal/platform/database/tx.go` |
| **5. Restricciones del motor** | Llaves foráneas compuestas `(clinic_id, id)` en Agenda. El motor rechaza una fila que apunte a otra clínica | Migraciones |
| **6. Respuesta sin filtraciones** | Un recurso de otra clínica responde **404**, igual que uno inexistente, para no revelar que existe. Una violación de llave foránea se traduce también a 404 | `database.MapError` |
| **7. Una base por servicio** | Cada servicio solo puede conectarse a su propia base. Un servicio comprometido no alcanza las demás | Roles de PostgreSQL |
| **8. Roles sin atajos** | Los roles de la aplicación son `NOSUPERUSER` y `NOBYPASSRLS`. No pueden omitir las políticas de RLS | Sección 4 |
| **9. Row-Level Security en Agenda** | Una política por tabla en `agenda_db` deja ver y escribir solo las filas de la clínica de la transacción, aunque una consulta olvide el filtro. Sin clínica en la transacción no se ve ninguna fila (sección 2.7) | Migración `0009` |

### 2.5 Compromisos aceptados

| Compromiso | Qué se sacrifica | Por qué se acepta |
|---|---|---|
| **El filtro depende del programador** | Con B, una consulta sin filtro es una fuga | Se mitiga con las capas 3 a 6, con pruebas automáticas, y con RLS como segunda capa |
| **Respaldo por clínica** | No se puede restaurar fácilmente a una sola clínica | No es un requisito de esta etapa. Se extraerían sus filas por `clinic_id` |
| **`clinic_id` repetido en cada tabla hija** | Una columna más y llaves compuestas más anchas | Es el precio del aislamiento relacional (ver desnormalización 1 en 1.4) |
| **Un vecino ruidoso** | Una clínica muy activa comparte tablas e índices con las demás | Con el tamaño de esta etapa no es un riesgo real. Los índices empiezan por `clinic_id` |
| **Tokens de vida corta, no inmediatos** | Un cambio de clínica o de rol surte efecto al vencer el token (5 minutos) | Compromiso documentado en la sección 3.5 |

### 2.6 Cómo se demuestra I5

El enunciado pide demostrar I5 con pruebas automáticas que incluyan **intentos deliberados de fuga**. Hoy existen estas:

| Prueba | Qué intenta | Dónde |
|---|---|---|
| Aislamiento de pacientes | Leer o modificar un paciente de otra clínica, listarlo con `clinic_id` manipulado en el cuerpo y en la consulta, y buscar su identificación desde otra clínica | `cmd/agendacheck` (contra la pila real) |
| Aislamiento de la bitácora | Consultar desde otra clínica los eventos de auditoría de un paciente ajeno | `cmd/agendacheck` |
| La clínica sale del actor | Verificar que todas las operaciones de pacientes usan la clínica del actor, y que ninguna entrada tiene un campo de clínica | `internal/agenda/patients_test.go` (unitarias) |
| Aislamiento de servicios y usuarios | Leer servicios y usuarios de otra clínica, con la clínica falsificada en un encabezado | `cmd/p1check` |
| Aislamiento de citas, horarios y bloqueos | Leer o modificar citas, horarios, bloqueos y disponibilidad de otra clínica, también con un `clinic_id` falsificado en el cuerpo o en la consulta | `cmd/citascheck` |
| Aislamiento del historial, la agenda y el conteo | Ver el historial de un paciente, la agenda de un profesional o los conteos de otra clínica, con parámetros manipulados | `cmd/agendacheck` |
| Fronteras entre bases | Conectarse con las credenciales de un servicio a la base de otro | `db-security-test` |
| Row-Level Security | Con el rol real de la aplicación, leer sin ningún filtro de clínica: sin clínica en la sesión no se ve nada, y con una clínica solo sus filas, en las nueve tablas. Insertar, mover o modificar filas de otra clínica | `rls-test` (contra la base real) |
| Matriz de las tres clínicas | Desde cada clínica, leer y modificar servicios, profesionales, pacientes, historiales, agendas, usuarios y notas clínicas de las otras dos, con `clinic_id` y `X-Clinic-Id` manipulados. Después comprueba que nada cambió | `cmd/leakcheck` (contra la pila real) |
| Listados | Que los listados de usuarios, servicios, profesionales, pacientes y bitácora de cada clínica no traigan nada de otra, con parámetros manipulados | `cmd/leakcheck` |
| Alta con la clínica falsificada | Crear un usuario pidiendo otra clínica en el cuerpo, la consulta y la cabecera: queda en la del token | `cmd/leakcheck` |
| Notas clínicas | Leer una nota ajena: de otra clínica, de otro profesional de la misma clínica o con un rol sin permiso | `cmd/leakcheck` |
| Bitácora | Que cada administrador solo vea eventos de su clínica, y que filtrar por un paciente o usuario de otra no devuelva nada | `cmd/leakcheck` |
| Rutas internas | Alcanzar `/internal/...` por el proxy, ni siquiera con un token de administrador | `cmd/leakcheck` |

`cmd/leakcheck` cubre los cuatro servicios: Tenancy, Agenda, Expediente y Auditoría. Empieza con una prueba de control que lee los recursos propios de cada clínica, para que un 404 de las demás pruebas signifique aislamiento y no una ruta inexistente.

### 2.7 RLS en `agenda_db` y mediciones

RLS es la segunda estrategia de la sección 2.3, y ya está implementada en `agenda_db` (migración `0009`). Funciona **junto** con el filtro `clinic_id` de cada consulta y no lo reemplaza.

**Qué se implementó**

- **Una política por tabla**, llamada `clinic_isolation`, en las nueve tablas con datos de clínica: `clinics`, `specialties`, `services`, `practitioners`, `practitioner_services`, `patients`, `schedules`, `blocks` y `appointments`.
- **La misma regla para leer y escribir.** `USING` limita lo que se ve, se actualiza o se borra, y `WITH CHECK` impide insertar o mover filas hacia otra clínica.
- **La clínica sale de `app.clinic_id`**, que `TxManager` fija con `set_config` local en cada transacción. La función `current_clinic_id()` la lee.
- **Falla hacia el lado seguro.** Sin `app.clinic_id`, `current_clinic_id()` es `NULL` y no se ve ninguna fila.
- **Quién queda sujeto.** Los roles de la aplicación (`agenda_app` y `agenda_readonly`) son `NOBYPASSRLS` y no son dueños de las tablas. `agenda_owner` sí es dueño y no pasa por las políticas, pero solo se usa para migrar. No se activó `FORCE ROW LEVEL SECURITY`, para que una migración de datos futura no deje de actualizar filas sin avisar. Las semillas corren como superusuario.

**Qué hubo que cambiar para que funcione.** Con RLS, una lectura que no fija la clínica no ve nada. Hasta entonces varias lecturas usaban el pool directo: cinco consultas del catálogo y unas veinte lecturas de horarios, disponibilidad y citas. Ahora todas corren dentro de `TxManager`, en una transacción de solo lectura con la clínica del token. Cuesta unos viajes más a la base por lectura (abrir la transacción, fijar la clínica y cerrarla), y a cambio la regla «toda consulta corre en `TxManager`» se cumple sin excepciones en las tablas con RLS.

**Las dos excepciones, y por qué**

| Excepción | Por qué | Cómo se acota |
|---|---|---|
| `audit_outbox` y `audit_outbox_delivered` no tienen RLS | Son la cola que el relay lee de **todas** las clínicas para entregar a Auditoría. El relay no actúa en nombre de una clínica, y con RLS no vería ningún evento | Son append-only (I6) y solo llevan identificadores, nunca datos de contacto |
| `practitioner_clinic_of_user(uuid)` es `SECURITY DEFINER` | Tenancy avisa a Agenda cuando un usuario deja de ser profesional. Esa llamada interna trae el id del usuario pero no su clínica, así que no hay con qué fijar `app.clinic_id` | Devuelve solo la clínica. Con ella, la escritura corre bajo las políticas como cualquier otra. Solo la puede ejecutar `agenda_app`, y tiene el `search_path` fijo |

**Cómo se demuestra.** `rls-test` (sección 3.8 de [`02-pruebas/02-integracion.md`](../02-pruebas/02-integracion.md)) usa el rol real de la aplicación y consultas **sin ningún filtro de clínica**. Además, las pruebas de integración de los cuatro servicios siguen pasando con RLS activo, lo que demuestra que la aplicación funciona bajo las políticas.

**Mediciones: filtro `clinic_id` (B) contra RLS (C)**

Se compararon tres estrategias sobre las mismas seis consultas de la aplicación. El script es `deploy/postgres/bench-rls.sql` y se puede repetir: corre en una transacción que se deshace.

| Estrategia | Qué es |
|---|---|
| **B** | Filtro `clinic_id` en la consulta, sin RLS (rol dueño de las tablas, que no pasa por las políticas) |
| **C1** | Filtro `clinic_id` **y** RLS, con el rol de la aplicación. Es lo que hace Agenda hoy |
| **C2** | Solo RLS, con el rol de la aplicación y **sin ningún filtro de clínica** en la consulta |

Los datos son 100 clínicas, con 30.000 pacientes, 2.000 profesionales y 200.000 citas, y se mide la clínica 50. Cada consulta se ejecuta entre 100 y 500 veces por ronda, planificándola de nuevo cada vez, en 5 rondas con el orden de las estrategias rotado. La ronda 1 calienta la caché y no cuenta. Se ejecutó el script completo **dos veces**. La tabla muestra la **mediana de las rondas 2 a 5**, en milisegundos por consulta.

| Consulta | Corrida 1: B / C1 / C2 | Corrida 2: B / C1 / C2 |
|---|---|---|
| Q1 leer un paciente por id | 0,116 / 0,139 / 0,131 | 0,133 / 0,152 / 0,164 |
| Q2 listado de pacientes (50, por nombre) | 0,214 / 0,256 / 0,251 | 0,245 / 0,309 / 0,315 |
| Q3 agenda del día de toda la clínica (RF20) | 1,924 / 1,843 / 3,155 | 2,253 / 2,089 / 2,392 |
| Q4 historial de un paciente (RF16) | 0,594 / 0,673 / 0,827 | 0,879 / 0,796 / 1,020 |
| Q5 conteo por estado en 10 días (RF21) | 2,934 / 2,922 / 3,046 | 4,607 / 3,559 / 3,824 |
| Q6 citas reservadas de un profesional en una franja (RF7) | 0,169 / 0,193 / 0,196 | 0,199 / 0,252 / 0,307 |
| **Suma de las seis** | **5,950 / 6,025 / 7,604** | **8,315 / 7,155 / 8,021** |

**Qué muestran los números**

- **El ruido de la máquina es mayor que las diferencias entre estrategias.** Con el mismo script, el total de B pasó de 5,950 a 8,315 ms entre las dos corridas, un 40 % de variación. En cambio C1 contra B da +1,3 % en la corrida 1 y -14 % en la 2. Con esta evidencia **no se puede afirmar que RLS haga más lenta una consulta larga**.
- **Hay un costo fijo pequeño y consistente.** En las tres consultas rápidas (Q1, Q2 y Q6), C1 fue más lento que B en las dos corridas, entre 0,02 y 0,06 ms por consulta (14 % a 27 %). Es el costo de evaluar la política y de planificar la consulta con ella. En las consultas largas (Q3, Q4 y Q5) la diferencia cambia de signo entre corridas y se pierde en el ruido.
- **Quitar el filtro explícito (C2) no gana nada.** C2 resultó igual o más lento que C1 en el total de las dos corridas (+26 % y +12 %), y fue el peor en Q3 y Q4 en la corrida 1. Una explicación posible, **que no se verificó**, es que con la política el planificador compara contra una expresión que depende de `app.clinic_id` y no contra una constante, por lo que estima peor cuántas filas devuelve.
- **El plan no cambia.** En el plan de Q3, la política de RLS aparece como una condición de índice más (`clinic_id = (NULLIF(current_setting('app.clinic_id', true), ''))::uuid`) sobre los mismos índices que usa B (`idx_appointments_practitioner_day` y `patients_clinic_id_unique`). En Q5 aparece igual, en la condición del recorrido de la tabla de citas. RLS no impide usar los índices que empiezan por `clinic_id`.

**Limitaciones de esta medición**

- **Es una sola máquina**, con PostgreSQL en Docker, con los datos en memoria y sin concurrencia. Mide el motor, no la red.
- **Las consultas duran décimas de milisegundo.** A esa escala el ruido es del mismo orden que las diferencias, por eso se reporta la mediana de cuatro rondas y se repitió la corrida. Aun así, una diferencia de 0,02 ms no es una conclusión.
- **No incluye el costo de la transacción.** Para que las políticas vean `app.clinic_id`, cada lectura corre ahora dentro de `TxManager`, con unos viajes más a la base por lectura. Eso se mide en la red y no dentro del motor, así que esta medición no lo cuenta.
- **No es una medición de carga.** No hay clientes concurrentes, y el volumen (200.000 citas) es el de decenas de clínicas, no el de un servicio con miles.

**Decisión**

1. **RLS queda activo y obligatorio en las nueve tablas con datos de clínica de `agenda_db`**, como segunda capa. Su costo con el filtro explícito, de 0,02 a 0,06 ms por consulta rápida y sin diferencia medible en las largas, no es un motivo para dejarlo opcional.
2. **No sustituye al filtro `clinic_id`.** Quitar el filtro y confiar solo en RLS (C2) no fue más rápido que C1 en el total de ninguna de las dos corridas, y además quita la defensa de la primera capa. B sigue siendo el mecanismo principal y C es la red de seguridad cuando una consulta olvida el filtro, que es justo el punto débil de B.
3. **Lo que cuesta RLS no es velocidad.** Cuesta que toda consulta corra en una transacción con la clínica fijada, lo que obligó a cambiar unas veinticinco lecturas. Cuesta también dos excepciones documentadas (`audit_outbox` y `practitioner_clinic_of_user`) y que una consulta que olvida la clínica devuelva cero filas en lugar de un error, lo cual es más difícil de depurar.
4. **No se extendió a los otros servicios.** RLS está solo en `agenda_db`, como pedía el módulo. Expediente sería el candidato natural, porque guarda las notas clínicas, pero no se hizo.

---

