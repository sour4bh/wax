import hashlib
import zlib

import pytest
from Crypto.Cipher import AES

from wax.crypto import DecryptError, decrypt_backup, derive_key, parse_header

KEY_HEX = "aa" * 32  # 64 hex chars = 32 bytes
KEY_BYTES = bytes.fromhex(KEY_HEX)
SQLITE_MAGIC = b"SQLite format 3\x00"


def _build_protobuf_header(iv: bytes) -> bytes:
    """Build a minimal BackupPrefix protobuf containing the IV.

    Wire format:
      field 3 (tag=0x1a), length-delimited, contains:
        field 1 (tag=0x0a), length-delimited, 16 bytes = IV
    """
    # Inner: field 1, length 16, IV bytes
    inner = b"\x0a\x10" + iv
    # Outer: field 3, length of inner
    outer = b"\x1a" + bytes([len(inner)]) + inner
    return outer


def _build_crypt15(
    plaintext: bytes, raw_key: bytes, *, compress: bool = False
) -> bytes:
    """Build a crypt15 file with protobuf header for testing."""
    if compress:
        plaintext = zlib.compress(plaintext)

    iv = b"\x01" * 16
    aes_key = derive_key(raw_key)
    cipher = AES.new(aes_key, AES.MODE_GCM, nonce=iv)
    ciphertext, tag = cipher.encrypt_and_digest(plaintext)

    protobuf = _build_protobuf_header(iv)
    md5_hash = hashlib.md5()

    buf = bytearray()
    # Byte 0: protobuf size
    buf += bytes([len(protobuf)])
    md5_hash.update(bytes([len(protobuf)]))
    # No features flag (skip)
    # Protobuf message
    buf += protobuf
    md5_hash.update(protobuf)
    # Encrypted payload: ciphertext + GCM tag + MD5 checksum
    md5_hash.update(ciphertext)
    md5_hash.update(tag)
    buf += ciphertext
    buf += tag
    buf += md5_hash.digest()
    return bytes(buf)


def test_decrypt_raw_sqlite():
    plaintext = SQLITE_MAGIC + b"test database content"
    data = _build_crypt15(plaintext, KEY_BYTES)
    result = decrypt_backup(data, KEY_HEX)
    assert result == plaintext


def test_decrypt_compressed():
    plaintext = SQLITE_MAGIC + b"test database content" * 100
    data = _build_crypt15(plaintext, KEY_BYTES, compress=True)
    result = decrypt_backup(data, KEY_HEX)
    assert result == plaintext


def test_decrypt_wrong_key():
    plaintext = SQLITE_MAGIC + b"content"
    data = _build_crypt15(plaintext, KEY_BYTES)
    wrong_key = "bb" * 32
    with pytest.raises(DecryptError, match="decryption failed"):
        decrypt_backup(data, wrong_key)


def test_decrypt_invalid_key_length():
    with pytest.raises(DecryptError, match="64 hex chars"):
        decrypt_backup(b"dummy", "aabb")


def test_parse_header_empty():
    with pytest.raises(DecryptError, match="empty file"):
        parse_header(b"")


def test_parse_header_truncated():
    # Protobuf size says 200 bytes but only 5 available
    with pytest.raises(DecryptError, match="truncated protobuf"):
        parse_header(b"\xc8" + b"\x00" * 5)


def test_parse_header_no_iv():
    # Valid protobuf structure but no 16-byte field
    protobuf = b"\x08\x01"  # field 1, varint, value 1
    data = bytes([len(protobuf)]) + protobuf + b"\x00" * 64
    with pytest.raises(DecryptError, match="failed to extract"):
        parse_header(data)


def test_decrypt_with_spaces_in_key():
    plaintext = SQLITE_MAGIC + b"content"
    data = _build_crypt15(plaintext, KEY_BYTES)
    spaced_key = " ".join(["aa"] * 32)
    result = decrypt_backup(data, spaced_key)
    assert result == plaintext


def test_derive_key_wrong_length():
    with pytest.raises(DecryptError, match="32 bytes"):
        derive_key(b"\x00" * 16)
