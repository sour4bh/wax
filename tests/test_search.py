from wax.db import Message
from wax.search import _group_into_windows


def _msg(ts: int, text: str = "hello") -> Message:
    return Message(
        id=ts,
        chat_jid="test@s.whatsapp.net",
        sender_jid=None,
        text=text,
        timestamp=ts,
        media_type=None,
        from_me=False,
    )


def test_group_into_windows_single():
    msgs = [_msg(1000), _msg(2000), _msg(3000)]
    windows = _group_into_windows(msgs, gap_ms=5000)
    assert len(windows) == 1
    assert len(windows[0]) == 3


def test_group_into_windows_split():
    msgs = [_msg(1000), _msg(2000), _msg(100_000)]
    windows = _group_into_windows(msgs, gap_ms=5000)
    assert len(windows) == 2
    assert len(windows[0]) == 2
    assert len(windows[1]) == 1


def test_group_into_windows_empty():
    assert _group_into_windows([], gap_ms=5000) == []


def test_group_into_windows_all_separate():
    msgs = [_msg(0), _msg(10_000), _msg(20_000)]
    windows = _group_into_windows(msgs, gap_ms=5000)
    assert len(windows) == 3


def test_export_documents(msgstore_db):
    """Test export using the conftest fixture."""
    from wax.search import export_documents

    docs = export_documents(msgstore_db)
    assert len(docs) > 0
    doc = docs[0]
    assert doc.source == "whatsapp"
    assert doc.metadata["chat_jid"] == "15551234567@s.whatsapp.net"
    assert "hello" in doc.content
