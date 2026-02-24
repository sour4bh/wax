"""Chat analytics for WhatsApp backup database."""

import json
import logging
import re
import sqlite3
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from wax.contacts import build_resolver, resolve
from wax.db import open_db

log = logging.getLogger("wax.stats")

# Message types to exclude from user-facing counts (system/meta events)
SYSTEM_TYPES = {7, 15, 25, 26, 27, 28, 45}
SYSTEM_TYPES_SQL = ",".join(str(t) for t in SYSTEM_TYPES)

# Message types considered "media"
MEDIA_TYPES = {
    1: "image", 2: "contact", 3: "video", 5: "location",
    9: "document", 10: "voice", 13: "audio", 49: "sticker",
    55: "gif", 57: "video_note", 90: "poll",
}

CONVERSATION_GAP_MS = 8 * 3600_000
RESPONSE_TIME_CAP_MS = 24 * 3600_000

EMOJI_RE = re.compile(
    "["
    "\U0001F600-\U0001F64F"
    "\U0001F300-\U0001F5FF"
    "\U0001F680-\U0001F6FF"
    "\U0001F1E0-\U0001F1FF"
    "\U00002702-\U000027B0"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\U00002600-\U000026FF"
    "\U0000200D"
    "\U0000FE0F"
    "]+",
    flags=re.UNICODE,
)


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------

@dataclass
class Summary:
    total_messages: int
    total_chats: int
    active_chats: int
    first_date: str
    last_date: str
    daily_average: float
    total_media: int
    total_text: int
    busiest_day: str
    busiest_day_count: int
    busiest_chat_jid: str
    busiest_chat_name: str


@dataclass
class HeatmapCell:
    day: int   # 0=Mon .. 6=Sun
    hour: int
    count: int


@dataclass
class ResponseTime:
    chat_jid: str
    chat_name: str
    avg_response_s: float
    sample_count: int


@dataclass
class EmojiStat:
    emoji: str
    count: int


@dataclass
class TopChat:
    chat_jid: str
    chat_name: str
    message_count: int
    media_count: int
    first_date: str
    last_date: str


@dataclass
class MediaBreakdown:
    type_name: str
    count: int


@dataclass
class StarterStat:
    name: str
    initiated: int


@dataclass
class LengthTrend:
    period: str
    avg_length: float
    message_count: int


# ---------------------------------------------------------------------------
# Query functions
# ---------------------------------------------------------------------------

def _chat_filter_sql(chat_jid: str | None) -> tuple[str, list]:
    if not chat_jid:
        return "", []
    clause = (
        " AND c._id = (SELECT c2._id FROM chat c2"
        " JOIN jid j2 ON c2.jid_row_id = j2._id"
        " WHERE j2.raw_string = ?)"
    )
    return clause, [chat_jid]


def _date_filter_sql(since: str | None, until: str | None) -> tuple[str, list]:
    clause = ""
    params: list = []
    if since:
        ts = int(datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=UTC).timestamp() * 1000)
        clause += " AND m.timestamp >= ?"
        params.append(ts)
    if until:
        ts = int(datetime.strptime(until, "%Y-%m-%d").replace(tzinfo=UTC).timestamp() * 1000)
        clause += " AND m.timestamp < ?"
        params.append(ts)
    return clause, params


def get_summary(
    conn: sqlite3.Connection,
    chat_jid: str | None = None,
    contacts: dict[str, str] | None = None,
    since: str | None = None,
    until: str | None = None,
) -> Summary:
    cf, cp = _chat_filter_sql(chat_jid)
    df, dp = _date_filter_sql(since, until)
    params = cp + dp

    media_types_sql = ",".join(str(t) for t in MEDIA_TYPES)

    row = conn.execute(f"""
        SELECT
            COUNT(*) AS total,
            MIN(m.timestamp) AS first_ts,
            MAX(m.timestamp) AS last_ts,
            COUNT(DISTINCT m.chat_row_id) AS active_chats,
            SUM(CASE WHEN m.message_type = 0 THEN 1 ELSE 0 END) AS text_count,
            SUM(CASE WHEN m.message_type IN ({media_types_sql}) THEN 1 ELSE 0 END) AS media_count
        FROM message m
        JOIN chat c ON m.chat_row_id = c._id
        WHERE m.message_type NOT IN ({SYSTEM_TYPES_SQL})
        {cf}{df}
    """, params).fetchone()

    total_chats = conn.execute("SELECT COUNT(*) FROM chat").fetchone()[0]
    first_ts = row["first_ts"] or 0
    last_ts = row["last_ts"] or 0
    first_dt = datetime.fromtimestamp(first_ts / 1000, tz=UTC)
    last_dt = datetime.fromtimestamp(last_ts / 1000, tz=UTC)
    days = max((last_ts - first_ts) / 86_400_000, 1)

    # Busiest day
    bd = conn.execute(f"""
        SELECT DATE(m.timestamp / 1000, 'unixepoch') AS day, COUNT(*) AS cnt
        FROM message m
        JOIN chat c ON m.chat_row_id = c._id
        WHERE m.message_type NOT IN ({SYSTEM_TYPES_SQL})
        {cf}{df}
        GROUP BY day ORDER BY cnt DESC LIMIT 1
    """, params).fetchone()

    # Busiest chat
    bc = conn.execute(f"""
        SELECT j.raw_string AS jid, c.subject, COUNT(m._id) AS cnt
        FROM message m
        JOIN chat c ON m.chat_row_id = c._id
        JOIN jid j ON c.jid_row_id = j._id
        WHERE m.message_type NOT IN ({SYSTEM_TYPES_SQL})
        {cf}{df}
        GROUP BY c._id ORDER BY cnt DESC LIMIT 1
    """, params).fetchone()

    contacts = contacts or {}

    return Summary(
        total_messages=row["total"],
        total_chats=total_chats,
        active_chats=row["active_chats"],
        first_date=first_dt.strftime("%Y-%m-%d"),
        last_date=last_dt.strftime("%Y-%m-%d"),
        daily_average=round(row["total"] / days, 1),
        total_media=row["media_count"] or 0,
        total_text=row["text_count"] or 0,
        busiest_day=bd["day"] if bd else "",
        busiest_day_count=bd["cnt"] if bd else 0,
        busiest_chat_jid=bc["jid"] if bc else "",
        busiest_chat_name=(bc["subject"] or resolve(bc["jid"], contacts)) if bc else "",
    )


def get_heatmap(
    conn: sqlite3.Connection,
    chat_jid: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[HeatmapCell]:
    cf, cp = _chat_filter_sql(chat_jid)
    df, dp = _date_filter_sql(since, until)

    rows = conn.execute(f"""
        SELECT
            CAST(strftime('%w', m.timestamp / 1000, 'unixepoch', 'localtime') AS INTEGER) AS dow,
            CAST(strftime('%H', m.timestamp / 1000, 'unixepoch', 'localtime') AS INTEGER) AS hour,
            COUNT(*) AS cnt
        FROM message m
        JOIN chat c ON m.chat_row_id = c._id
        WHERE m.message_type NOT IN ({SYSTEM_TYPES_SQL})
        {cf}{df}
        GROUP BY dow, hour
        ORDER BY dow, hour
    """, cp + dp).fetchall()

    # SQLite %w: 0=Sunday. Remap to 0=Monday.
    return [
        HeatmapCell(day=(r["dow"] - 1) % 7, hour=r["hour"], count=r["cnt"])
        for r in rows
    ]


def get_top_chats(
    conn: sqlite3.Connection,
    contacts: dict[str, str] | None = None,
    limit: int = 10,
    since: str | None = None,
    until: str | None = None,
) -> list[TopChat]:
    df, dp = _date_filter_sql(since, until)
    contacts = contacts or {}

    media_types_sql = ",".join(str(t) for t in MEDIA_TYPES)
    rows = conn.execute(f"""
        SELECT
            j.raw_string AS jid, c.subject,
            COUNT(m._id) AS message_count,
            SUM(CASE WHEN m.message_type IN ({media_types_sql}) THEN 1 ELSE 0 END) AS media_count,
            MIN(m.timestamp) AS first_ts,
            MAX(m.timestamp) AS last_ts
        FROM message m
        JOIN chat c ON m.chat_row_id = c._id
        JOIN jid j ON c.jid_row_id = j._id
        WHERE m.message_type NOT IN ({SYSTEM_TYPES_SQL})
        {df}
        GROUP BY c._id
        ORDER BY message_count DESC
        LIMIT ?
    """, dp + [limit]).fetchall()

    return [
        TopChat(
            chat_jid=r["jid"],
            chat_name=r["subject"] or resolve(r["jid"], contacts),
            message_count=r["message_count"],
            media_count=r["media_count"] or 0,
            first_date=datetime.fromtimestamp(r["first_ts"] / 1000, tz=UTC).strftime("%Y-%m-%d"),
            last_date=datetime.fromtimestamp(r["last_ts"] / 1000, tz=UTC).strftime("%Y-%m-%d"),
        )
        for r in rows
    ]


def get_media_breakdown(
    conn: sqlite3.Connection,
    chat_jid: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[MediaBreakdown]:
    cf, cp = _chat_filter_sql(chat_jid)
    df, dp = _date_filter_sql(since, until)

    media_types_sql = ",".join(str(t) for t in MEDIA_TYPES)
    rows = conn.execute(f"""
        SELECT m.message_type, COUNT(*) AS cnt
        FROM message m
        JOIN chat c ON m.chat_row_id = c._id
        WHERE m.message_type IN ({media_types_sql})
        {cf}{df}
        GROUP BY m.message_type
        ORDER BY cnt DESC
    """, cp + dp).fetchall()

    return [
        MediaBreakdown(
            type_name=MEDIA_TYPES.get(r["message_type"], f"type_{r['message_type']}"),
            count=r["cnt"],
        )
        for r in rows
    ]


def get_response_times(
    conn: sqlite3.Connection,
    contacts: dict[str, str] | None = None,
    chat_jid: str | None = None,
    limit: int = 20,
    since: str | None = None,
    until: str | None = None,
) -> list[ResponseTime]:
    cf, cp = _chat_filter_sql(chat_jid)
    df, dp = _date_filter_sql(since, until)
    contacts = contacts or {}

    rows = conn.execute(f"""
        WITH ordered AS (
            SELECT
                m.chat_row_id,
                m.from_me,
                m.timestamp,
                LAG(m.from_me) OVER (
                    PARTITION BY m.chat_row_id ORDER BY m.timestamp
                ) AS prev_from_me,
                LAG(m.timestamp) OVER (PARTITION BY m.chat_row_id ORDER BY m.timestamp) AS prev_ts
            FROM message m
            JOIN chat c ON m.chat_row_id = c._id
            WHERE m.message_type NOT IN ({SYSTEM_TYPES_SQL})
              AND m.timestamp > 0
              {cf}{df}
        )
        SELECT
            j.raw_string AS chat_jid,
            c.subject,
            AVG(o.timestamp - o.prev_ts) AS avg_ms,
            COUNT(*) AS sample_count
        FROM ordered o
        JOIN chat c ON o.chat_row_id = c._id
        JOIN jid j ON c.jid_row_id = j._id
        WHERE o.from_me != o.prev_from_me
          AND (o.timestamp - o.prev_ts) < {RESPONSE_TIME_CAP_MS}
          AND (o.timestamp - o.prev_ts) > 1000
        GROUP BY o.chat_row_id
        HAVING sample_count >= 5
        ORDER BY avg_ms ASC
        LIMIT ?
    """, cp + dp + [limit]).fetchall()

    return [
        ResponseTime(
            chat_jid=r["chat_jid"],
            chat_name=r["subject"] or resolve(r["chat_jid"], contacts),
            avg_response_s=round(r["avg_ms"] / 1000, 1),
            sample_count=r["sample_count"],
        )
        for r in rows
    ]


def get_conversation_starters(
    conn: sqlite3.Connection,
    contacts: dict[str, str] | None = None,
    chat_jid: str | None = None,
    limit: int = 20,
    since: str | None = None,
    until: str | None = None,
) -> list[StarterStat]:
    cf, cp = _chat_filter_sql(chat_jid)
    df, dp = _date_filter_sql(since, until)
    contacts = contacts or {}

    rows = conn.execute(f"""
        WITH msg_ordered AS (
            SELECT
                m.chat_row_id,
                m.from_me,
                m.timestamp,
                m.sender_jid_row_id,
                LAG(m.timestamp) OVER (PARTITION BY m.chat_row_id ORDER BY m.timestamp) AS prev_ts
            FROM message m
            JOIN chat c ON m.chat_row_id = c._id
            WHERE m.message_type NOT IN ({SYSTEM_TYPES_SQL})
            {cf}{df}
        ),
        starters AS (
            SELECT from_me, sender_jid_row_id
            FROM msg_ordered
            WHERE prev_ts IS NULL
               OR (timestamp - prev_ts) > {CONVERSATION_GAP_MS}
        )
        SELECT
            CASE WHEN s.from_me = 1 THEN 'me'
                 ELSE COALESCE(j.raw_string, 'unknown') END AS starter,
            COUNT(*) AS cnt
        FROM starters s
        LEFT JOIN jid j ON s.sender_jid_row_id = j._id
        GROUP BY starter
        ORDER BY cnt DESC
        LIMIT ?
    """, cp + dp + [limit]).fetchall()

    return [
        StarterStat(
            name="me" if r["starter"] == "me" else resolve(r["starter"], contacts),
            initiated=r["cnt"],
        )
        for r in rows
    ]


def get_emoji_stats(
    conn: sqlite3.Connection,
    chat_jid: str | None = None,
    limit: int = 30,
    since: str | None = None,
    until: str | None = None,
) -> list[EmojiStat]:
    cf, cp = _chat_filter_sql(chat_jid)
    df, dp = _date_filter_sql(since, until)

    counter: Counter[str] = Counter()
    cursor = conn.execute(f"""
        SELECT m.text_data
        FROM message m
        JOIN chat c ON m.chat_row_id = c._id
        WHERE m.message_type = 0
          AND m.text_data IS NOT NULL
          AND m.text_data != ''
          {cf}{df}
    """, cp + dp)

    while True:
        rows = cursor.fetchmany(1000)
        if not rows:
            break
        for r in rows:
            for match in EMOJI_RE.finditer(r["text_data"]):
                # Split ZWJ sequences into individual display emojis
                counter[match.group()] += 1

    return [EmojiStat(emoji=e, count=c) for e, c in counter.most_common(limit)]


def get_length_trends(
    conn: sqlite3.Connection,
    chat_jid: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[LengthTrend]:
    cf, cp = _chat_filter_sql(chat_jid)
    df, dp = _date_filter_sql(since, until)

    rows = conn.execute(f"""
        SELECT
            strftime('%Y-%m', m.timestamp / 1000, 'unixepoch') AS period,
            AVG(LENGTH(m.text_data)) AS avg_len,
            COUNT(*) AS cnt
        FROM message m
        JOIN chat c ON m.chat_row_id = c._id
        WHERE m.message_type = 0
          AND m.text_data IS NOT NULL
          AND m.text_data != ''
          {cf}{df}
        GROUP BY period
        ORDER BY period
    """, cp + dp).fetchall()

    return [
        LengthTrend(
            period=r["period"],
            avg_length=round(r["avg_len"], 1),
            message_count=r["cnt"],
        )
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
HEAT_CHARS = " .:-=#"


def _table(headers: list[str], rows: list[list[str]], alignments: str = "") -> str:
    if not rows:
        return "  (no data)"
    widths = [max(len(h), max(len(r[i]) for r in rows)) for i, h in enumerate(headers)]
    lines = []
    lines.append("  ".join(h.ljust(w) for h, w in zip(headers, widths, strict=True)))
    lines.append("  ".join("-" * w for w in widths))
    for row in rows:
        cells = []
        for i, (cell, w) in enumerate(zip(row, widths, strict=True)):
            align = alignments[i] if i < len(alignments) else "l"
            cells.append(cell.rjust(w) if align == "r" else cell.ljust(w))
        lines.append("  ".join(cells))
    return "\n".join(lines)


def _fmt_duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.0f}s"
    if seconds < 3600:
        return f"{seconds / 60:.0f}m"
    return f"{seconds / 3600:.1f}h"


def render_summary(s: Summary) -> str:
    lines = [
        "WhatsApp Backup Summary",
        "=" * 40,
        f"  Messages:     {s.total_messages:,}  ({s.total_text:,} text, {s.total_media:,} media)",
        f"  Chats:        {s.total_chats:,}  ({s.active_chats:,} active)",
        f"  Date range:   {s.first_date} to {s.last_date}",
        f"  Daily avg:    {s.daily_average:.1f} messages",
        f"  Busiest day:  {s.busiest_day} ({s.busiest_day_count:,} messages)",
        f"  Top chat:     {s.busiest_chat_name} ({s.busiest_chat_jid})",
    ]
    return "\n".join(lines)


def render_heatmap(cells: list[HeatmapCell]) -> str:
    grid: dict[tuple[int, int], int] = {}
    for c in cells:
        grid[(c.day, c.hour)] = c.count

    counts = [c.count for c in cells if c.count > 0]
    if not counts:
        return "  (no data)"

    # Quartile thresholds for heat chars
    counts.sort()
    q1 = counts[len(counts) // 4]
    q2 = counts[len(counts) // 2]
    q3 = counts[3 * len(counts) // 4]

    def char(n: int) -> str:
        if n == 0:
            return " "
        if n <= q1:
            return "."
        if n <= q2:
            return "-"
        if n <= q3:
            return "="
        return "#"

    lines = []
    hours_header = "     " + " ".join(f"{h:2d}" for h in range(24))
    lines.append(hours_header)
    for d in range(7):
        row = DAY_NAMES[d] + "  "
        row += " ".join(f" {char(grid.get((d, h), 0))}" for h in range(24))
        lines.append(row)
    return "\n".join(lines)


def render_top_chats(chats: list[TopChat]) -> str:
    rows = [
        [c.chat_name, str(c.message_count), str(c.media_count), c.first_date, c.last_date]
        for c in chats
    ]
    return _table(["Chat", "Msgs", "Media", "First", "Last"], rows, "lrrll")


def render_media_breakdown(items: list[MediaBreakdown]) -> str:
    total = sum(i.count for i in items)
    rows = [
        [i.type_name, str(i.count), f"{100 * i.count / total:.1f}%" if total else "0%"]
        for i in items
    ]
    return _table(["Type", "Count", "%"], rows, "lrr")


def render_response_times(times: list[ResponseTime]) -> str:
    rows = [
        [t.chat_name, _fmt_duration(t.avg_response_s), str(t.sample_count)]
        for t in times
    ]
    return _table(["Chat", "Avg Response", "Samples"], rows, "lrr")


def render_emoji_stats(emojis: list[EmojiStat]) -> str:
    rows = [[e.emoji, str(e.count)] for e in emojis]
    return _table(["Emoji", "Count"], rows, "lr")


def render_starters(starters: list[StarterStat]) -> str:
    total = sum(s.initiated for s in starters)
    rows = [
        [s.name, str(s.initiated), f"{100 * s.initiated / total:.1f}%" if total else "0%"]
        for s in starters
    ]
    return _table(["Who", "Started", "%"], rows, "lrr")


def render_lengths(trends: list[LengthTrend]) -> str:
    rows = [[t.period, f"{t.avg_length:.0f}", str(t.message_count)] for t in trends]
    return _table(["Month", "Avg Chars", "Messages"], rows, "lrr")


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

def run_stats(
    db_path: Path,
    *,
    chat_jid: str | None = None,
    modes: set[str],
    limit: int = 10,
    json_output: bool = False,
    since: str | None = None,
    until: str | None = None,
) -> None:
    """Run selected analytics and print results."""
    from wax.config import WAX_DIR

    data_dir = Path(db_path).parent if db_path.parent.name else WAX_DIR
    contacts = build_resolver(data_dir, data_dir / "wa.db")
    conn = open_db(db_path)

    results: dict = {}
    kw = {"chat_jid": chat_jid, "since": since, "until": until}

    if "summary" in modes:
        s = get_summary(conn, contacts=contacts, **kw)
        results["summary"] = s

    if "heatmap" in modes:
        results["heatmap"] = get_heatmap(conn, **kw)

    if "top_chats" in modes:
        results["top_chats"] = get_top_chats(
            conn, contacts=contacts, limit=limit, since=since, until=until,
        )

    if "media" in modes:
        results["media"] = get_media_breakdown(conn, **kw)

    if "response_times" in modes:
        results["response_times"] = get_response_times(conn, contacts=contacts, limit=limit, **kw)

    if "starters" in modes:
        results["starters"] = get_conversation_starters(conn, contacts=contacts, limit=limit, **kw)

    if "emoji" in modes:
        results["emoji"] = get_emoji_stats(conn, limit=limit, **kw)

    if "lengths" in modes:
        results["lengths"] = get_length_trends(conn, **kw)

    conn.close()

    if json_output:
        # Convert dataclasses to dicts for JSON
        out = {}
        for k, v in results.items():
            if isinstance(v, list):
                out[k] = [asdict(item) for item in v]
            else:
                out[k] = asdict(v)
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        _print_results(results)


def _print_results(results: dict) -> None:
    renderers = {
        "summary": lambda v: render_summary(v),
        "heatmap": lambda v: f"\nActivity Heatmap\n{render_heatmap(v)}",
        "top_chats": lambda v: f"\nTop Chats\n{render_top_chats(v)}",
        "media": lambda v: f"\nMedia Breakdown\n{render_media_breakdown(v)}",
        "response_times": lambda v: f"\nResponse Times\n{render_response_times(v)}",
        "starters": lambda v: f"\nConversation Starters\n{render_starters(v)}",
        "emoji": lambda v: f"\nEmoji Usage\n{render_emoji_stats(v)}",
        "lengths": lambda v: f"\nMessage Length Trends\n{render_lengths(v)}",
    }
    order = [
        "summary", "heatmap", "top_chats", "media",
        "response_times", "starters", "emoji", "lengths",
    ]
    for key in order:
        if key in results:
            print(renderers[key](results[key]))
            print()
