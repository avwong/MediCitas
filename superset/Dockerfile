# Superset con el driver para hablar con Spark Thrift Server (protocolo HiveServer2).
# Version fija: la configuracion y las exportaciones de superset/exportacion/
# se generaron para esta version.
FROM apache/superset:4.1.1

USER root
RUN pip install --no-cache-dir "pyhive[hive_pure]==0.7.0" "thrift>=0.16" "thrift_sasl==0.4.3" "pure-sasl" "psycopg2-binary" "redis<5" \
    || uv pip install --python /app/.venv/bin/python --no-cache "pyhive[hive_pure]==0.7.0" "thrift>=0.16" "thrift_sasl==0.4.3" "pure-sasl" "psycopg2-binary" "redis<5"
USER superset
