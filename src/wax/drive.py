import logging
from dataclasses import dataclass
from pathlib import Path

import requests

log = logging.getLogger("wax.drive")


@dataclass
class BackupFiles:
    """Paths to downloaded backup files."""

    msgstore: Path
    wa_db: Path | None = None

BACKUP_API = "https://backup.googleapis.com/v1"
USER_AGENT = "WhatsApp/2.24.6.77 A"


def list_backups(token: str) -> list[dict]:
    """List WhatsApp backups via Google Backup Transport API."""
    resp = requests.get(
        f"{BACKUP_API}/clients/wa/backups",
        headers=_headers(token),
    )
    resp.raise_for_status()
    backups = resp.json().get("backups", [])
    log.info("found %d backups", len(backups))
    for b in backups:
        log.debug("  %s", b.get("name", b))
    return backups


def list_files(token: str, backup_name: str) -> list[dict]:
    """List files in a specific backup. Handles pagination."""
    all_files: list[dict] = []
    page_token = None

    while True:
        params: dict[str, str] = {}
        if page_token:
            params["pageToken"] = page_token

        resp = requests.get(
            f"{BACKUP_API}/{backup_name}/files",
            headers=_headers(token),
            params=params,
        )
        resp.raise_for_status()
        data = resp.json()
        files = data.get("files", [])
        all_files.extend(files)

        page_token = data.get("nextPageToken")
        if not page_token:
            break

    log.info("found %d files in %s", len(all_files), backup_name)
    return all_files


def download_file(
    token: str, file_name: str, dest: Path, chunk_size: int = 1024 * 1024
) -> Path:
    """Download a backup file from Backup Transport API."""
    resp = requests.get(
        f"{BACKUP_API}/{file_name}",
        headers=_headers(token),
        params={"alt": "media"},
        stream=True,
    )
    resp.raise_for_status()

    dest.parent.mkdir(parents=True, exist_ok=True)
    total = int(resp.headers.get("content-length", 0))
    downloaded = 0

    with open(dest, "wb") as f:
        for chunk in resp.iter_content(chunk_size=chunk_size):
            f.write(chunk)
            downloaded += len(chunk)
            if total:
                pct = 100 * downloaded // total
                log.info("download %d/%d bytes (%d%%)", downloaded, total, pct)

    log.info("saved %s (%d bytes)", dest, downloaded)
    return dest


def _find_msgstore(files: list[dict]) -> dict | None:
    """Find the main (non-incremental) msgstore file in a backup file list."""
    db_files = [
        f for f in files
        if "msgstore.db.crypt" in f.get("name", "").lower()
        and "increment" not in f.get("name", "").lower()
    ]
    if not db_files:
        db_files = [f for f in files if "msgstore" in f.get("name", "").lower()]
    return db_files[0] if db_files else None


def _find_wa_db(files: list[dict]) -> dict | None:
    """Find wa.db.crypt15 in a backup file list."""
    wa_files = [
        f for f in files
        if "wa.db.crypt" in f.get("name", "").lower()
        and "increment" not in f.get("name", "").lower()
    ]
    return wa_files[0] if wa_files else None


def fetch_latest_backup(token: str, out_dir: Path) -> Path:
    """Download the most recent msgstore backup. Returns local file path."""
    result = fetch_backup_files(token, out_dir)
    return result.msgstore


def fetch_backup_files(token: str, out_dir: Path) -> BackupFiles:
    """Download msgstore and wa.db (if present) from the most recent backup."""
    backups = list_backups(token)
    if not backups:
        raise FileNotFoundError("no WhatsApp backups found on Google Drive")

    backup = backups[0]
    backup_name = backup["name"]
    log.info("using backup: %s", backup_name)

    files = list_files(token, backup_name)

    # Download msgstore
    msgstore_file = _find_msgstore(files)
    if not msgstore_file:
        raise FileNotFoundError(f"no msgstore file found in backup {backup_name}")
    log.info("downloading %s", msgstore_file["name"])
    msgstore_path = download_file(
        token, msgstore_file["name"], out_dir / Path(msgstore_file["name"]).name
    )

    # Download wa.db (optional)
    wa_db_path = None
    wa_db_file = _find_wa_db(files)
    if wa_db_file:
        log.info("downloading %s", wa_db_file["name"])
        wa_db_path = download_file(
            token, wa_db_file["name"], out_dir / Path(wa_db_file["name"]).name
        )
    else:
        log.info("no wa.db found in backup")

    return BackupFiles(msgstore=msgstore_path, wa_db=wa_db_path)


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "User-Agent": USER_AGENT,
    }
