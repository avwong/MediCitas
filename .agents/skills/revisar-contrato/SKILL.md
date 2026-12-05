---
name: revisar-contrato
description: Audita código, esquemas o datos de MediCitas contra los contratos OLAP cuando se revisa una interfaz entre extracción, ETL, warehouse o indicadores. Solo lectura.
---

# Revisión de contratos

Las rutas se resuelven desde la raíz del repositorio.

1. Delimita el componente y lee las secciones aplicables de `docs/03-etapa2/01-contratos.md`: convenciones §1, crudo §2, warehouse §3, control §4, origen/permisos §5 o indicadores §6. Consulta `datos/control/README.md` solo para los casos involucrados.
2. Compara nombres, tipos, nulabilidad, rutas, cinco estados y UTC. Distingue las columnas internas necesarias para joins de las autorizadas para exportación. Rechaza `patient_id`, `created_by`, `closed_by`, `cancellation_reason` y datos clínicos en el crudo o warehouse.
3. Para lotes, revisa ventana, manifiesto, publicación y checkpoint; para hechos, versión aplicada e idempotencia; para SCD2, instante de negocio y conservación de la versión histórica. No marques reglas ajenas al componente como comprobadas.
4. Informa CUMPLE, INCUMPLE o NO VERIFICABLE, con `archivo:línea`, sección del contrato y evidencia de prueba cuando exista. Separa defectos confirmados de hipótesis. No edites contratos, código ni oráculos durante esta auditoría.
