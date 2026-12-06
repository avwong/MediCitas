---
name: verificar-extraccion
description: Verifica cambios de origen OLTP, roles ETL o extractor de MediCitas, con énfasis en transacciones, privacidad, corte incremental y recuperación.
---

# Origen y extracción

Las rutas son relativas a la raíz. Lee `docs/03-etapa2/01-contratos.md` §2 y §5 y la documentación del componente en `docs/03-etapa2/`.

- Origen: revisa backfill sobre citas finalizadas, orden de triggers, versión y timestamp en la transacción, rollback, ambas identidades de reprogramación y prohibición efectiva de DELETE/TRUNCATE. Comprueba que la migración conserva las reglas de `0007` y RLS de `0009`.
- Permisos: conecta con las identidades ETL reales, verifica SELECT por columna, ausencia de pacientes/escrituras, membresías, privilegios de PUBLIC y políticas SELECT específicas. Comprueba que un segundo arranque no amplía permisos y que la aplicación sigue aislada por clínica.
- Extractor, si existe: verifica esquemas explícitos, fotos completas de dimensiones, ventana y empates, confirmaciones tardías, manifiesto/archivos, recuperación de temporales y del intervalo publicación-checkpoint. El checkpoint de extracción es independiente de la aplicación al warehouse.
- Localiza y lee las pruebas reales antes de ejecutarlas. Usa un proyecto Compose aislado con datos sintéticos. Si todavía no existe extractor, informa esa limitación: no inventes comandos, pruebas ni métricas.

Entrega comandos, entorno, resultados, mediciones disponibles y casos pendientes; una inspección estática no sustituye una prueba de concurrencia o recuperación.
