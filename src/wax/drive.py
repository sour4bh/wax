import logging
from pathlib import Path

import requests

log = logging.getLogger("wax.drive")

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


def fetch_latest_backup(token: str, out_dir: Path) -> Path:
    """Download the most recent msgstore backup. Returns local file path."""
    backups = list_backups(token)
    if not backups:
        raise FileNotFoundError("no WhatsApp backups found on Google Drive")

    # Use the first (most recent) backup
    backup = backups[0]
    backup_name = backup["name"]
    log.info("using backup: %s", backup_name)

    files = list_files(token, backup_name)

    # Find the main (non-incremental) database file
    db_files = [
        f for f in files
        if "msgstore.db.crypt" in f.get("name", "").lower()
        and "increment" not in f.get("name", "").lower()
    ]
    if not db_files:
        db_files = [f for f in files if "msgstore" in f.get("name", "").lower()]
    if not db_files:
        raise FileNotFoundError(f"no msgstore file found in backup {backup_name}")

    target = db_files[0]
    target_name = target["name"]
    log.info("downloading %s", target_name)

    # Use the full resource name for download
    dest = out_dir / Path(target_name).name
    return download_file(token, target_name, dest)


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "User-Agent": USER_AGENT,
    }
