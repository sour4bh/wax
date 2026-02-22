import os
from dataclasses import dataclass
from pathlib import Path

WAX_DIR = Path.home() / ".wax"


@dataclass(frozen=True)
class Config:
    gmail: str
    oauth_token: str
    hex_key: str
    android_id: str
    data_dir: Path = WAX_DIR


def load_config() -> Config:
    """Load config from env vars. Fails fast on missing required values."""
    gmail = os.environ.get("WAX_GMAIL")
    if not gmail:
        raise ValueError("WAX_GMAIL is required")

    oauth_token = os.environ.get("WAX_OAUTH_TOKEN")
    if not oauth_token:
        raise ValueError("WAX_OAUTH_TOKEN is required")

    hex_key = os.environ.get("WAX_HEX_KEY")
    if not hex_key:
        raise ValueError("WAX_HEX_KEY is required")

    clean_key = hex_key.replace(" ", "")
    if len(clean_key) != 64:
        raise ValueError(f"WAX_HEX_KEY must be 64 hex chars, got {len(clean_key)}")

    android_id = os.environ.get("WAX_ANDROID_ID")
    if not android_id:
        raise ValueError("WAX_ANDROID_ID is required")

    data_dir = Path(os.environ.get("WAX_DATA_DIR", str(WAX_DIR)))

    return Config(
        gmail=gmail,
        oauth_token=oauth_token,
        hex_key=clean_key,
        android_id=android_id,
        data_dir=data_dir,
    )
