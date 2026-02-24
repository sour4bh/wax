# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**wax** is a WhatsApp backup ingestion pipeline. Downloads encrypted backups from Google Drive, decrypts them, and produces a queryable SQLite database.

Pipeline: gpsoauth `exchange_token` → Google Backup Transport API → download crypt15 → protobuf header parse → HKDF key derivation → AES-256-GCM decrypt → zlib decompress → msgstore.db SQLite.

## Commands

```bash
uv sync                          # install deps
uv run pytest -v                 # run all tests
uv run pytest tests/test_crypto.py -v  # run single test file
uv run ruff check src/ tests/    # lint
uv run ruff check --fix src/     # auto-fix lint issues
uv run --env-file .env wax sync  # run full pipeline
uv run --env-file .env wax decrypt <file.crypt15>  # decrypt local file
uv run --env-file .env wax query "search term"     # hybrid search over messages
uv run --env-file .env wax query "term" --no-generate --scores  # retrieval only
uv run --env-file .env wax query "term" --reindex               # rebuild index (uses embed cache)
uv run --env-file .env wax query "term" --reindex --batch       # rebuild using provider Batch APIs
```

## Config (env vars)

| Variable | Required | Description |
|---|---|---|
| `WAX_GMAIL` | yes | Google account email |
| `WAX_OAUTH_TOKEN` | yes | oauth_token cookie from accounts.google.com/EmbeddedSetup (single-use) |
| `WAX_HEX_KEY` | yes | 64-digit hex key from WhatsApp E2E backup |
| `WAX_ANDROID_ID` | yes | 16-char hex Android device ID |
| `WAX_DATA_DIR` | no | Override default `~/.wax` |
| `VOYAGE_API_KEY` | for query | Voyage AI embedding + reranking |
| `OPENAI_API_KEY` | for query | OpenAI embedding |
| `GEMINI_API_KEY` | for query | Gemini embedding |

Master token is cached at `~/.wax/master_token` after first auth (long-lived, survives oauth_token expiry).

## Architecture

```
src/wax/
  config.py     — env var loading, Config frozen dataclass, boundary validation
  auth.py       — gpsoauth exchange_token → master token, _perform_auth_request → drive token
  drive.py      — Backup Transport API (backup.googleapis.com): list backups, list files, download
  crypto.py     — crypt15 protobuf header parsing, HKDF key derivation, AES-256-GCM decrypt
  db.py         — msgstore.db SQLite reader: messages, chats, jids
  pipeline.py   — orchestration: auth → download → decrypt → write db
  search.py     — ragrep bridge: export messages → chunk → embed → index → query
  cli.py        — argparse entry point (wax sync, wax decrypt, wax query)
```

### Pipeline Flow

```
oauth_token cookie → gpsoauth.exchange_token() → master token (cached)
  → gpsoauth._perform_auth_request() with Token field + WhatsApp client_sig
  → Backup Transport API: GET /clients/wa/backups → list files → download msgstore.db.crypt15
  → parse protobuf header (size byte, optional features flag, BackupPrefix proto → IV)
  → HKDF key derivation: HMAC-SHA256(zeros_32, raw_key) → HMAC-SHA256(prk, "backup encryption\x01")
  → AES-256-GCM decrypt (ciphertext | GCM tag | MD5 checksum)
  → zlib decompress → msgstore.db (SQLite)
```

### Auth Details

- `exchange_token()` converts the single-use oauth_token cookie into a long-lived master token (`aas_et/...`)
- `_perform_auth_request()` bypasses `perform_oauth()` (which returns ServiceDisabled for WhatsApp's client_sig). Uses `Token` field directly (not `EncryptedPasswd`), no `Email` field.
- `perform_master_login()` is broken since late 2024 (OpenSSL 3.x / DroidGuard issues) — do not use.

### Crypt15 Format

```
[1 byte protobuf size] [optional 0x01 features flag]
[N bytes BackupPrefix protobuf (contains IV in c15_iv.IV field)]
[ciphertext] [16B GCM authentication tag] [16B MD5 checksum]
```

For multifile/incremental backups, there is no trailing MD5 checksum — just `[ciphertext] [16B GCM tag]`. The code tries the standard format first, falls back to multifile.

### Backup Transport API

Base URL: `https://backup.googleapis.com/v1`
- `GET /clients/wa/backups` — list backups
- `GET /{backup_name}/files` — list files (paginated)
- `GET /{file_name}?alt=media` — download file

User-Agent: `WhatsApp/2.24.6.77 A`

### msgstore.db Schema (key tables)

- `message` — `_id`, `chat_row_id`, `from_me`, `timestamp`, `text_data`, `message_type`, `sender_jid_row_id`
- `chat` — `_id`, `jid_row_id`, `subject`
- `jid` — `_id`, `raw_string`

## WhatsApp Protocol Notes

### JID Formats
- User: `<number>@s.whatsapp.net`
- LID: `<id>@lid`
- Group: `<id>@g.us`
- Status: `status@broadcast` (filtered out)

### Auth Constants
- WhatsApp package: `com.whatsapp`
- Client signature: `38a0f7d505fe18fec64fbf343ecaaaf310dbd799` (APK signing cert SHA1)
- Drive scope: `oauth2:https://www.googleapis.com/auth/drive.appdata`

### Search (wax query)

Uses ragrep `Index` SDK (`from ragrep import Index, Document`) for hybrid RAG search.

**Document creation** (`search.py`):
- Messages grouped into multi-scale overlapping windows (1h/8h/24h gaps)
- Same messages appear at different granularities; RRF boosts cross-scale matches
- MIN_WINDOW_TOKENS=30 filters noise, MAX_WINDOW_MESSAGES=200 caps size
- SKIP_JIDS filters `status@broadcast` and bot JIDs

**Embedding** — 3 models for diversity:
- `voyage-4-large` (1024d), `text-embedding-3-small` (1536d), `gemini-embedding-001` (3072d)
- Per-model content-hash cache at `~/.wax/index/embed_cache.pkl` (avoids re-embedding)
- Sync path: adaptive throttling + checkpointing per model
- Batch path (`--batch`): `submit_batch()` all models in parallel → `collect_batch()` sequentially with incremental cache saves

**Query pipeline**: multi-model dense retrieval + BM25 + RRF fusion + Voyage reranking + content-overlap dedup
- After reranking, groups similar results by word-token Jaccard similarity (`dedup_threshold=0.5`)
- Overlapping multi-scale windows boost the representative's RRF score (consensus signal), then collapse
- Reranker fetches `top_k * 3` candidates to compensate for dedup reduction
- Config: `dedup_threshold` on ragrep `Index` constructor (0.0 = off); lives in `RetrievalConfig`

**Index**: stored at `~/.wax/index/`, auto-built on first query, `--reindex` rebuilds (preserves embed cache)

## Reference Docs

- `research/INDEX.md` — original project file map and key patterns
- `research/docs/whatsapp.md` — WhatsApp integration docs (config, auth, inbound/outbound)
- `research/docs/memory-research.md` — offline memory architecture research
