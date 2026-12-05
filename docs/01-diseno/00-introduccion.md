# Documento de diseño

Este documento reúne el diseño de MediCitas: el modelo de datos, la estrategia de multi-tenancy, la arquitectura de servicios y la seguridad de la base de datos. Cada decisión viene con las alternativas que se consideraron y lo que se sacrificó.

**Estado:** los horarios, los bloqueos y las citas de Agenda ya están implementados. Sus decisiones de concurrencia y de caché están en la sección 5; en la sección 3 queda el resumen.

| Sección | Estado |
|---|---|
| 1. Modelo de datos: diagramas ER, 3FN y desnormalizaciones | Completo para las tablas existentes |
| 1.5 Índices por especialidad: medición | Completo |
| 1.6 Diccionario de datos | Completo |
| 2. Multi-tenancy: comparación y decisión | Completo, con RLS implementado en `agenda_db` y medido |
| 3. Arquitectura de servicios | Completo |
| 4. Seguridad de la base de datos y auditoría | Completo |
| 5. Concurrencia y caché: pregunta rectora, nivel de aislamiento, candados, disponibilidad y caché | Completo |

---

