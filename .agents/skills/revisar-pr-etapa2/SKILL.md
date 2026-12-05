---
name: revisar-pr-etapa2
description: Revisa el diff y las evidencias de MediCitas Etapa 2 antes de un push o PR autorizado, comprobando alcance individual, contratos, seguridad y regresión.
---

# Revisión previa a publicación

1. Inspecciona `git status`, rama, remoto, commits y diff contra la base acordada, incluidos archivos nuevos. Comprueba dependencias integradas; no asumas que una rama anterior ya está en main.
2. Contrasta los cambios con `AGENTS.md` y las secciones aplicables de `docs/03-etapa2/01-contratos.md`. Revisa también privilegios efectivos, privacidad, secretos, configuración local y artefactos generados.
3. Verifica que `.claude/`, la declaración de IA y componentes ajenos permanecen intactos. Compara la declaración completa contra la base, aunque el README cambie en otras secciones.
4. Lee resultados de pruebas reales, busca huecos relevantes y verifica instrucciones de operación. Revisa commits en español y unidades funcionales; no confundas mocks o inspección con integración real.
5. Entrega hallazgos con evidencia, bloqueantes y un título/descripción de PR con problema, cambio y validación. La revisión no otorga permisos: publica solo dentro del alcance ya autorizado, nunca en main ni con force push; el merge requiere autorización.
