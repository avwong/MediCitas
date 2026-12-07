"""Línea de comandos que invoca Airflow (docs/03-etapa2/06-airflow.md).

    python -m medicitas_etl transform --selection <selection.json> --result <reporte.json>
    python -m medicitas_etl validate  --selection <selection.json> --result <reporte.json>
    python -m medicitas_etl load      --selection <selection.json> --result <reporte.json>
    python -m medicitas_etl init      # crea el catálogo y completa publicaciones pendientes
    python -m medicitas_etl recover   # solo completa publicaciones pendientes

Cada etapa escribe su reporte solo si terminó bien, con `status = COMPLETE`, la
etapa, el SHA-256 de la selección y sus cantidades. Si algo falla, sale con
código distinto de cero y sin reporte: Airflow marca la tarea como fallida.
Los mensajes de error no incluyen filas ni credenciales.
"""

import argparse
import json
import logging
import sys
from datetime import datetime, timezone

from .crudo import LoteInvalido
from .entorno import guardar_json
from .etapas import ValidacionFallida, cargar, sha256, transformar, validar
from .publicacion import ConflictoDeBase

ETAPAS = {"transform": transformar, "validate": validar, "load": cargar}
LOG = logging.getLogger("medicitas_etl")


def main(argumentos=None):
    parser = argparse.ArgumentParser(prog="medicitas_etl")
    parser.add_argument("etapa", choices=[*ETAPAS, "init", "recover"])
    parser.add_argument("--selection")
    parser.add_argument("--result")
    args = parser.parse_args(argumentos)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

    if args.etapa in ("init", "recover"):
        from .entorno import sesion
        from .publicacion import inicializar, recuperar

        spark = sesion("medicitas-" + args.etapa)
        recuperadas = (inicializar if args.etapa == "init" else recuperar)(spark)
        print(json.dumps({"status": "COMPLETE", "stage": args.etapa, "recovered": recuperadas}))
        return 0

    if not args.selection or not args.result:
        parser.error("las etapas necesitan --selection y --result")
    inicio = datetime.now(timezone.utc)
    try:
        resultado = ETAPAS[args.etapa](args.selection)
    except (LoteInvalido, ValidacionFallida, ConflictoDeBase) as error:
        LOG.error("%s falló: %s", args.etapa, error)
        return 2
    reporte = {
        "status": "COMPLETE",
        "stage": args.etapa,
        "selection_sha256": sha256(args.selection),
        "started_at": inicio.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        **resultado,
    }
    guardar_json(args.result, reporte)
    LOG.info("%s completo: %s", args.etapa, {k: v for k, v in resultado.items() if k.startswith("rows_")})
    return 0


if __name__ == "__main__":
    sys.exit(main())
