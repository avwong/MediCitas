# PySpark es un consumidor real de prueba; no forma parte del runtime extractor.
FROM python:3.11-slim-bookworm
RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps \
    && rm -rf /var/lib/apt/lists/*
COPY extract/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt pyspark==3.5.3
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/repo SPARK_LOCAL_IP=127.0.0.1
WORKDIR /repo
CMD ["python", "-m", "unittest", "discover", "-s", "tests/extract", "-v"]
