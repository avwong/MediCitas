# Entorno para probar el ETL con PySpark sin instalar Java en la máquina.
# Mismas versiones que la imagen de Airflow que ejecuta los jobs (Debian trixie): Java 21,
# PySpark 3.5.3 y PyArrow 17.0.0 (el extractor escribe los lotes con PyArrow).
FROM python:3.11-slim-trixie

RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-21-jre-headless procps \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pyspark==3.5.3 pyarrow==17.0.0 pytest==8.3.4

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/spark/jobs
