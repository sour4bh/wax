"""Refresh contacts.json from Google Contacts + msgstore group subjects."""
import json
import logging
import os
import re
import sqlite3
import subprocess
from pathlib import Path

log = logging.getLogger("wax")

DATA_DIR = Path(os.environ.get("WAX_DATA_DIR", str(Path.home() / ".wax")))
DB_PATH = DATA_DIR / "msgstore.db"
CONTACTS_PATH = DATA_DIR / "contacts.json"


def normalize_phone(phone: str) -> str:
    return re.sub(r"[^0-9]", "", phone)


def load_google_contacts(raw_json: str) -> dict[str, str]:
    """Parse gog contacts JSON into phone->name map."""
    data = json.loads(raw_json)
    contacts = data["contacts"] if "contacts" in data else data
    phone_map: dict[str, str] = {}
    for c in contacts:
        if "phone" not in c or "name" not in c:
            continue
        digits = normalize_phone(c["phone"])
        if len(digits) < 7:
            continue
        phone_map[digits] = c["name"]
        if digits.startswith("91") and len(digits) > 10:
            phone_map[digits[2:]] = c["name"]
    return phone_map


def match_jids(phone_map: dict[str, str], jids: set[str]) -> dict[str, str]:
    """Match phone numbers to WhatsApp JIDs."""
    matched: dict[str, str] = {}
    for jid in sorted(jids):
        number = jid.split("@")[0]
        if number in phone_map:
            matched[jid] = phone_map[number]
        elif number.startswith("91") and number[2:] in phone_map:
            matched[jid] = phone_map[number[2:]]
    return matched


def add_group_subjects(conn: sqlite3.Connection, contacts: dict[str, str]) -> int:
    """Add group chat subjects to contacts map."""
    groups = conn.execute(
        "SELECT j.raw_string, c.subject FROM chat c"
        " JOIN jid j ON c.jid_row_id = j._id"
        " WHERE c.subject IS NOT NULL AND c.subject != ''"
    ).fetchall()
    added = 0
    for jid, subject in groups:
        if jid not in contacts:
            contacts[jid] = subject
            added += 1
    return added


def refresh() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if not DB_PATH.exists():
        log.warning("msgstore.db not found, skipping contact refresh")
        return

    # Export Google contacts via gog CLI
    keyring_pw = os.environ.get("GOG_KEYRING_PASSWORD", "")
    gmail = os.environ.get("WAX_GMAIL", "")
    if not keyring_pw or not gmail:
        log.warning("GOG_KEYRING_PASSWORD and WAX_GMAIL required for contact refresh")
        return

    env = {**os.environ, "GOG_KEYRING_PASSWORD": keyring_pw}
    result = subprocess.run(
        ["gog", "contacts", "list", "-a", gmail, "--json", "--max", "2000"],
        capture_output=True, text=True, env=env,
    )
    if result.returncode != 0:
        log.warning("gog contacts list failed: %s", result.stderr.strip())
        return

    phone_map = load_google_contacts(result.stdout)
    log.info("loaded %d phone numbers from Google Contacts", len(phone_map))

    # Match to WhatsApp JIDs
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    jids = {r[0] for r in conn.execute(
        "SELECT raw_string FROM jid WHERE raw_string LIKE '%@s.whatsapp.net'"
    ).fetchall()}

    matched = match_jids(phone_map, jids)
    log.info("matched %d JIDs from Google Contacts", len(matched))

    # Add group subjects
    groups_added = add_group_subjects(conn, matched)
    conn.close()
    log.info("added %d group subjects", groups_added)

    # Merge: auto-matched entries get refreshed, manual-only entries preserved
    existing: dict[str, str] = {}
    if CONTACTS_PATH.exists():
        with open(CONTACTS_PATH) as f:
            existing = json.load(f)

    auto_jids = set(matched.keys())
    manual = {k: v for k, v in existing.items() if k not in auto_jids}
    merged = {**matched, **manual}

    with open(CONTACTS_PATH, "w") as f:
        json.dump(merged, f, indent=2, ensure_ascii=False)
    log.info("wrote %d contacts (%d auto + %d manual)", len(merged), len(matched), len(manual))


if __name__ == "__main__":
    refresh()
