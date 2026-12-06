"""Healthcheck del Hive Metastore: hace una llamada Thrift real (get_all_databases).

Abrir y cerrar el puerto sin hablar Thrift hace que el metastore anote un
error cada vez; esta llamada es un pedido válido, así que no ensucia el log, y
además comprueba que el metastore llega a su base de datos.
"""

import socket
import struct
import sys

METODO = b"get_all_databases"


def main():
    with socket.create_connection(("127.0.0.1", 9083), timeout=5) as conexion:
        # TBinaryProtocol estricto: versión + tipo CALL, nombre, secuencia y
        # una estructura de argumentos vacía (solo el campo STOP).
        mensaje = struct.pack(">I", 0x80010001) + struct.pack(">I", len(METODO)) + METODO
        mensaje += struct.pack(">I", 1) + b"\x00"
        conexion.sendall(mensaje)
        encabezado = conexion.recv(4)
    if len(encabezado) < 4:
        sys.exit("el metastore cerró la conexión sin responder")
    version, = struct.unpack(">I", encabezado)
    # 0x80010002 = respuesta normal (REPLY); 0x80010003 = excepción.
    if version != 0x80010002:
        sys.exit(f"respuesta inesperada del metastore: {version:#x}")


if __name__ == "__main__":
    main()
