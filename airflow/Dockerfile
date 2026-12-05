FROM apache/airflow:3.4.0-python3.11
USER root
RUN python -m venv /opt/extractor \
    && chown -R airflow:0 /opt/extractor \
    && mkdir -p /data /opt/airflow/pipeline_runs /opt/airflow/auth \
    && chown -R 10001:0 /data /opt/airflow/pipeline_runs /opt/airflow/auth
COPY extract/requirements.txt /tmp/extractor-requirements.txt
USER airflow
RUN /opt/extractor/bin/pip install --no-cache-dir -r /tmp/extractor-requirements.txt
COPY extract /opt/medicitas/extract
COPY airflow/medicitas_pipeline /opt/medicitas/medicitas_pipeline
COPY airflow/dags /opt/airflow/dags
COPY airflow/init.py /opt/medicitas/airflow_init.py
COPY airflow/db_url.py /opt/medicitas/airflow_db_url.py
ENV PYTHONPATH=/opt/medicitas PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:0
