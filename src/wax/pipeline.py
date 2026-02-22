import logging
from pathlib import Path

from wax import auth, crypto, drive
from wax.config import Config

log = logging.getLogger("wax.pipeline")


class PipelineError(Exception):
    pass


def run(config: Config) -> Path:
    """Full pipeline: auth → download → decrypt → return decrypted db path."""
    config.data_dir.mkdir(parents=True, exist_ok=True)
    backup_dir = config.data_dir / "backups"
    cache_path = config.data_dir / "master_token"

    # 1. Authenticate
    log.info("authenticating as %s", config.gmail)
    master_token = auth.get_master_token(
        config.gmail, config.oauth_token, config.android_id, cache_path=cache_path
    )
    drive_token = auth.get_drive_token(master_token, config.android_id)

    # 2. Download latest backup
    log.info("fetching latest backup from Google Drive")
    backup_path = drive.fetch_latest_backup(drive_token, backup_dir)

    # 3. Decrypt
    log.info("decrypting %s", backup_path.name)
    backup_data = backup_path.read_bytes()
    db_bytes = crypto.decrypt_backup(backup_data, config.hex_key)

    # 4. Write decrypted db
    out_path = config.data_dir / "msgstore.db"
    out_path.write_bytes(db_bytes)
    log.info("decrypted database at %s (%d bytes)", out_path, len(db_bytes))

    return out_path
