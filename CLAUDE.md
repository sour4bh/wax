# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**wax** is a WhatsApp backup ingestion pipeline. Python + PostgreSQL, standalone.

Pipeline: Google auth (gpsoauth) → Google Drive appDataFolder → download crypt15 backup → AES-256-GCM decrypt → msgstore.db SQLite.

## Commands

```bash
uv sync                          # install deps
uv run pytest -v                 # run all tests
uv run pytest tests/test_crypto.py -v  # run single test file
uv run ruff check src/ tests/    # lint
uv run ruff check --fix src/     # auto-fix lint issues
uv run wax sync                  # run full pipeline (requires env vars)
```

## Config (env vars)

| Variable | Required | Description |
|---|---|---|
| `WAX_GMAIL` | yes | Google account email |
| `WAX_OAUTH_TOKEN` | yes | oauth_token cookie from accounts.google.com/EmbeddedSetup |
| `WAX_HEX_KEY` | yes | 64-digit hex key from WhatsApp E2E backup |
| `WAX_ANDROID_ID` | yes | 16-char hex Android device ID |
| `WAX_DATA_DIR` | no | Override default `~/.wax` |

## Architecture

```
src/wax/
  config.py     — env var loading, Config dataclass, boundary validation
  auth.py       — gpsoauth master login + Drive token exchange, master token cache
  drive.py      — Drive v3 API: list appDataFolder, download crypt15 backup
  crypto.py     — crypt15 header parsing, AES-256-GCM decrypt, zlib decompress
  db.py         — msgstore.db SQLite reader: messages, chats, jids
  pipeline.py   — orchestration: auth → download → decrypt → write db
  cli.py        — argparse entry point (wax sync)
```

### Pipeline Flow

```
oauth_token cookie → gpsoauth master login → master token
  → exchange for WhatsApp-scoped Drive token
  → Drive v3 list appDataFolder (msgstore*.crypt15)
  → download latest backup
  → parse crypt15 header (IV, ciphertext, GCM tag)
  → 64-hex-key → 32 bytes → AES-256-GCM decrypt
  → zlib decompress → msgstore.db (SQLite)
```

### Crypt15 Format

```
[magic string + \x00] [version 0x0F] [32B server salt] [16B google ID]
[16B IV] [4B ciphertext length BE] [ciphertext] [16B GCM tag]
```

## Reference Docs

- `research/INDEX.md` — original project file map and key patterns
- `research/docs/whatsapp.md` — full WhatsApp integration docs (config, auth, inbound/outbound, troubleshooting)
- `research/docs/memory-research.md` — offline memory architecture research

## WhatsApp Protocol Notes

### JID Formats
- User: `<number>:<device>@s.whatsapp.net`
- LID: `<id>@lid`
- Group: `<id>-<timestamp>@g.us`
- Status: `status@broadcast` (filtered out)

### Auth Constants
- WhatsApp package: `com.whatsapp`
- Client signature: `38a0f7d505fe18fec64fbf343ecaaaf310dbd799` (APK signing cert SHA1)
- Drive scope: `oauth2:https://www.googleapis.com/auth/drive.appdata`
