# wax

> WhatsApp backup pipeline. Download, decrypt, search, and analyze your own messages.

```bash
wax sync          # download + decrypt latest backup
wax query "..."   # hybrid search over all messages
wax stats         # analytics: heatmaps, response times, top chats
wax media         # download and decrypt attached media
```

Supports Android (Google Drive crypt15 backups) and iOS (ChatStorage.sqlite). Everything stored locally in `~/.wax/`.

---

## What it does

1. **Downloads** your WhatsApp backup from Google Drive (Android) or reads a local export (iOS)
2. **Decrypts** it — full crypt15 pipeline: protobuf header → HKDF key derivation → AES-256-GCM
3. **Indexes** messages for hybrid search — multi-model embeddings + BM25 + RRF fusion + reranking
4. **Queries** your chat history with natural language and returns generated answers
5. **Analyzes** usage with SQL-backed stats: activity heatmaps, response times, emoji, media counts
6. **Downloads media** from WhatsApp CDN with per-file HKDF+AES-256-CBC decryption

---

## Installation

```bash
git clone https://github.com/sour4bh/wax
cd wax
uv sync
```

Copy `.env.example` to `.env` and fill in your credentials (see [Configuration](#configuration)).

> **Search dependency:** `wax query` uses `ragrep`, a hybrid RAG search package that isn't published yet, so `uv sync` doesn't install it. Everything else (sync, decrypt, stats, media, contacts) works without it, and `wax query` says so if it's missing. Don't `pip install ragrep`: the package of that name on PyPI is an unrelated project.

---

## Usage

### Sync (Android)

```bash
uv run --env-file .env wax sync
```

Downloads the latest backup from Google Drive and decrypts it to `~/.wax/msgstore.db`.

First run: provide `WAX_OAUTH_TOKEN` (single-use cookie from Google's embedded auth flow). After that, the master token is cached at `~/.wax/master_token` and reused indefinitely.

### Sync (iOS)

```bash
uv run --env-file .env wax sync --platform ios --db /path/to/ChatStorage.sqlite
```

Reads the iOS backup file directly — no download needed.

### Decrypt a local file

```bash
uv run --env-file .env wax decrypt backup.db.crypt15
```

### Search

```bash
wax query "plans for the trip to Tokyo"
wax query "when did we discuss the contract?" --scores   # show retrieval scores
wax query "term" --no-generate                           # retrieval only, no LLM answer
wax query "term" --reindex                               # rebuild search index first
wax query "term" --reindex --batch                       # rebuild using provider Batch APIs
```

Search uses overlapping multi-scale windows (1h / 8h / 24h) so conversational context is preserved. Three embedding models run in parallel for diverse retrieval, then fused with BM25 via RRF, reranked with Voyage, and deduplicated by content overlap.

### Stats

```bash
wax stats                             # summary + top chats
wax stats --all -c "Family Group"    # all analytics for one chat
wax stats --heatmap                  # 7×24 activity heatmap
wax stats --heatmap --json           # machine-readable output
```

Available modes: `summary`, `top_chats`, `heatmap`, `response_times`, `emoji`, `media`, `starters`, `lengths`

### Contacts

```bash
wax contacts list
wax contacts set +1234567890@s.whatsapp.net "Alice"
wax contacts import contacts.csv     # bulk import (jid,name CSV)
```

Contacts auto-resolve from wa.db (Android), iOS push names, and a Google Contacts refresh script. Manual overrides are preserved across syncs.

### Media

```bash
wax media --dry-run                        # preview what would be downloaded
wax media --type image video               # specific types only
wax media -c "Family Group"               # one chat only
```

Media files are saved to `~/.wax/media/<type>/<YYYY-MM>/`. Each file is decrypted individually with a per-file key derived via HKDF from the `media_key` in the database.

---

## Configuration

```bash
# Required for Android
WAX_HEX_KEY=<64-digit hex key from WhatsApp E2E backup settings>
WAX_GMAIL=you@gmail.com
WAX_OAUTH_TOKEN=<oauth_token cookie — single use, first auth only>
WAX_ANDROID_ID=<16-char hex Android device ID>

# Required for iOS
WAX_PLATFORM=ios
WAX_IOS_DB_PATH=/path/to/ChatStorage.sqlite   # optional, auto-detected otherwise

# For search (at least one embedding provider required)
VOYAGE_API_KEY=...      # for query + reranking (recommended)
OPENAI_API_KEY=...
GEMINI_API_KEY=...
```

Full reference in [AGENTS.md](AGENTS.md#config-env-vars).

---

## Architecture

```
src/wax/
├── auth.py       gpsoauth OAuth → master token, Backup Transport auth
├── drive.py      Google Backup Transport API: list + download backups
├── crypto.py     crypt15: protobuf header, HKDF, AES-256-GCM, zlib
├── db.py         WhatsApp SQLite reader (Android schema)
├── db_ios.py     iOS compatibility: TEMP VIEWs mapping ChatStorage → Android schema
├── contacts.py   JID → name resolver (wa.db + iOS push names + overrides)
├── stats.py      SQL-only chat analytics
├── media.py      CDN download + per-file HKDF/AES-256-CBC decrypt
├── search.py     ragrep bridge: chunk → embed → index → query
├── pipeline.py   orchestration: platform dispatch → sync → write db
└── cli.py        entry point (sync / decrypt / query / stats / contacts / media)
```

### Android decrypt pipeline

```
oauth_token cookie
  → gpsoauth.exchange_token()        master token (cached at ~/.wax/master_token)
  → Backup Transport API             download msgstore.db.crypt15
  → parse protobuf header            extract IV (c15_iv.IV field)
  → HKDF-SHA256 key derivation       HMAC-SHA256(zeros, raw_key) → HMAC-SHA256(prk, "backup encryption\x01")
  → AES-256-GCM decrypt
  → zlib decompress
  → msgstore.db
```

### iOS compatibility

`db_ios.py` creates TEMP VIEWs on the iOS Core Data schema (`ZWAMESSAGE`, `ZWACHATSESSION`, etc.) that expose Android-compatible table names. The rest of the codebase sees one interface. Timestamps are converted from Apple epoch (2001-01-01) to Unix milliseconds in the view definitions.

### Search

Messages are grouped into overlapping multi-scale windows (1h, 8h, 24h gap thresholds). The same message can appear in multiple windows at different granularities — RRF boosts results that rank well across scales. Three embedding models run in parallel with a content-hash cache so re-indexing skips already-embedded content.

Query pipeline: multi-model dense retrieval + BM25 → RRF fusion → Voyage reranking → Jaccard dedup → LLM answer generation.

---

## Nightly automation

`wax-nightly.sh` runs the full pipeline unattended:

```
sync → contacts refresh (Google Contacts) → media download
```

Set up a cron job to run it on a schedule. Logs append to `~/.wax/nightly.log`.

---

## Development

```bash
uv sync --group dev
uv run pytest -v
uv run ruff check src/ tests/
```
