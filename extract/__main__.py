import argparse
import json
from pathlib import Path
import sys

import psycopg
import pyarrow as pa

from .runner import extract
from .storage import ExtractionError, ID, validate_batch


def main():
    parser = argparse.ArgumentParser(description="Extractor crudo MediCitas, contrato 1")
    parser.add_argument("--data", type=Path, default=Path("/data"))
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Extraer o recuperar el último lote publicado")
    run.add_argument("--mode", choices=["auto", "initial", "incremental"], default="auto")
    validate = commands.add_parser("validate", help="Releer un lote inmutable sin avanzar estado")
    validate.add_argument("batch_id")
    args = parser.parse_args()
    try:
        if args.command == "run":
            result = extract(args.data, mode=args.mode)
        else:
            if not ID.fullmatch(args.batch_id):
                raise ExtractionError("Identificador de lote inválido")
            result = validate_batch(args.data / "raw" / ("batch_id=" + args.batch_id))
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except ExtractionError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
    except psycopg.Error as exc:
        print(json.dumps({"error": "Falló la operación de base de datos", "sqlstate": exc.sqlstate}), file=sys.stderr)
    except (OSError, ValueError, KeyError, pa.ArrowException):
        print(json.dumps({"error": "Configuración, almacenamiento o datos inválidos; revisar el entorno"}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
