"""Search over WhatsApp messages using ragrep (hybrid RAG pipeline)."""

import hashlib
import logging
from datetime import UTC, datetime
from pathlib import Path

from wax.config import WAX_DIR
from wax.db import Message, get_chats, get_messages, open_db

log = logging.getLogger("wax.search")

INDEX_DIR = WAX_DIR / "index"
WINDOW_GAP_MS = 60 * 60 * 1000  # 1 hour
MAX_WINDOW_MESSAGES = 200


def _format_jid(jid: str) -> str:
    """Convert JID to human-readable label."""
    return jid.split("@")[0]


def _window_id(chat_jid: str, window_start_ts: int) -> str:
    """Stable document ID for a chat window."""
    raw = f"{chat_jid}:{window_start_ts}"
    return f"wa:{hashlib.sha256(raw.encode()).hexdigest()[:12]}"


def _group_into_windows(msgs: list[Message], gap_ms: int) -> list[list[Message]]:
    """Split messages into windows separated by gaps > gap_ms."""
    if not msgs:
        return []
    windows: list[list[Message]] = [[msgs[0]]]
    for msg in msgs[1:]:
        if msg.timestamp - windows[-1][-1].timestamp > gap_ms:
            windows.append([msg])
        else:
            windows[-1].append(msg)
    return windows


def export_documents(db_path: Path) -> list:
    """Export WhatsApp messages as ragrep Documents, grouped by conversation windows."""
    from ragrep.models import Document

    conn = open_db(db_path)
    chats = get_chats(conn)
    docs: list[Document] = []

    for chat in chats:
        if not chat.jid or chat.jid == "status@broadcast":
            continue

        msgs = get_messages(conn, chat_jid=chat.jid, limit=100_000)
        if not msgs:
            continue

        # get_messages returns DESC, sort chronologically
        msgs.sort(key=lambda m: m.timestamp)

        chat_label = chat.subject or _format_jid(chat.jid)
        is_group = chat.jid.endswith("@g.us")

        for window in _group_into_windows(msgs, WINDOW_GAP_MS):
            lines = []
            for msg in window[:MAX_WINDOW_MESSAGES]:
                if not msg.text:
                    continue
                if msg.from_me:
                    sender = "me"
                elif msg.sender_jid:
                    sender = _format_jid(msg.sender_jid)
                else:
                    sender = "them"
                lines.append(f"{sender}: {msg.text}")

            content = "\n".join(lines)
            if len(content) < 20:
                continue

            first_ts = window[0].timestamp
            last_ts = window[-1].timestamp
            first_dt = datetime.fromtimestamp(first_ts / 1000, tz=UTC)

            docs.append(Document(
                id=_window_id(chat.jid, first_ts),
                source="whatsapp",
                content=content,
                title=f"{chat_label}: {first_dt.strftime('%Y-%m-%d %H:%M')}",
                metadata={
                    "chat_jid": chat.jid,
                    "chat_name": chat_label,
                    "is_group": int(is_group),
                    "message_count": len(window),
                    "date": first_dt.strftime("%Y-%m-%d"),
                    "window_start": first_ts,
                    "window_end": last_ts,
                },
            ))

    conn.close()
    log.info("exported %d documents from %d chats", len(docs), len(chats))
    return docs


def ensure_index(db_path: Path, *, force: bool = False) -> Path:
    """Build ragrep search index from WhatsApp messages if not already indexed."""
    from ragrep.ingest.chunk import chunk_all
    from ragrep.ingest.embed import make_embedder
    from ragrep.ingest.store import (
        build_bm25_index,
        build_faiss_index,
        index_exists,
        save_index,
    )

    if not force and index_exists(INDEX_DIR):
        log.info("index exists at %s", INDEX_DIR)
        return INDEX_DIR

    log.info("building search index from %s", db_path)
    docs = export_documents(db_path)
    if not docs:
        raise RuntimeError("no documents to index — is msgstore.db populated?")

    chunks = chunk_all(docs)
    log.info("chunked %d docs into %d chunks", len(docs), len(chunks))

    embedder = make_embedder("voyage", "voyage-code-3")
    embeddings = embedder.embed_documents([c.content for c in chunks])

    faiss_index = build_faiss_index(embeddings)
    bm25 = build_bm25_index(chunks)
    save_index(INDEX_DIR, faiss_index, chunks, bm25)

    log.info("index built: %d chunks at %s", len(chunks), INDEX_DIR)
    return INDEX_DIR


def _make_config(*, top_k_rerank: int = 5):
    """Build a ragrep Config pointing to wax's index directory."""
    from ragrep.config import (
        Config,
        DataConfig,
        EmbeddingConfig,
        GenerationConfig,
        IngestConfig,
        RerankerConfig,
        RetrievalConfig,
        ScrapeConfig,
    )

    return Config(
        data=DataConfig(raw_dir=str(WAX_DIR / "raw"), index_dir=str(INDEX_DIR)),
        ingest=IngestConfig(),
        embedding=EmbeddingConfig(),
        reranker=RerankerConfig(),
        retrieval=RetrievalConfig(top_k_rerank=top_k_rerank),
        generation=GenerationConfig(),
        scrape=ScrapeConfig(),
    )


def query(
    term: str,
    db_path: Path,
    *,
    n: int = 5,
    chat_filter: str | None = None,
    no_generate: bool = False,
):
    """Search WhatsApp messages using ragrep's hybrid retrieval pipeline."""
    from ragrep.ingest.store import index_exists
    from ragrep.query.pipeline import QueryEngine

    if not index_exists(INDEX_DIR):
        log.info("no index found, building...")
        ensure_index(db_path)

    # Fetch more results when filtering, since post-filter reduces count
    rerank_k = n * 4 if chat_filter else n
    config = _make_config(top_k_rerank=rerank_k)
    engine = QueryEngine(config)
    result = engine.query(term, no_generate=no_generate)

    # Post-filter by chat if specified
    if chat_filter:
        filt = chat_filter.lower()
        result.sources = [
            s for s in result.sources
            if filt in s.metadata.get("chat_name", "").lower()
            or filt in s.metadata.get("chat_jid", "").lower()
        ]

    result.sources = result.sources[:n]

    return result
