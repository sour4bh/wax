import sqlite3

import pytest


@pytest.fixture
def tmp_data_dir(tmp_path):
    """Temporary data directory for pipeline output."""
    return tmp_path / "wax"


@pytest.fixture
def msgstore_db(tmp_path):
    """In-memory-like SQLite with WhatsApp msgstore schema."""
    db_path = tmp_path / "msgstore.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("""
        CREATE TABLE jid (
            _id INTEGER PRIMARY KEY,
            raw_string TEXT,
            server TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE chat (
            _id INTEGER PRIMARY KEY,
            jid_row_id INTEGER REFERENCES jid(_id),
            subject TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE message (
            _id INTEGER PRIMARY KEY,
            chat_row_id INTEGER REFERENCES chat(_id),
            sender_jid_row_id INTEGER REFERENCES jid(_id),
            from_me INTEGER DEFAULT 0,
            text_data TEXT,
            timestamp INTEGER,
            message_type INTEGER
        )
    """)
    # Seed test data — enough messages to exceed MIN_WINDOW_TOKENS (30)
    conn.execute("INSERT INTO jid VALUES (1, '15551234567@s.whatsapp.net', 's.whatsapp.net')")
    conn.execute("INSERT INTO jid VALUES (2, '15559876543@s.whatsapp.net', 's.whatsapp.net')")
    conn.execute("INSERT INTO chat VALUES (1, 1, NULL)")
    msgs = [
        (1, 1, 2, 0, "hello how are you doing today", 1700000000000, None),
        (2, 1, 2, 0, "I was thinking we should meet up this weekend", 1700000001000, None),
        (3, 1, None, 1, "yeah that sounds great, where should we go", 1700000002000, None),
        (4, 1, 2, 0, "maybe that new italian place downtown", 1700000003000, None),
        (5, 1, None, 1, "perfect lets do saturday evening around seven", 1700000004000, None),
    ]
    conn.executemany("INSERT INTO message VALUES (?, ?, ?, ?, ?, ?, ?)", msgs)
    conn.commit()
    conn.close()
    return db_path
