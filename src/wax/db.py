import sqlite3
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Message:
    id: int
    chat_jid: str
    sender_jid: str | None
    text: str | None
    timestamp: int
    media_type: int | None
    from_me: bool


@dataclass
class Chat:
    jid: str
    subject: str | None
    message_count: int


@dataclass
class MediaMessage:
    message_id: int
    chat_jid: str
    timestamp: int
    from_me: bool
    message_type: int
    media_key: bytes | None
    direct_path: str | None
    message_url: str | None
    file_hash: str | None
    mime_type: str | None
    file_size: int | None
    media_name: str | None
    media_caption: str | None


def open_db(path: Path) -> sqlite3.Connection:
    """Open msgstore.db read-only."""
    if not path.exists():
        raise FileNotFoundError(f"database not found: {path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def get_messages(
    conn: sqlite3.Connection,
    chat_jid: str | None = None,
    since_ts: int | None = None,
    limit: int = 100,
) -> list[Message]:
    """Query messages, optionally filtered by chat JID and/or timestamp."""
    query = """
        SELECT m._id, m.timestamp, m.from_me, m.text_data,
               j.raw_string AS sender_jid,
               j2.raw_string AS chat_jid,
               m.message_type AS media_type
        FROM message m
        LEFT JOIN jid j ON m.sender_jid_row_id = j._id
        LEFT JOIN chat c ON m.chat_row_id = c._id
        LEFT JOIN jid j2 ON c.jid_row_id = j2._id
        WHERE 1=1
    """
    params: list = []

    if chat_jid:
        query += " AND j2.raw_string = ?"
        params.append(chat_jid)
    if since_ts is not None:
        query += " AND m.timestamp > ?"
        params.append(since_ts)

    query += " ORDER BY m.timestamp DESC LIMIT ?"
    params.append(limit)

    rows = conn.execute(query, params).fetchall()
    return [
        Message(
            id=r["_id"],
            chat_jid=r["chat_jid"] or "",
            sender_jid=r["sender_jid"],
            text=r["text_data"],
            timestamp=r["timestamp"],
            media_type=r["media_type"],
            from_me=bool(r["from_me"]),
        )
        for r in rows
    ]


def resolve_chat_jid(conn: sqlite3.Connection, filter_str: str) -> str | None:
    """Find the first chat JID matching a substring of JID or subject."""
    rows = conn.execute("""
        SELECT j.raw_string AS jid, c.subject
        FROM chat c
        JOIN jid j ON c.jid_row_id = j._id
    """).fetchall()
    filt = filter_str.lower()
    for r in rows:
        jid = r["jid"] or ""
        subject = r["subject"] or ""
        if filt in jid.lower() or filt in subject.lower():
            return jid
    return None


def get_chats(conn: sqlite3.Connection) -> list[Chat]:
    """List all chats with message counts."""
    rows = conn.execute("""
        SELECT j.raw_string AS jid, c.subject,
               COUNT(m._id) AS message_count
        FROM chat c
        LEFT JOIN jid j ON c.jid_row_id = j._id
        LEFT JOIN message m ON m.chat_row_id = c._id
        GROUP BY c._id
        ORDER BY MAX(m.timestamp) DESC
    """).fetchall()
    return [
        Chat(
            jid=r["jid"] or "",
            subject=r["subject"],
            message_count=r["message_count"],
        )
        for r in rows
    ]


def get_media_messages(
    conn: sqlite3.Connection,
    chat_jid: str | None = None,
    media_types: list[int] | None = None,
    limit: int = 100_000,
) -> list[MediaMessage]:
    """Query messages with media metadata."""
    query = """
        SELECT m._id, m.timestamp, m.from_me, m.message_type,
               j2.raw_string AS chat_jid,
               mm.media_key, mm.direct_path, mm.message_url,
               mm.file_hash, mm.mime_type, mm.file_size,
               mm.media_name, mm.media_caption
        FROM message m
        JOIN message_media mm ON mm.message_row_id = m._id
        JOIN chat c ON m.chat_row_id = c._id
        JOIN jid j2 ON c.jid_row_id = j2._id
        WHERE mm.media_key IS NOT NULL
    """
    params: list = []

    if chat_jid:
        query += " AND j2.raw_string = ?"
        params.append(chat_jid)
    if media_types:
        placeholders = ",".join("?" * len(media_types))
        query += f" AND m.message_type IN ({placeholders})"
        params.extend(media_types)

    query += " ORDER BY m.timestamp DESC LIMIT ?"
    params.append(limit)

    rows = conn.execute(query, params).fetchall()
    return [
        MediaMessage(
            message_id=r["_id"],
            chat_jid=r["chat_jid"] or "",
            timestamp=r["timestamp"],
            from_me=bool(r["from_me"]),
            message_type=r["message_type"],
            media_key=r["media_key"],
            direct_path=r["direct_path"],
            message_url=r["message_url"],
            file_hash=r["file_hash"],
            mime_type=r["mime_type"],
            file_size=r["file_size"],
            media_name=r["media_name"],
            media_caption=r["media_caption"],
        )
        for r in rows
    ]
