"""WhatsApp media file download and decryption.

Media files use per-file AES-256-CBC encryption with HKDF-derived keys,
separate from the backup-level crypt15 AES-256-GCM encryption.

CDN URLs expire after ~30 days. Success rate depends on backup freshness.
"""

import hashlib
import hmac
import logging
import mimetypes
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import requests
from Crypto.Cipher import AES

from wax.db import MediaMessage, get_media_messages, open_db

log = logging.getLogger("wax.media")

# HKDF info strings per WhatsApp media type
MEDIA_HKDF_INFO: dict[str, bytes] = {
    "image": b"WhatsApp Image Keys",
    "video": b"WhatsApp Video Keys",
    "audio": b"WhatsApp Audio Keys",
    "document": b"WhatsApp Document Keys",
}

# Map message_type int to media category
MESSAGE_TYPE_MAP: dict[int, str] = {
    1: "image",
    3: "video",
    9: "document",
    10: "audio",
    13: "audio",
    49: "image",    # stickers use image keys
    55: "image",    # gifs use image keys
    57: "video",    # video notes
}

# HKDF output layout (112 bytes total)
IV_LEN = 16
CIPHER_KEY_LEN = 32
MAC_KEY_LEN = 32
REF_KEY_LEN = 32
EXPANDED_LEN = IV_LEN + CIPHER_KEY_LEN + MAC_KEY_LEN + REF_KEY_LEN

# Truncated HMAC at end of encrypted media file
MAC_LEN = 10

WA_CDN_BASE = "https://mmg.whatsapp.net"
DOWNLOAD_TIMEOUT = 60


class MediaDecryptError(Exception):
    pass


@dataclass
class MediaKeys:
    iv: bytes
    cipher_key: bytes
    mac_key: bytes
    ref_key: bytes


@dataclass
class MediaResult:
    total: int
    downloaded: int
    decrypted: int
    skipped: int
    failed: int
    errors: list[str]


# ---------------------------------------------------------------------------
# Crypto
# ---------------------------------------------------------------------------

def _hkdf_expand(key: bytes, info: bytes, length: int) -> bytes:
    """HKDF-SHA256: extract (zeros salt) + expand."""
    prk = hmac.new(b"\x00" * 32, key, hashlib.sha256).digest()
    result = b""
    prev = b""
    i = 1
    while len(result) < length:
        prev = hmac.new(
            prk, prev + info + bytes([i]), hashlib.sha256
        ).digest()
        result += prev
        i += 1
    return result[:length]


def derive_media_keys(media_key: bytes, media_type: str) -> MediaKeys:
    """Derive IV, cipher key, MAC key, ref key from media_key."""
    info = MEDIA_HKDF_INFO.get(media_type)
    if not info:
        raise MediaDecryptError(f"unknown media type: {media_type}")

    expanded = _hkdf_expand(media_key, info, EXPANDED_LEN)
    return MediaKeys(
        iv=expanded[:IV_LEN],
        cipher_key=expanded[IV_LEN:IV_LEN + CIPHER_KEY_LEN],
        mac_key=expanded[IV_LEN + CIPHER_KEY_LEN:IV_LEN + CIPHER_KEY_LEN + MAC_KEY_LEN],
        ref_key=expanded[-REF_KEY_LEN:],
    )


def decrypt_media(
    encrypted_data: bytes, media_key: bytes, media_type: str,
) -> bytes:
    """Decrypt a WhatsApp media file.

    File format: [ciphertext][10-byte truncated HMAC-SHA256]
    Decryption: AES-256-CBC with PKCS7 padding.
    """
    if len(encrypted_data) <= MAC_LEN:
        raise MediaDecryptError("encrypted data too short")

    keys = derive_media_keys(media_key, media_type)

    ciphertext = encrypted_data[:-MAC_LEN]
    file_mac = encrypted_data[-MAC_LEN:]

    # Verify HMAC-SHA256(mac_key, iv + ciphertext)[:10]
    h = hmac.new(keys.mac_key, keys.iv + ciphertext, hashlib.sha256)
    computed_mac = h.digest()[:MAC_LEN]
    if not hmac.compare_digest(computed_mac, file_mac):
        raise MediaDecryptError("MAC verification failed")

    cipher = AES.new(keys.cipher_key, AES.MODE_CBC, iv=keys.iv)
    plaintext = cipher.decrypt(ciphertext)

    # Remove PKCS7 padding
    pad_len = plaintext[-1]
    if pad_len < 1 or pad_len > 16:
        raise MediaDecryptError(f"invalid PKCS7 padding: {pad_len}")
    plaintext = plaintext[:-pad_len]

    return plaintext


# ---------------------------------------------------------------------------
# URL construction and download
# ---------------------------------------------------------------------------

def build_media_url(
    direct_path: str | None, message_url: str | None,
) -> str | None:
    """Construct CDN download URL. Prefer message_url, fall back to direct_path."""
    if message_url:
        return message_url
    if direct_path:
        return f"{WA_CDN_BASE}/{direct_path.lstrip('/')}"
    return None


def _download_encrypted(url: str, dest: Path) -> Path:
    """Download encrypted media file from WhatsApp CDN."""
    resp = requests.get(url, stream=True, timeout=DOWNLOAD_TIMEOUT)
    resp.raise_for_status()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as f:
        for chunk in resp.iter_content(chunk_size=1024 * 1024):
            f.write(chunk)
    return dest


# ---------------------------------------------------------------------------
# File organization
# ---------------------------------------------------------------------------

# Friendly type names for directory structure
TYPE_DIR_MAP: dict[int, str] = {
    1: "image", 3: "video", 9: "document", 10: "audio",
    13: "audio", 49: "sticker", 55: "gif", 57: "video_note",
}


def _ext_from_mime(mime_type: str | None) -> str:
    if not mime_type:
        return ""
    ext = mimetypes.guess_extension(mime_type)
    if ext == ".jpe":
        return ".jpg"
    return ext or ""


def media_dest_path(
    data_dir: Path,
    msg: MediaMessage,
) -> Path:
    """Compute destination path for a media file."""
    dt = datetime.fromtimestamp(msg.timestamp / 1000, tz=UTC)
    month_dir = dt.strftime("%Y-%m")
    type_dir = TYPE_DIR_MAP.get(msg.message_type, "other")

    ext = _ext_from_mime(msg.mime_type)
    if msg.media_name:
        filename = f"{msg.message_id}_{msg.media_name}"
        if ext and not filename.endswith(ext):
            filename += ext
    elif msg.file_hash:
        filename = f"{msg.message_id}_{msg.file_hash[:12]}{ext}"
    else:
        filename = f"{msg.message_id}{ext}"

    return data_dir / "media" / type_dir / month_dir / filename


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------

def download_all_media(
    db_path: Path,
    data_dir: Path,
    *,
    media_types: list[str] | None = None,
    chat_jid: str | None = None,
    skip_existing: bool = True,
    dry_run: bool = False,
) -> MediaResult:
    """Download and decrypt all media from msgstore.db."""
    conn = open_db(db_path)

    if media_types:
        type_filter = [
            k for k, v in MESSAGE_TYPE_MAP.items() if v in media_types
        ]
    else:
        type_filter = list(MESSAGE_TYPE_MAP.keys())

    msgs = get_media_messages(
        conn, chat_jid=chat_jid, media_types=type_filter,
    )
    conn.close()

    result = MediaResult(
        total=len(msgs), downloaded=0, decrypted=0,
        skipped=0, failed=0, errors=[],
    )

    for i, msg in enumerate(msgs):
        media_type = MESSAGE_TYPE_MAP.get(msg.message_type)
        if not media_type:
            result.failed += 1
            result.errors.append(
                f"msg {msg.message_id}: unknown type {msg.message_type}"
            )
            continue

        dest = media_dest_path(data_dir, msg)

        if skip_existing and dest.exists():
            result.skipped += 1
            continue

        url = build_media_url(msg.direct_path, msg.message_url)
        if not url:
            result.failed += 1
            result.errors.append(f"msg {msg.message_id}: no URL")
            continue

        if not msg.media_key:
            result.failed += 1
            result.errors.append(f"msg {msg.message_id}: no media_key")
            continue

        if dry_run:
            log.info(
                "[dry-run] %s -> %s (%s)",
                msg.message_id, dest.name, msg.mime_type,
            )
            result.downloaded += 1
            continue

        enc_path = dest.with_suffix(dest.suffix + ".enc")
        try:
            _download_encrypted(url, enc_path)
            result.downloaded += 1

            plaintext = decrypt_media(
                enc_path.read_bytes(), msg.media_key, media_type,
            )
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(plaintext)
            result.decrypted += 1
            enc_path.unlink()

        except requests.HTTPError as e:
            result.failed += 1
            status = e.response.status_code if e.response else "?"
            result.errors.append(
                f"msg {msg.message_id}: HTTP {status}"
            )
            if enc_path.exists():
                enc_path.unlink()
        except MediaDecryptError as e:
            result.failed += 1
            result.errors.append(
                f"msg {msg.message_id}: decrypt: {e}"
            )
            if enc_path.exists():
                enc_path.unlink()
        except requests.RequestException as e:
            result.failed += 1
            result.errors.append(f"msg {msg.message_id}: {e}")
            if enc_path.exists():
                enc_path.unlink()

        if (i + 1) % 100 == 0:
            log.info(
                "progress: %d/%d (ok=%d, fail=%d, skip=%d)",
                i + 1, result.total, result.decrypted,
                result.failed, result.skipped,
            )

    return result
