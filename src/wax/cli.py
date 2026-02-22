import argparse
import logging
import sys
from pathlib import Path

log = logging.getLogger("wax")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    parser = argparse.ArgumentParser(description="WhatsApp backup ingestion")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("sync", help="download and decrypt latest backup")

    decrypt_parser = sub.add_parser("decrypt", help="decrypt a local .crypt15 file")
    decrypt_parser.add_argument("file", type=Path, help="path to .crypt15 backup file")
    decrypt_parser.add_argument("-o", "--output", type=Path, help="output path for decrypted db")

    sub.add_parser("query", help="query decrypted message database")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    if args.command == "sync":
        from wax.config import load_config
        from wax.pipeline import run

        config = load_config()
        run(config)

    elif args.command == "decrypt":
        import os

        from wax.crypto import decrypt_backup

        hex_key = os.environ.get("WAX_HEX_KEY")
        if not hex_key:
            log.error("WAX_HEX_KEY env var is required")
            sys.exit(1)

        backup_path: Path = args.file
        if not backup_path.exists():
            log.error("file not found: %s", backup_path)
            sys.exit(1)

        out_path: Path = args.output or backup_path.with_suffix(".db")
        log.info("decrypting %s", backup_path)
        db_bytes = decrypt_backup(backup_path.read_bytes(), hex_key.replace(" ", ""))
        out_path.write_bytes(db_bytes)
        log.info("decrypted database at %s (%d bytes)", out_path, len(db_bytes))

    elif args.command == "query":
        log.error("query not yet implemented")
        sys.exit(1)
