"""Contact name resolution from wa.db and user overrides."""

import json
import logging
import sqlite3
from pathlib import Path

log = logging.getLogger("wax.contacts")

CONTACTS_FILE = "contacts.json"


def load_from_wadb(wadb_path: Path) -> dict[str, str]:
    """Read wa_contacts table from decrypted wa.db. Returns {jid: display_name}."""
    if not wadb_path.exists() or wadb_path.stat().st_size == 0:
        return {}

    conn = sqlite3.connect(f"file:{wadb_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row

    try:
        rows = conn.execute(
            "SELECT jid, display_name, wa_name FROM wa_contacts"
        ).fetchall()
    except sqlite3.OperationalError:
        log.warning("wa_contacts table not found in %s", wadb_path)
        conn.close()
        return {}

    contacts: dict[str, str] = {}
    for r in rows:
        jid = r["jid"]
        if not jid:
            continue
        name = r["display_name"] or r["wa_name"]
        if not name or not name.strip():
            continue
        contacts[jid] = name.strip()

    conn.close()
    log.info("loaded %d contacts from wa.db", len(contacts))
    return contacts


def load_overrides(data_dir: Path) -> dict[str, str]:
    """Read user overrides from contacts.json."""
    path = data_dir / CONTACTS_FILE
    if not path.exists():
        return {}

    with open(path) as f:
        data = json.load(f)

    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object, got {type(data).__name__}")

    for k, v in data.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ValueError(f"{path}: all keys and values must be strings")

    return data


def save_overrides(data_dir: Path, overrides: dict[str, str]) -> None:
    """Write user overrides to contacts.json."""
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / CONTACTS_FILE
    with open(path, "w") as f:
        json.dump(overrides, f, indent=2, ensure_ascii=False)
    log.info("saved %d overrides to %s", len(overrides), path)


def build_resolver(data_dir: Path, wadb_path: Path | None = None) -> dict[str, str]:
    """Build merged JID -> display_name dict. Overrides win over wa.db."""
    contacts: dict[str, str] = {}
    if wadb_path:
        contacts.update(load_from_wadb(wadb_path))
    contacts.update(load_overrides(data_dir))
    return contacts


def resolve(jid: str, contacts: dict[str, str]) -> str:
    """Resolve a JID to display name. Falls back to stripped JID."""
    return contacts.get(jid, jid.split("@")[0])
