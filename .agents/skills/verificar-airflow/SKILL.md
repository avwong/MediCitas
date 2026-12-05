---
name: verificar-airflow
description: Revisa y prueba los DAG de MediCitas cuando se cambia Airflow, sus parámetros, dependencias, reintentos o integración con los jobs reales.
---

# Orquestación

1. Localiza `airflow/`, la composición del componente y sus pruebas/documentación. Si faltan, informa pendiente y termina la revisión; no crees un DAG ficticio para verificarlo.
2. Usa las versiones y comandos presentes en el proyecto. Comprueba importación sin efectos pesados, tareas distinguibles de extracción/transformación/validación/carga, programación y ejecución manual, parámetros validados y reprocesamiento sin editar código.
3. Revisa dependencias, reintentos, propagación de errores y una ejecución activa o exclusión equivalente. XCom transporta referencias pequeñas, no datasets.
4. Ejecuta las pruebas existentes y, cuando los componentes estén disponibles, el recorrido real con fallo y recuperación. Ninguna tarea posterior puede aparentar éxito tras un fallo ni adelantarse el estado de aplicación.
5. Informa estados, tiempos y cantidades realmente producidas; identifica tareas vacías, mocks o métricas inventadas. No atribuyas al DAG las garantías internas del extractor o del publicador sin evidencia.
