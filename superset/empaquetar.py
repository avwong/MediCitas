"""Empaqueta superset/exportacion/ en el .zip que espera `superset import-dashboards`."""

import sys
import zipfile
from pathlib import Path

origen, destino = Path(sys.argv[1]), Path(sys.argv[2])
raiz = "medicitas_dashboard"
with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
    archivos = sorted(origen.rglob("*.yaml"))
    for archivo in archivos:
        z.write(archivo, f"{raiz}/{archivo.relative_to(origen).as_posix()}")
print(f"{destino}: {len(archivos)} archivos")
