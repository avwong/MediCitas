# Datos sintéticos de rendimiento

Generador de datos de prueba de la Etapa 2. Carga PostgreSQL y deja que el extractor real produzca el Parquet contratado. No reemplaza las semillas ni `datos/control/`. El experimento de optimización de Spark usa su propio conjunto sintético ([10-optimizacion.md](../../docs/03-etapa2/10-optimizacion.md)).

## Ejecutar

Desde la raíz, Docker Compose usa las credenciales públicas de `.env.example` únicamente en este entorno separado. No necesita preparar ni leer `.env`. Usar un nombre de proyecto nuevo para cada conjunto:

```sh
docker compose -p medicitas-bench-01 -f datos/rendimiento/docker-compose.yml --env-file .env.example run --build --rm generator --rows 100000 --seed 2026 --start 2025-01-01 --end 2026-01-01 --clinics 3 --professionals 12
docker compose -p medicitas-bench-01 -f datos/rendimiento/docker-compose.yml --env-file .env.example run --build --rm extractor run --mode initial
docker compose -p medicitas-bench-01 -f datos/rendimiento/docker-compose.yml --env-file .env.example run --rm --no-deps extractor run --mode incremental
```

El último comando debe extraer cero citas si no hubo modificaciones. El generador se niega a cargar sobre Agenda no vacía: otro intento requiere otro proyecto, no borrar ni sobreescribir citas. Las migraciones, los roles ETL y la marca de base de rendimiento se inicializan automáticamente. No publica puertos, no monta volúmenes del desarrollo y no arranca las API, Keycloak ni Airflow.

| Opción | Predeterminado | Restricción |
| --- | --- | --- |
| `--rows` | 100000 | Al menos diez filas por clínica; incluye originales y nuevas por reprogramación. |
| `--seed` | 2026 | Entero; determina UUID, asignación de profesionales y anticipación. |
| `--start`, `--end` | 2025-01-01, 2026-01-01 | Inicio inclusivo, fin exclusivo; periodo ya terminado. Inicio desde 2020-02-01 y fin hasta 2036-01-01, dentro del calendario dimensional. |
| `--clinics` | 3 | 3 a 64; incluye zonas Costa Rica y Bogotá. |
| `--professionals` | 12 | 3 a 1000 por clínica; tres especialidades y tres servicios por clínica. |
| `--dry-run` | Desactivado | Calcula distribución y huella sin abrir bases. |

Para calcular solamente la huella, sin arrancar PostgreSQL:

```sh
docker compose -p medicitas-bench-01 -f datos/rendimiento/docker-compose.yml --env-file .env.example run --build --no-deps --rm generator --rows 100000 --seed 2026 --dry-run
```

Ejecutar dentro de la imagen evita depender de Python, Psycopg o la base de zonas horarias instalada en Windows.

## Qué representa

Las clínicas reciben diez citas mínimas y el resto se reparte con pesos 5:3:2 (peso 2 para clínicas adicionales). Hay cinco estados: aproximadamente 40 % atendidas, 30 % reservadas, 10 % ausentes, 10 % canceladas y 10 % reprogramadas. Las reprogramadas tienen una cita nueva en la misma clínica, con el mismo profesional y paciente, creada al cerrar la original. Un grupo incompleto no deja una reprogramación sin sucesora.

Se distribuyen intervalos de 30 minutos entre 08:00 y 16:00 locales, a lo largo del periodo; los servicios duran 15 o 30 minutos. Se crean horarios válidos los siete días y ningún bloqueo. Se rechaza un volumen que exceda la capacidad: aumentar periodo o profesionales. Este conjunto permite comparar meses, clínicas y especialidades con distribución desigual; no modela una población clínica real.

Los nombres y pacientes son explícitamente sintéticos, sin teléfonos, correos ni direcciones. Los usuarios técnicos de Tenancy solo completan referencias del conjunto: no son cuentas habilitadas para iniciar sesión en Keycloak. La carga es una preparación de datos con roles `owner`, no una prueba de la API ni del outbox de auditoría.

Todas las citas se insertan reservadas y los desenlaces se aplican por `UPDATE`, manteniendo triggers, FK, RLS y restricciones de exclusión. La versión queda en 1 para reservadas y 2 para finales. Agenda confirma el conjunto completo en una transacción; Tenancy confirma sus dimensiones primero. Ante un fallo de Agenda, repetir con los mismos parámetros reutiliza las claves de Tenancy sin sobrescribirlas. Para cambiar parámetros, usar otro proyecto.

## Reproducibilidad y mediciones

La salida JSON incluye parámetros, conteos por clínica/estado/mes UTC, `business_sha256` y `load_seconds`. La huella cubre las columnas de negocio generadas en orden estable. Misma versión de código, parámetros y semilla producen la misma huella; cambiar semilla la cambia. Los timestamps de modificación que mantienen los triggers y los ids/cortes de extracción reflejan el momento real de carga: no se espera igualdad byte a byte del Parquet entre ejecuciones.

`load_seconds` mide generación y confirmación en PostgreSQL, sin build ni inicio de contenedores. El extractor informa por separado espera de bloqueo, pausa de escrituras, validación y tiempo total. Guardar ambas salidas junto con versión del código, recursos Docker y parámetros. Para una comparación de Spark, reutilizar exactamente los mismos lotes y controlar cachés/calentar ambas variantes; esos resultados pertenecen al ETL y no se infieren de la rapidez del generador. Las mediciones verificadas están en [la guía del entorno](../../docs/03-etapa2/07-entorno-reproducible.md).

## Pruebas y limpieza

Prueba reproducibilidad, capacidad, periodos, reprogramación, igualdad de las filas cargadas, versiones, horario, rechazo real de solapamientos/FK y denegación de acceso ETL a pacientes:

```sh
docker compose -p medicitas-generator-test -f datos/rendimiento/docker-compose.yml --env-file .env.example run --build --rm generator --rows 1000 --seed 2026
docker compose -p medicitas-generator-test -f datos/rendimiento/docker-compose.yml --env-file .env.example run --rm --no-deps --entrypoint python generator /repo/tests/rendimiento/test_generate.py
```

Conservar los lotes mientras el equipo los necesite. Para retirar solamente los contenedores del conjunto, usar `down` sin `--volumes`. Cuando se decida descartar **ese proyecto de prueba**, por ejemplo:

```sh
docker compose -p medicitas-generator-test -f datos/rendimiento/docker-compose.yml --env-file .env.example --profile '*' down --volumes
```

No aplicar ese comando al proyecto de trabajo ni al warehouse compartido.
