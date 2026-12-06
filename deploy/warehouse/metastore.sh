#!/bin/sh
# Hive Metastore standalone con metadatos en PostgreSQL.
#
# El esquema de la base lo crea hive-metastore-db al iniciar su volumen, con el
# script oficial de Hive (metastore-schema.sql). La contraseña llega por
# entorno y solo se escribe en un archivo temporal del contenedor, nunca en el
# repositorio.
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
  <!-- Sin creación automática: con PostgreSQL, DataNucleus crea tablas y llaves
       foráneas en otra conexión mientras la transacción de create_table tiene
       bloqueada TBLS, y el metastore se queda esperándose a sí mismo. -->
  <property><name>datanucleus.schema.autoCreateAll</name><value>false</value></property>
  <property><name>hive.metastore.schema.verification</name><value>false</value></property>
  <property><name>hive.metastore.warehouse.dir</name><value>file:///data/warehouse</value></property>
  <property><name>hive.metastore.event.db.notification.api.auth</name><value>false</value></property>
  <!-- Hive activa por defecto el logging asíncrono de Log4j2, que necesita la
       librería LMAX Disruptor; Spark no la incluye y el metastore no arranca. -->
  <property><name>hive.async.log.enabled</name><value>false</value></property>
</configuration>
XML

# Logs a la consola (docker compose logs) con nivel WARN, en lugar de un archivo
# dentro del contenedor.
exec java -Xmx512m -Dhive.root.logger=console -Dhive.log.level=WARN \
  -cp "$conf:/opt/spark/jars/*:/opt/warehouse/lib/*" \
  org.apache.hadoop.hive.metastore.HiveMetaStore -p 9083
