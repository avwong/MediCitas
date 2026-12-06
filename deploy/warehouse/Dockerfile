# Imagen del warehouse: Hive Metastore y Spark Thrift Server.
#
# Ambos corren sobre la misma distribución de Spark 3.5.3 que usan los jobs y
# las pruebas. El metastore es el servidor de Hive 2.3.9 que trae Spark
# (hive-metastore-2.3.9.jar): es la misma versión que el cliente de Spark, así
# que no hay incompatibilidades de protocolo. Sus metadatos van a PostgreSQL.
FROM apache/spark:3.5.3-python3

USER root
# Hadoop necesita una entrada en /etc/passwd para el UID que ejecuta el proceso.
# 10001 es el UID de la extracción y de Airflow: todos escriben el mismo /data.
RUN useradd --uid 10001 --gid 0 --no-create-home --home-dir /tmp medicitas \
    && mkdir -p /opt/warehouse/lib /opt/warehouse/conf \
    && chown -R 10001:0 /opt/warehouse

# Driver JDBC de PostgreSQL para el metastore.
ADD --chown=10001:0 https://repo1.maven.org/maven2/org/postgresql/postgresql/42.7.4/postgresql-42.7.4.jar /opt/warehouse/lib/

COPY --chown=10001:0 deploy/warehouse/metastore.sh deploy/warehouse/thrift.sh deploy/warehouse/metastore_vivo.py /opt/warehouse/
COPY --chown=10001:0 deploy/warehouse/spark-defaults.conf /opt/spark/conf/spark-defaults.conf

ENV HOME=/tmp HADOOP_USER_NAME=medicitas
USER 10001:0
