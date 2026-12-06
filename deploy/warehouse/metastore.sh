#!/bin/sh
# Hive Metastore standalone con metadatos en PostgreSQL.
#
# La primera vez DataNucleus crea el esquema del metastore; en los arranques
# siguientes lo reutiliza. La contraseña llega por entorno y solo se escribe en
# un archivo temporal del contenedor, nunca en el repositorio.
set -eu

: "${HIVE_METASTORE_DB_PASSWORD:?falta HIVE_METASTORE_DB_PASSWORD}"
conf=/tmp/hive-conf
mkdir -p "$conf"
umask 077
cat > "$conf/hive-site.xml" <<XML
<?xml version="1.0"?>
<configuration>
  <property><name>javax.jdo.option.ConnectionURL</name><value>jdbc:postgresql://hive-metastore-db:5432/metastore</value></property>
  <property><name>javax.jdo.option.ConnectionDriverName</name><value>org.postgresql.Driver</value></property>
  <property><name>javax.jdo.option.ConnectionUserName</name><value>hive</value></property>
  <property><name>javax.jdo.option.ConnectionPassword</name><value>${HIVE_METASTORE_DB_PASSWORD}</value></property>
  <property><name>datanucleus.schema.autoCreateAll</name><value>true</value></property>
  <property><name>hive.metastore.schema.verification</name><value>false</value></property>
  <property><name>hive.metastore.warehouse.dir</name><value>file:///data/warehouse</value></property>
  <property><name>hive.metastore.event.db.notification.api.auth</name><value>false</value></property>
  <!-- Hive activa por defecto el logging asíncrono de Log4j2, que necesita la
       librería LMAX Disruptor; Spark no la incluye y el metastore no arranca. -->
  <property><name>hive.async.log.enabled</name><value>false</value></property>
</configuration>
XML

exec java -Xmx512m \
  -cp "$conf:/opt/spark/jars/*:/opt/warehouse/lib/*" \
  org.apache.hadoop.hive.metastore.HiveMetaStore -p 9083
