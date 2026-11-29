"""Search over WhatsApp messages using ragrep (hybrid RAG pipeline)."""

import hashlib
import importlib.util
import logging
from datetime import UTC, datetime
from pathlib import Path

from wax.config import WAX_DIR
from wax.contacts import build_resolver, resolve
from wax.db import Message, get_chats, get_messages, open_db

log = logging.getLogger("wax.search")

INDEX_DIR = WAX_DIR / "index"
MAX_WINDOW_MESSAGES = 200
MIN_WINDOW_TOKENS = 30

# Multi-scale overlapping windows: same messages at different granularities.
# Short windows capture specific exchanges, long windows capture day-long topics.
# RRF naturally boosts chunks that appear across multiple scales.
WINDOW_GAPS_MS = [
    1 * 3600_000,   # 1 hour — precise exchanges
    8 * 3600_000,   # 8 hours — half-day conversations
    24 * 3600_000,  # 24 hours — full-day threads
]

SKIP_JIDS = {
    "status@broadcast",
    "122858177052730@lid",  # clawd bot
}

EMBEDDING_MODELS = [
    {"provider": "voyage", "model_name": "voyage-4-large"},
    {"provider": "openai", "model_name": "text-embedding-3-small"},
    {"provider": "gemini", "model_name": "gemini-embedding-001"},
]


def _window_id(chat_jid: str, window_start_ts: int, gap_ms: int) -> str:
    """Stable document ID for a chat window at a given scale."""
    raw = f"{chat_jid}:{window_start_ts}:{gap_ms}"
    return f"wa:{hashlib.sha256(raw.encode()).hexdigest()[:12]}"


def _approx_tokens(text: str) -> int:
    """Approximate token count."""
    return max(len(text.split()), len(text) // 4)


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


def _render_window(window: list[Message], contacts: dict[str, str]) -> str:
    """Render a message window into text content."""
    lines = []
    for msg in window[:MAX_WINDOW_MESSAGES]:
        if not msg.text:
            continue
        if msg.from_me:
            sender = "me"
        elif msg.sender_jid:
            sender = resolve(msg.sender_jid, contacts)
        else:
            sender = "them"
        lines.append(f"{sender}: {msg.text}")
    return "\n".join(lines)


def search_available() -> bool:
    """True when the optional ragrep package is importable."""
    return importlib.util.find_spec("ragrep") is not None


def _get_index():
    """Lazy-create the ragrep Index instance."""
    from ragrep import Index

    return Index(index_dir=INDEX_DIR, embedding_models=EMBEDDING_MODELS, dedup_threshold=0.5)


def export_documents(db_path: Path, data_dir: Path | None = None) -> list:
    """Export WhatsApp messages as ragrep Documents using multi-scale overlapping windows."""
    from ragrep import Document

    data_dir = data_dir or WAX_DIR
    contacts = build_resolver(data_dir, data_dir / "wa.db")

    conn = open_db(db_path)
    chats = get_chats(conn)
    docs: list[Document] = []
    seen_ids: set[str] = set()

    for chat in chats:
        if not chat.jid or chat.jid in SKIP_JIDS:
            continue

        msgs = get_messages(conn, chat_jid=chat.jid, limit=100_000)
        if not msgs:
            continue

        msgs.sort(key=lambda m: m.timestamp)
        chat_label = chat.subject or resolve(chat.jid, contacts)
        is_group = chat.jid.endswith("@g.us")

        for gap_ms in WINDOW_GAPS_MS:
            for window in _group_into_windows(msgs, gap_ms):
                content = _render_window(window, contacts)
                if _approx_tokens(content) < MIN_WINDOW_TOKENS:
                    continue

                first_ts = window[0].timestamp
                doc_id = _window_id(chat.jid, first_ts, gap_ms)

                # Deduplicate: different scales can produce identical windows
                if doc_id in seen_ids:
                    continue
                seen_ids.add(doc_id)

                last_ts = window[-1].timestamp
                first_dt = datetime.fromtimestamp(first_ts / 1000, tz=UTC)
                gap_h = gap_ms // 3600_000

                docs.append(Document(
                    id=doc_id,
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
                        "window_gap_h": gap_h,
                    },
                ))

    conn.close()
    log.info("exported %d documents from %d chats", len(docs), len(chats))
    return docs


def ensure_index(db_path: Path, *, force: bool = False, batch: bool = False) -> Path:
    """Build ragrep search index from WhatsApp messages if not already indexed."""
    index = _get_index()

    if not force and index.exists():
        log.info("index exists at %s", INDEX_DIR)
        return INDEX_DIR

    log.info("building search index from %s", db_path)
    docs = export_documents(db_path)
    if not docs:
        raise RuntimeError("no documents to index — is msgstore.db populated?")

    stats = index.ingest(docs, batch=batch)
    log.info("index built: %d chunks at %s", stats.chunks, INDEX_DIR)
    return INDEX_DIR


def query(
    term: str,
    db_path: Path,
    *,
    n: int = 5,
    chat_filter: str | None = None,
    no_generate: bool = False,
):
    """Search WhatsApp messages using ragrep's hybrid retrieval pipeline."""
    index = _get_index()

    if not index.exists():
        log.info("no index found, building...")
        ensure_index(db_path)

    # Fetch more results when filtering, since post-filter reduces count
    top_k = n * 4 if chat_filter else n
    result = index.query(term, top_k=top_k, no_generate=no_generate)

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
