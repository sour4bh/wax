import argparse
import json
import logging
import os
import sys
from pathlib import Path

from wax.config import WAX_DIR

log = logging.getLogger("wax")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    parser = argparse.ArgumentParser(description="WhatsApp backup ingestion")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("sync", help="download and decrypt latest backup")

    decrypt_parser = sub.add_parser("decrypt", help="decrypt a local .crypt15 file")
    decrypt_parser.add_argument("file", type=Path, help="path to .crypt15 backup file")
    decrypt_parser.add_argument("-o", "--output", type=Path, help="output path for decrypted db")

    query_parser = sub.add_parser("query", help="search WhatsApp messages")
    query_parser.add_argument("term", help="search term or question")
    query_parser.add_argument("-n", type=int, default=5, help="number of results (default: 5)")
    query_parser.add_argument("-c", "--chat", help="filter by chat name or JID substring")
    query_parser.add_argument("--json", action="store_true", dest="json_output", help="JSON output")
    query_parser.add_argument("--scores", action="store_true", help="show relevance scores")
    query_parser.add_argument(
        "--no-generate", action="store_true", help="skip LLM answer, retrieval only"
    )
    query_parser.add_argument("--reindex", action="store_true", help="rebuild search index")
    query_parser.add_argument(
        "--batch", action="store_true", help="use provider Batch API (cheaper, slower)"
    )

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
        from wax.search import ensure_index, query

        data_dir = Path(os.environ.get("WAX_DATA_DIR", str(WAX_DIR)))
        db_path = data_dir / "msgstore.db"
        if not db_path.exists():
            log.error("msgstore.db not found at %s — run 'wax sync' first", db_path)
            sys.exit(1)

        if args.reindex:
            ensure_index(db_path, force=True, batch=args.batch)

        result = query(
            args.term,
            db_path,
            n=args.n,
            chat_filter=args.chat,
            no_generate=args.no_generate,
        )

        if args.json_output:
            _print_json(result, args.scores)
        else:
            _print_text(result, args.scores)


def _print_text(result, show_scores: bool) -> None:
    if result.answer:
        print(f"\n{result.answer}\n")

    if not result.sources:
        print("No results found.")
        return

    print(f"Sources ({len(result.sources)}):\n")
    for i, src in enumerate(result.sources, 1):
        chat = src.metadata.get("chat_name", "")
        date = src.metadata.get("date", "")
        header = f"  [{i}] {chat} ({date})"
        if show_scores:
            header += f"  rrf={src.rrf_score:.4f} rerank={src.rerank_score:.3f}"
        print(header)
        snippet = src.content.replace("\n", " | ")[:200]
        print(f"      {snippet}")
        print()


def _print_json(result, show_scores: bool) -> None:
    output = {
        "query": result.query,
        "answer": result.answer,
        "sources": [
            {
                "chat": s.metadata.get("chat_name", ""),
                "date": s.metadata.get("date", ""),
                "content": s.content,
                **(
                    {
                        "rrf_score": round(s.rrf_score, 4),
                        "rerank_score": round(s.rerank_score, 3),
                    }
                    if show_scores
                    else {}
                ),
            }
            for s in result.sources
        ],
    }
    print(json.dumps(output, indent=2, ensure_ascii=False))
