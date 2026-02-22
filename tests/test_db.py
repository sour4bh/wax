from wax.db import get_chats, get_messages, open_db


def test_open_db(msgstore_db):
    conn = open_db(msgstore_db)
    assert conn is not None
    conn.close()


def test_get_messages(msgstore_db):
    conn = open_db(msgstore_db)
    msgs = get_messages(conn, limit=10)
    assert len(msgs) == 3
    # Ordered by timestamp DESC
    assert msgs[0].text == "hi back"
    assert msgs[0].from_me is True
    assert msgs[1].text == "world"
    assert msgs[2].text == "hello"
    conn.close()


def test_get_messages_since_ts(msgstore_db):
    conn = open_db(msgstore_db)
    msgs = get_messages(conn, since_ts=1700000000500, limit=10)
    assert len(msgs) == 2
    assert msgs[0].text == "hi back"
    assert msgs[1].text == "world"
    conn.close()


def test_get_messages_by_chat(msgstore_db):
    conn = open_db(msgstore_db)
    msgs = get_messages(conn, chat_jid="15551234567@s.whatsapp.net", limit=10)
    assert len(msgs) == 3
    conn.close()


def test_get_messages_unknown_chat(msgstore_db):
    conn = open_db(msgstore_db)
    msgs = get_messages(conn, chat_jid="unknown@s.whatsapp.net", limit=10)
    assert len(msgs) == 0
    conn.close()


def test_get_chats(msgstore_db):
    conn = open_db(msgstore_db)
    chats = get_chats(conn)
    assert len(chats) == 1
    assert chats[0].jid == "15551234567@s.whatsapp.net"
    assert chats[0].message_count == 3
    conn.close()
