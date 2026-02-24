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

    # 2. Download latest backup (msgstore + wa.db if present)
    log.info("fetching latest backup from Google Drive")
    backup_files = drive.fetch_backup_files(drive_token, backup_dir)

    # 3. Decrypt msgstore
    log.info("decrypting %s", backup_files.msgstore.name)
    backup_data = backup_files.msgstore.read_bytes()
    db_bytes = crypto.decrypt_backup(backup_data, config.hex_key)

    out_path = config.data_dir / "msgstore.db"
    out_path.write_bytes(db_bytes)
    log.info("decrypted database at %s (%d bytes)", out_path, len(db_bytes))

    # 4. Decrypt wa.db (best-effort — contacts are supplementary)
    if backup_files.wa_db:
        try:
            log.info("decrypting %s", backup_files.wa_db.name)
            wa_data = backup_files.wa_db.read_bytes()
            wa_bytes = crypto.decrypt_backup(wa_data, config.hex_key)
            wa_out = config.data_dir / "wa.db"
            wa_out.write_bytes(wa_bytes)
            log.info("decrypted wa.db at %s (%d bytes)", wa_out, len(wa_bytes))
        except crypto.DecryptError:
            log.warning("failed to decrypt wa.db — contacts will not be available")

    return out_path
