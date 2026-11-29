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

    stats_parser = sub.add_parser("stats", help="chat analytics and statistics")
    stats_parser.add_argument("-c", "--chat", help="filter by chat JID or name substring")
    stats_parser.add_argument("-n", "--top", type=int, default=10, help="top N items (default: 10)")
    stats_parser.add_argument("--heatmap", action="store_true", help="activity heatmap by hour/day")
    stats_parser.add_argument("--response-times", action="store_true", help="response times")
    stats_parser.add_argument("--emoji", action="store_true", help="emoji usage stats")
    stats_parser.add_argument("--media", action="store_true", help="media type breakdown")
    stats_parser.add_argument("--starters", action="store_true", help="who initiates conversations")
    stats_parser.add_argument("--lengths", action="store_true", help="message length trends")
    stats_parser.add_argument("--all", action="store_true", help="show all analytics")
    stats_parser.add_argument("--json", action="store_true", dest="json_output", help="JSON output")
    stats_parser.add_argument("--since", help="start date (YYYY-MM-DD)")
    stats_parser.add_argument("--until", help="end date (YYYY-MM-DD)")

    contacts_parser = sub.add_parser("contacts", help="manage contact name mappings")
    contacts_sub = contacts_parser.add_subparsers(dest="contacts_command")
    contacts_sub.add_parser("list", help="show resolved contacts")

    set_parser = contacts_sub.add_parser("set", help="set a contact name override")
    set_parser.add_argument("jid", help="JID (e.g. 15551234567@s.whatsapp.net)")
    set_parser.add_argument("name", help="display name")

    rm_parser = contacts_sub.add_parser("rm", help="remove a contact name override")
    rm_parser.add_argument("jid", help="JID to remove")

    import_parser = contacts_sub.add_parser("import", help="import contacts from CSV/JSON")
    import_parser.add_argument("file", type=Path, help="path to CSV or JSON file")

    media_parser = sub.add_parser("media", help="download and decrypt media files")
    media_parser.add_argument(
        "--type", nargs="+", dest="media_types",
        choices=["image", "video", "audio", "document"],
        help="filter by media type",
    )
    media_parser.add_argument("-c", "--chat", help="filter by chat JID or name substring")
    media_parser.add_argument("--dry-run", action="store_true", help="preview downloads")
    media_parser.add_argument("--no-skip", action="store_true", help="re-download existing files")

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

    elif args.command == "stats":
        _handle_stats(args)

    elif args.command == "contacts":
        _handle_contacts(args)

    elif args.command == "media":
        _handle_media(args)

    elif args.command == "query":
        from wax.search import ensure_index, query, search_available

        if not search_available():
            log.error(
                "wax query needs the ragrep search package, which is not published yet. "
                "sync, decrypt, stats, media and contacts work without it."
            )
            sys.exit(1)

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


def _handle_media(args) -> None:
    from wax.db import open_db, resolve_chat_jid
    from wax.media import download_all_media

    data_dir = Path(os.environ.get("WAX_DATA_DIR", str(WAX_DIR)))
    db_path = data_dir / "msgstore.db"
    if not db_path.exists():
        log.error("msgstore.db not found at %s — run 'wax sync' first", db_path)
        sys.exit(1)

    chat_jid = None
    if args.chat:
        conn = open_db(db_path)
        chat_jid = resolve_chat_jid(conn, args.chat)
        conn.close()
        if not chat_jid:
            log.error("no chat matching '%s'", args.chat)
            sys.exit(1)
        log.info("media for: %s", chat_jid)

    result = download_all_media(
        db_path,
        data_dir,
        media_types=args.media_types,
        chat_jid=chat_jid,
        skip_existing=not args.no_skip,
        dry_run=args.dry_run,
    )

    log.info(
        "done: %d total, %d downloaded, %d decrypted, %d skipped, %d failed",
        result.total, result.downloaded, result.decrypted,
        result.skipped, result.failed,
    )
    if result.errors:
        for err in result.errors[:20]:
            log.warning(err)
        if len(result.errors) > 20:
            log.warning("... and %d more errors", len(result.errors) - 20)


def _handle_stats(args) -> None:
    from wax.db import open_db, resolve_chat_jid
    from wax.stats import run_stats

    data_dir = Path(os.environ.get("WAX_DATA_DIR", str(WAX_DIR)))
    db_path = data_dir / "msgstore.db"
    if not db_path.exists():
        log.error("msgstore.db not found at %s — run 'wax sync' first", db_path)
        sys.exit(1)

    chat_jid = None
    if args.chat:
        conn = open_db(db_path)
        chat_jid = resolve_chat_jid(conn, args.chat)
        conn.close()
        if not chat_jid:
            log.error("no chat matching '%s'", args.chat)
            sys.exit(1)
        log.info("stats for: %s", chat_jid)

    mode_flags = {"heatmap", "response_times", "emoji", "media", "starters", "lengths", "top_chats"}
    modes: set[str] = set()
    if args.heatmap:
        modes.add("heatmap")
    if args.response_times:
        modes.add("response_times")
    if args.emoji:
        modes.add("emoji")
    if args.media:
        modes.add("media")
    if args.starters:
        modes.add("starters")
    if args.lengths:
        modes.add("lengths")
    if args.all:
        modes = mode_flags
    if not modes:
        modes.add("top_chats")
    modes.add("summary")

    run_stats(
        db_path,
        chat_jid=chat_jid,
        modes=modes,
        limit=args.top,
        json_output=args.json_output,
        since=args.since,
        until=args.until,
    )


def _handle_contacts(args) -> None:
    import csv

    from wax.contacts import (
        build_resolver,
        load_overrides,
        save_overrides,
    )

    data_dir = Path(os.environ.get("WAX_DATA_DIR", str(WAX_DIR)))
    wa_db_path = data_dir / "wa.db"

    if not args.contacts_command:
        # Default to list
        args.contacts_command = "list"

    if args.contacts_command == "list":
        contacts = build_resolver(data_dir, wa_db_path)
        overrides = load_overrides(data_dir)
        if not contacts:
            print("No contacts found.")
            return
        for jid in sorted(contacts):
            source = "override" if jid in overrides else "wa.db"
            print(f"  {jid}  {contacts[jid]}  ({source})")

    elif args.contacts_command == "set":
        overrides = load_overrides(data_dir)
        overrides[args.jid] = args.name
        save_overrides(data_dir, overrides)
        print(f"set {args.jid} → {args.name}")

    elif args.contacts_command == "rm":
        overrides = load_overrides(data_dir)
        if args.jid in overrides:
            del overrides[args.jid]
            save_overrides(data_dir, overrides)
            print(f"removed {args.jid}")
        else:
            log.error("no override for %s", args.jid)
            sys.exit(1)

    elif args.contacts_command == "import":
        overrides = load_overrides(data_dir)
        path: Path = args.file
        if not path.exists():
            log.error("file not found: %s", path)
            sys.exit(1)

        if path.suffix == ".json":
            with open(path) as f:
                imported = json.load(f)
        elif path.suffix == ".csv":
            imported = {}
            with open(path, newline="") as f:
                for row in csv.DictReader(f):
                    imported[row["jid"]] = row["name"]
        else:
            log.error("unsupported format: %s (use .json or .csv)", path.suffix)
            sys.exit(1)

        overrides.update(imported)
        save_overrides(data_dir, overrides)
        print(f"imported {len(imported)} contacts")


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
