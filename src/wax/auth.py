import logging
from pathlib import Path

import gpsoauth

log = logging.getLogger("wax.auth")

WA_PACKAGE = "com.whatsapp"
WA_CLIENT_SIG = "38a0f7d505fe18fec64fbf343ecaaaf310dbd799"
DRIVE_SCOPE = "oauth2:https://www.googleapis.com/auth/drive.appdata"


class AuthError(Exception):
    pass


def get_master_token(
    gmail: str, oauth_token: str, android_id: str, cache_path: Path | None = None
) -> str:
    """Get master token via gpsoauth exchange_token (browser oauth_token flow)."""
    if cache_path and cache_path.exists():
        token = cache_path.read_text().strip()
        if token:
            log.info("using cached master token")
            return token

    log.info("exchanging oauth_token for master token")
    resp = gpsoauth.exchange_token(
        email=gmail,
        token=oauth_token,
        android_id=android_id,
    )
    token = resp.get("Token")
    if not token:
        raise AuthError(f"token exchange failed: {resp.get('Error', resp)}")

    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(token)
        log.info("master token cached to %s", cache_path)

    return token


def get_drive_token(master_token: str, android_id: str) -> str:
    """Get WhatsApp-scoped Drive token via direct auth request.

    Bypasses perform_oauth() which is broken for third-party app sigs.
    Uses Token field (not EncryptedPasswd) and omits Email — the pattern
    that giacomoferretti/whatsapp-backup-downloader-decryptor uses.
    """
    data = {
        "accountType": "HOSTED_OR_GOOGLE",
        "has_permission": 1,
        "Token": master_token,
        "service": DRIVE_SCOPE,
        "source": "android",
        "androidId": android_id,
        "app": WA_PACKAGE,
        "client_sig": WA_CLIENT_SIG,
        "device_country": "us",
        "operatorCountry": "us",
        "lang": "en",
        "sdk_version": 17,
        "google_play_services_version": 240913000,
    }
    resp = gpsoauth._perform_auth_request(data, None)
    token = resp.get("Auth")
    if not token:
        raise AuthError(f"drive token exchange failed: {resp.get('Error', resp)}")
    return token
