## 1. Modelo de datos

### 1.1 Visión general

El sistema usa una instancia de PostgreSQL con **una base de datos por servicio**. Postgres no permite `JOIN` entre bases, así que la frontera entre servicios la impone el motor. Las referencias entre bases son **lógicas** (un identificador sin llave foránea) y se validan en la aplicación.

| Base | Servicio | Tablas | Migraciones |
|---|---|---|---|
| `tenancy_db` | Tenancy | `roles`, `clinics`, `users` | `migrations/tenancy` |
| `agenda_db` | Agenda | `clinics`, `specialties`, `services`, `practitioners`, `practitioner_services`, `patients`, `schedules`, `blocks`, `appointments`, `audit_outbox`, `audit_outbox_delivered` | `migrations/agenda` |
| `expediente_db` | Expediente | `clinical_notes`, `audit_outbox`, `audit_outbox_delivered` | `migrations/expediente` |
| `audit_db` | Auditoría | `audit_log` | `migrations/audit` |

Convenciones comunes a todo el modelo:

- Los identificadores son `UUID` generados por la base (`gen_random_uuid()`).
- Las fechas con hora son `TIMESTAMPTZ`.
- Toda tabla de datos de una clínica lleva la columna `clinic_id`.
- En Agenda, toda relación entre tablas de una clínica es una **llave foránea compuesta** `(clinic_id, id)`. Así el motor rechaza una fila que apunte a otra clínica (I5).

### 1.2 Diagramas entidad-relación

Se muestra un diagrama por base y uno con las referencias lógicas entre bases. Las líneas punteadas son referencias sin llave foránea.

#### Tenancy

```mermaid
erDiagram
    roles ||--o{ users : "asigna rol"
    clinics ||--o{ users : "agrupa"

    roles {
        varchar code PK
        text description
    }
    clinics {
        uuid id PK
        varchar identifier UK
        varchar name
        varchar timezone
        varchar status
        timestamptz created_at
    }
    users {
        uuid id PK
        varchar keycloak_subject UK
        varchar username UK
        uuid clinic_id FK "nulo solo para platform_admin"
        varchar role_code FK
        boolean active
        timestamptz created_at
        timestamptz updated_at
    }
```

#### Agenda

```mermaid
erDiagram
    clinics ||--o{ specialties : "define"
    clinics ||--o{ services : "ofrece"
    clinics ||--o{ practitioners : "emplea"
    clinics ||--o{ patients : "atiende"
    specialties ||--o{ services : "requiere"
    specialties ||--o{ practitioners : "tiene"
    practitioners ||--o{ practitioner_services : "atiende"
    services ||--o{ practitioner_services : "es atendido por"
    practitioners ||--o{ schedules : "atiende en"
    practitioners ||--o{ blocks : "se ausenta en"
    patients ||--o{ appointments : "reserva"
    practitioners ||--o{ appointments : "atiende"
    services ||--o{ appointments : "define la duración de"
    appointments ||--o| appointments : "se reprograma en"
    audit_outbox ||--o| audit_outbox_delivered : "se entrega"

    clinics {
        uuid id PK
        varchar timezone
        timestamptz provisioned_at
    }
    specialties {
        uuid id PK
        uuid clinic_id FK
        varchar name "único por clínica sin distinguir mayúsculas"
        timestamptz created_at
    }
    services {
        uuid id PK
        uuid clinic_id FK
        varchar name "único por clínica"
        int duration_minutes
        uuid specialty_id FK
        boolean active
        timestamptz created_at
    }
    practitioners {
        uuid id PK
        uuid clinic_id FK
        uuid user_id UK
        varchar user_subject UK
        varchar display_name
        uuid specialty_id FK
        boolean active
        timestamptz created_at
    }
    practitioner_services {
        uuid clinic_id FK
        uuid practitioner_id PK, FK
        uuid service_id PK, FK
    }
    patients {
        uuid id PK
        uuid clinic_id FK
        varchar identification "único por clínica"
        varchar first_name
        varchar last_name
        date birth_date
        varchar phone "contacto, auditado"
        varchar email "contacto, auditado"
        varchar address "contacto, auditado"
        boolean active
        timestamptz created_at
        timestamptz updated_at
    }
    schedules {
        uuid id PK
        uuid clinic_id FK
        uuid practitioner_id FK
        smallint weekday "1 lunes a 7 domingo"
        time start_time "hora local de la clínica"
        time end_time
        timestamptz created_at
    }
    blocks {
        uuid id PK
        uuid clinic_id FK
        uuid practitioner_id FK
        timestamptz starts_at
        timestamptz ends_at
        varchar reason
        varchar created_by "subject de Keycloak"
        timestamptz created_at
    }
    appointments {
        uuid id PK
        uuid clinic_id FK
        uuid patient_id FK
        uuid practitioner_id FK
        uuid service_id FK
        timestamptz starts_at
        timestamptz ends_at "calculado por trigger (I4)"
        varchar status "booked, attended, no_show, cancelled, rescheduled"
        uuid rescheduled_from_id FK "cita anterior, si es una reprogramación"
        varchar created_by "subject de Keycloak"
        timestamptz created_at
        varchar closed_by "quién la sacó de booked"
        timestamptz closed_at
        varchar cancellation_reason "solo si está cancelada"
    }
    audit_outbox {
        uuid event_id PK
        uuid clinic_id
        text actor_subject
        text actor_username
        text action
        uuid patient_id
        text resource_type
        uuid resource_id
        timestamptz occurred_at
        text source_service
        timestamptz created_at
    }
    audit_outbox_delivered {
        uuid event_id PK, FK
        timestamptz delivered_at
    }
```

Las llaves foráneas hacia `specialties`, `services`, `practitioners` y `patients`, entre `practitioner_services` y sus padres, y las de `schedules`, `blocks` y `appointments` son **compuestas** `(clinic_id, id)`. El diagrama las dibuja como una sola línea para mantenerlo legible.

#### Expediente

```mermaid
erDiagram
    audit_outbox ||--o| audit_outbox_delivered : "se entrega"

    clinical_notes {
        uuid id PK
        uuid clinic_id
        uuid appointment_id "único por clínica"
        uuid patient_id
        text practitioner_subject
        text content
        timestamptz created_at
    }
    audit_outbox {
        uuid event_id PK
        uuid clinic_id
        text actor_subject
        text actor_username
        text action
        uuid patient_id
        text resource_type
        uuid resource_id
        timestamptz occurred_at
        text source_service
        timestamptz created_at
    }
    audit_outbox_delivered {
        uuid event_id PK, FK
        timestamptz delivered_at
    }
```

#### Auditoría

```mermaid
erDiagram
    audit_log {
        uuid event_id PK
        uuid clinic_id
        text actor_subject
        text actor_username
        text action
        uuid patient_id
        text resource_type
        uuid resource_id
        timestamptz occurred_at
        text source_service
        timestamptz received_at
    }
```

#### Referencias lógicas entre bases

```mermaid
erDiagram
    TENANCY_CLINICS ||..o| AGENDA_CLINICS : "proyección de id y timezone"
    TENANCY_USERS ||..o| AGENDA_PRACTITIONERS : "user_id y user_subject"
    AGENDA_PATIENTS ||..o{ EXPEDIENTE_CLINICAL_NOTES : "patient_id"
    AGENDA_AUDIT_OUTBOX ||..o| AUDIT_AUDIT_LOG : "entrega por event_id"
    EXPEDIENTE_AUDIT_OUTBOX ||..o| AUDIT_AUDIT_LOG : "entrega por event_id"
```

Ninguna de estas relaciones tiene llave foránea, porque cada extremo vive en una base distinta. La coherencia se mantiene así:

- **Clínicas:** Tenancy crea la clínica y la proyecta a Agenda con una saga, con compensación si falla.
- **Profesionales:** Agenda consulta a Tenancy, con el token del usuario, antes de registrar un profesional.
- **Notas clínicas:** Expediente verifica la cita con Agenda antes de aceptar una nota. Esa verificación espera a que existan las citas.
- **Auditoría:** el relay entrega los eventos de forma idempotente por `event_id`.

