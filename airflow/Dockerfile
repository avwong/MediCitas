FROM apache/airflow:3.4.0-python3.11
USER root
RUN python -m venv /opt/extractor \
    && chown -R airflow:0 /opt/extractor \
    && mkdir -p /data /opt/airflow/pipeline_runs /opt/airflow/auth \
    && chown -R 10001:0 /data /opt/airflow/pipeline_runs /opt/airflow/auth
# Jobs de Spark del ETL (transform, validate y load) en modo local, en el mismo
# contenedor que los lanza: Airflow los ejecuta como comandos y puede
# detenerlos al vencer el tiempo. Java 17 y PySpark 3.5.3 viven en su propio
# entorno virtual; no cambian las dependencias de Airflow ni del extractor.
# Hadoop necesita una entrada en /etc/passwd para el UID 10001.
RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s "$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")" /opt/java \
    && (id -u 10001 >/dev/null 2>&1 || useradd --uid 10001 --gid 0 --no-create-home --home-dir /tmp medicitas) \
    && python -m venv /opt/spark-jobs \
    && chown -R airflow:0 /opt/spark-jobs
COPY extract/requirements.txt /tmp/extractor-requirements.txt
USER airflow
RUN /opt/extractor/bin/pip install --no-cache-dir -r /tmp/extractor-requirements.txt
RUN /opt/spark-jobs/bin/pip install --no-cache-dir pyspark==3.5.3 \
    && echo /opt/medicitas/spark-jobs > "$(/opt/spark-jobs/bin/python -c 'import site; print(site.getsitepackages()[0])')/medicitas.pth"
COPY extract /opt/medicitas/extract
COPY airflow/medicitas_pipeline /opt/medicitas/medicitas_pipeline
COPY airflow/dags /opt/airflow/dags
COPY airflow/init.py /opt/medicitas/airflow_init.py
COPY airflow/db_url.py /opt/medicitas/airflow_db_url.py
COPY spark/jobs /opt/medicitas/spark-jobs
COPY warehouse/ddl /opt/medicitas/warehouse/ddl
ENV PYTHONPATH=/opt/medicitas PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    JAVA_HOME=/opt/java HADOOP_USER_NAME=medicitas \
    MEDICITAS_DDL_DIR=/opt/medicitas/warehouse/ddl \
    MEDICITAS_METASTORE_URI=thrift://hive-metastore:9083
USER 10001:0
