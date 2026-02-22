"""Crypt15 backup decryption.

The crypt15 format uses a protobuf-encoded header:
  [1 byte]  protobuf message size
  [1 byte]  optional features flag (0x01 if present)
  [N bytes] protobuf message (BackupPrefix, contains IV)
  [remaining] AES-256-GCM encrypted data (ciphertext + 16-byte tag)

The 64-digit hex key is used to derive the AES key via HKDF:
  PRK = HMAC-SHA256(zeros_32, raw_key)
  AES_KEY = HMAC-SHA256(PRK, "backup encryption\x01")
"""

import hashlib
import hmac
import io
import logging
import zlib
from dataclasses import dataclass

from Crypto.Cipher import AES

log = logging.getLogger("wax.crypto")

SQLITE_MAGIC = b"SQLite format 3\x00"
GCM_TAG_SIZE = 16
MD5_CHECKSUM_SIZE = 16


class DecryptError(Exception):
    pass


@dataclass
class Header:
    iv: bytes
    encrypted_data: bytes


def derive_key(raw_key: bytes) -> bytes:
    """HKDF-like key derivation for crypt15."""
    if len(raw_key) != 32:
        raise DecryptError(f"key must be 32 bytes, got {len(raw_key)}")
    prk = hmac.new(b"\x00" * 32, raw_key, hashlib.sha256).digest()
    return hmac.new(prk, b"backup encryption\x01", hashlib.sha256).digest()


def parse_header(data: bytes) -> Header:
    """Parse crypt15 protobuf header, extract IV and encrypted payload."""
    stream = io.BytesIO(data)

    # First byte: protobuf message size
    size_byte = stream.read(1)
    if not size_byte:
        raise DecryptError("empty file")
    protobuf_size = size_byte[0]

    # Check for optional features flag (0x01 means msgstore features present)
    next_byte = data[stream.tell()]
    if next_byte != 1:
        features_flag = 0
    else:
        stream.read(1)  # consume the flag
        features_flag = 1

    # Read protobuf message
    protobuf_raw = stream.read(protobuf_size)
    if len(protobuf_raw) != protobuf_size:
        raise DecryptError(f"truncated protobuf: expected {protobuf_size}, got {len(protobuf_raw)}")

    # Extract IV from protobuf
    iv = _extract_iv_from_protobuf(protobuf_raw)
    if not iv or len(iv) != 16:
        raise DecryptError("failed to extract 16-byte IV from protobuf header")

    log.debug("IV: %s, features_flag: %d", iv.hex(), features_flag)

    # Remaining bytes are the encrypted payload
    encrypted_data = stream.read()
    return Header(iv=iv, encrypted_data=encrypted_data)


def _extract_iv_from_protobuf(raw: bytes) -> bytes | None:
    """Extract IV from BackupPrefix protobuf without depending on compiled proto files.

    The IV is stored in a nested message. We look for a 16-byte bytes field
    by scanning protobuf wire format.
    """
    try:
        from wa_crypt_tools.proto import backup_prefix_pb2 as prefix

        header = prefix.BackupPrefix()
        header.ParseFromString(raw)
        if len(header.c15_iv.IV) == 16:
            return bytes(header.c15_iv.IV)
    except Exception:
        pass

    # Fallback: scan for 16-byte bytes fields in protobuf wire format
    return _scan_protobuf_for_iv(raw)


def _scan_protobuf_for_iv(raw: bytes) -> bytes | None:
    """Scan raw protobuf bytes for a 16-byte bytes field (likely the IV)."""
    pos = 0
    candidates = []
    while pos < len(raw):
        try:
            # Read varint (field tag)
            tag, pos = _read_varint(raw, pos)
            wire_type = tag & 0x07
            if wire_type == 0:  # varint
                _, pos = _read_varint(raw, pos)
            elif wire_type == 2:  # length-delimited
                length, pos = _read_varint(raw, pos)
                field_data = raw[pos : pos + length]
                pos += length
                if length == 16:
                    candidates.append(field_data)
                elif length > 2:
                    # Recurse into nested messages
                    nested = _scan_protobuf_for_iv(field_data)
                    if nested:
                        candidates.append(nested)
            elif wire_type == 5:  # 32-bit
                pos += 4
            elif wire_type == 1:  # 64-bit
                pos += 8
            else:
                break
        except (IndexError, ValueError):
            break

    return candidates[0] if candidates else None


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    """Read a protobuf varint from data at pos. Returns (value, new_pos)."""
    result = 0
    shift = 0
    while pos < len(data):
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return result, pos
        shift += 7
    raise ValueError("truncated varint")


def decrypt_backup(backup_data: bytes, hex_key: str) -> bytes:
    """Decrypt a crypt15 backup using a 64-digit hex key. Returns raw SQLite bytes."""
    clean_key = hex_key.replace(" ", "")
    if len(clean_key) != 64:
        raise DecryptError(f"expected 64 hex chars, got {len(clean_key)}")

    raw_key = bytes.fromhex(clean_key)
    aes_key = derive_key(raw_key)

    header = parse_header(backup_data)

    # The encrypted payload ends with: ciphertext | GCM_tag(16) | MD5_checksum(16)
    # For multifile/incremental backups there's no MD5 checksum, just: ciphertext | GCM_tag(16)
    enc = header.encrypted_data
    if len(enc) < GCM_TAG_SIZE + MD5_CHECKSUM_SIZE:
        raise DecryptError("encrypted data too short")

    # Try standard format first (with MD5 checksum at end)
    ciphertext = enc[: -(GCM_TAG_SIZE + MD5_CHECKSUM_SIZE)]
    tag = enc[-(GCM_TAG_SIZE + MD5_CHECKSUM_SIZE) : -MD5_CHECKSUM_SIZE]

    cipher = AES.new(aes_key, AES.MODE_GCM, nonce=header.iv)
    try:
        plaintext = cipher.decrypt_and_verify(ciphertext, tag)
    except ValueError:
        # Fallback: multifile format (no checksum, tag is last 16 bytes)
        log.debug("standard format failed, trying multifile format")
        ciphertext = enc[:-GCM_TAG_SIZE]
        tag = enc[-GCM_TAG_SIZE:]
        cipher = AES.new(aes_key, AES.MODE_GCM, nonce=header.iv)
        try:
            plaintext = cipher.decrypt_and_verify(ciphertext, tag)
        except ValueError as e:
            raise DecryptError(f"decryption failed (wrong key or corrupted backup): {e}") from e

    return _decompress(plaintext)


def _decompress(data: bytes) -> bytes:
    """Decompress if zlib-compressed, otherwise return as-is."""
    if data[:16] == SQLITE_MAGIC:
        return data

    try:
        return zlib.decompress(data)
    except zlib.error:
        pass

    try:
        return zlib.decompress(data, wbits=-15)
    except zlib.error:
        return data
