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
    # Seed test data
    conn.execute("INSERT INTO jid VALUES (1, '15551234567@s.whatsapp.net', 's.whatsapp.net')")
    conn.execute("INSERT INTO jid VALUES (2, '15559876543@s.whatsapp.net', 's.whatsapp.net')")
    conn.execute("INSERT INTO chat VALUES (1, 1, NULL)")
    conn.execute(
        "INSERT INTO message VALUES (1, 1, 2, 0, 'hello', 1700000000000, NULL)"
    )
    conn.execute(
        "INSERT INTO message VALUES (2, 1, 2, 0, 'world', 1700000001000, NULL)"
    )
    conn.execute(
        "INSERT INTO message VALUES (3, 1, NULL, 1, 'hi back', 1700000002000, NULL)"
    )
    conn.commit()
    conn.close()
    return db_path
