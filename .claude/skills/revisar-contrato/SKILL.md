---
name: revisar-contrato
description: Revisa que un archivo o componente de la Etapa 2 (extractor, ETL, DDL del warehouse, indicadores, Superset) cumpla docs/03-etapa2/01-contratos.md. Úsalo cuando se pida validar, auditar o comparar código, esquemas o datos contra los contratos de datos.
argument-hint: "[ruta o componente]"
allowed-tools: Read Grep Glob
---

# Revisar contra los contratos

Objetivo: detectar incumplimientos de `docs/03-etapa2/01-contratos.md` en `$ARGUMENTS` (si está vacío, pregunta qué revisar). Solo lectura: no edites nada.

## Pasos

1. Lee `docs/03-etapa2/01-contratos.md` completo (si no lo has leído en esta conversación).
2. Identifica qué contrato aplica al objetivo:
   - Extractor → contrato 1 (§2): estructura `/data/raw/batch_id=...`, `_MANIFEST.json` al final, columnas y tipos, filas por entidad, columnas prohibidas.
   - ETL / DDL → contrato 2 (§3): columnas de `fact_cita` y `dim_*`, particion `mes_atencion`, reglas de versión, SCD2, tablas `ctl_*`.
   - Indicadores / Superset → §6: fórmulas y casos `NULL`.
3. Comprueba esta lista; cada ítem termina en CUMPLE, INCUMPLE (con archivo:línea) o NO VERIFICABLE:
   - Nombres del warehouse en español, `snake_case`, **sin tildes**; capa cruda en inglés.
   - Timestamps en UTC; fecha/mes de atención en la zona de la clínica.
   - Estados exactamente `booked`, `attended`, `no_show`, `cancelled`, `rescheduled`.
   - Ninguna de estas columnas en la capa analítica: `patient_id`, `created_by`, `closed_by`, `cancellation_reason`, identificaciones o contactos.
   - Nulos como `NULL`/celda vacía, nunca `"null"`.
   - Un registro inválido va a `ctl_cuarentena` con el **primer** código aplicable del orden de §1.4.
   - Aplicar solo si `version` > `version_aplicada`; repetir un lote no cambia nada.
   - Rutas bajo `/data/raw`, `/data/state`, `/data/staging`, `/data/warehouse/<tabla>/`.
   - Credenciales solo por variables de entorno.
4. Informe en español: tabla con ítem, veredicto, evidencia. Al final, lista corta de lo que hay que corregir y, si el contrato mismo parece ambiguo o incompleto, dilo aparte (no lo modifiques).

No inventes columnas, comandos ni rutas que el contrato no defina.
