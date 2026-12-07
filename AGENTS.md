# MediCitas: instrucciones para agentes

- Arquitectura: cuatro servicios Go en `cmd/` e `internal/`, PostgreSQL por servicio, Keycloak, Redis y nginx. La capa OLAP usa extracción por lotes, PySpark, Parquet/Hive, Airflow y Superset; conserva los invariantes del OLTP.
- Fuentes de verdad: `docs/03-etapa2/01-contratos.md`, `datos/control/README.md`, migraciones y pruebas. Usa `docs/README.md` para localizar diseño y operación. No cambies contratos ni resultados de `datos/control/esperado/` para ajustar una implementación.
- Alcance: el trabajo se divide en tres áreas: origen, extracción, orquestación, integración de Compose y generador de volumen; ETL, warehouse, publicación y optimización; contratos, conjunto de control, SCD2, indicadores, Superset y documentación consolidada. Modifica solo lo autorizado y señala dependencias de otras áreas sin simular éxitos.
- Agrega migraciones nuevas con `up` y `down`; no edites las aplicadas. Conserva los cinco estados, la relación de reprogramación, RLS, restricciones de solapamiento, auditoría y transacciones. Timestamps analíticos en UTC; fechas de atención en la zona de la clínica.
- No leas ni imprimas `.env`, tokens o credenciales privadas. Usa `.env.example`. No lleves pacientes, contactos, notas ni las columnas prohibidas por el contrato a la capa analítica. Prueba con datos sintéticos y proyectos Compose aislados; no borres volúmenes de trabajo.
- Conserva `.claude/` y la declaración de IA del README. No agregues configuración del agente al runtime.
- Comandos desde la raíz: `go test ./...`, `go vet ./...`, `docker compose --env-file .env.example config --quiet`. `scripts/verify-p1.ps1` y `scripts/verify-p1.sh` ejecutan la regresión completa y levantan la pila: lee sus efectos y configura un entorno aislado antes de usarlos. Los comandos de cada componente están en su documentación.
- Git: inspecciona estado y referencias antes de trabajar; usa una rama por unidad autorizada y commits Conventional Commits en español. No publiques en `main`, no fuerces pushes ni integres PRs sin autorización. Revisa el diff completo, incluidos archivos nuevos, antes de publicar.
- Aceptación: prueba el comportamiento real, informa comando y resultado, distingue pruebas pendientes de verificadas. No cambies aserciones u oráculos para ocultar fallos. Ante una contradicción, presenta evidencia y conserva la interfaz acordada; detén solo el trabajo que dependa de una decisión pendiente.

Skills del repositorio (en `.agents/skills/`):

- `revisar-contrato`: auditoría de interfaces, privacidad y convenciones.
- `verificar-extraccion`: cambios de origen, permisos ETL y recuperación de lotes.
- `verificar-airflow`: cambios de orquestación y evidencia de ejecución real.
- `revisar-pr-etapa2`: revisión del diff y evidencias antes de un push o PR autorizado.
