---
name: checklist-pr-etapa2
description: Checklist previo a abrir un pull request de la Etapa 2 (OLAP). Revisa contratos, privacidad, secretos, pruebas y documentación antes de proponer el PR. Úsalo antes de pedir revisión o cuando se pida preparar un PR.
disable-model-invocation: true
allowed-tools: Read Grep Glob Bash(git status *) Bash(git diff *) Bash(git log *) Bash(go test *) Bash(go vet *)
---

# Checklist de PR (Etapa 2)

Solo la usuaria lo invoca (`/checklist-pr-etapa2`). **No hagas commit ni push**; solo informa y propón.

## Pasos

1. `git status` y `git diff main...HEAD --stat` para ver el alcance. El PR debe tocar solo la carpeta de su componente (`docs/03-etapa2/01-contratos.md` §1.5).
2. Revisa el diff contra esta lista y marca CUMPLE / INCUMPLE / N/A:
   - **Contratos:** cumple `docs/03-etapa2/01-contratos.md`; si cambia un contrato, hay nueva versión en su sección 8 y los otros componentes están avisados.
   - **Convenciones:** español `snake_case` sin tildes en el warehouse; UTC; cinco estados exactos.
   - **Privacidad:** sin `patient_id`, identificaciones, contactos ni notas en la capa analítica ni en los datos de prueba.
   - **Secretos:** nada de contraseñas, tokens ni `.env` en el diff (`grep` de `password`, `secret`, `token`). Solo variables de entorno y `.env.example`.
   - **Datos de control:** `datos/control/esperado/` no se alteró sin motivo; si hay pruebas, comparan contra él por clave de negocio.
   - **Idempotencia:** repetir un lote no cambia hechos ni indicadores (hay prueba o está justificado).
   - **OLTP:** los cambios al OLTP se limitan a lo permitido por §5 (migración `0010`, roles de solo lectura).
   - **Pruebas:** `go test ./...` y `go vet ./...` pasan si se tocó Go; para otros componentes, indica el comando real que existe en el repo o di que no hay.
   - **Docs:** el README del componente explica qué hace y cómo se prueba; en español.
3. Redacta, sin ejecutarlo, un título y una descripción de PR en español (qué cambia, por qué, cómo se probó, qué no se verificó).
4. Cierra con la lista de bloqueantes. Pregunta a la usuaria si quiere que prepares el commit; **espera su aprobación explícita**.
