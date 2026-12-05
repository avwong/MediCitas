# Entorno para probar el SCD2 con PySpark sin instalar Java en la máquina.
# Spark 3.5 funciona con Java 8, 11 o 17; esta imagen trae Java 17.
# Las versiones se alinearán con el entorno base del docente cuando se reciba.
FROM python:3.11-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pyspark==3.5.3 pytest==8.3.4

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/spark/jobs
