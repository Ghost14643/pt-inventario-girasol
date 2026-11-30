from __future__ import annotations

import argparse
import os

from backend.repositorios.facturas_mongodb import reindexar_facturas_existentes


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Calcula huellas y folios DTE de facturas ya almacenadas."
    )
    parser.add_argument(
        "--confirm-mongo-database",
        required=True,
        help="Escribe el nombre exacto de la base MongoDB que confirmas.",
    )
    args = parser.parse_args()
    database_name = os.getenv("MONGO_DATABASE", "girasol")
    if args.confirm_mongo_database != database_name:
        parser.error(
            f"La confirmación {args.confirm_mongo_database!r} no coincide con "
            f"MONGO_DATABASE={database_name!r}; no se modificó MongoDB."
        )
    result = reindexar_facturas_existentes()
    print(
        f"Base {database_name}: {result['indexadas']} facturas reindexadas; "
        f"{result['archivos_faltantes']} archivos GridFS faltantes; "
        f"{result['duplicadas']} coincidencias de duplicados registradas."
    )


if __name__ == "__main__":
    main()
