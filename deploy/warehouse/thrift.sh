#!/bin/sh
# Spark Thrift Server: el punto por el que Superset consulta el warehouse con
# Spark SQL (protocolo HiveServer2, motor Spark). Comparte catálogo (Hive
# Metastore) y volumen (/data) con los jobs del ETL.
set -eu
exec /opt/spark/bin/spark-submit \
  --class org.apache.spark.sql.hive.thriftserver.HiveThriftServer2 \
  --name medicitas-thrift \
  --driver-memory "${MEDICITAS_THRIFT_DRIVER_MEMORY:-1g}" \
  spark-internal
