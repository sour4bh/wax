# wax — WhatsApp Ingestion Research

Project: **wax** (standalone, Python + PostgreSQL, ingest-only, 64-key hex auth route)

Extracted from OpenClaw's WhatsApp Web integration (Baileys-based). This research folder contains the full reference implementation and documentation for building wax's ingestion layer.

## Decisions

| Decision | Choice |
|---|---|
| Project name | wax |
| Language | Python |
| Storage | PostgreSQL |
| Auth method | 64-digit hex pairing code (no QR, no Baileys) |
| Direction | Ingest-only |
| Scope | Standalone (not OpenClaw) |

## File Map

### Documentation

- `docs/whatsapp.md` — Full WhatsApp channel documentation (config, auth, inbound/outbound, groups, media, troubleshooting)
- `docs/memory-research.md` — Offline memory architecture research with WhatsApp-specific examples

### Core Source (reference implementation)

**Web Session & Auth**
- `src/web/session.ts` — Baileys socket creation, multi-file auth state, creds backup/restore
- `src/web/auth-store.ts` — Credential storage, backup, logout, self-ID reading
- `src/web/accounts.ts` — Multi-account resolution, auth directory management
- `src/web/login.ts` — CLI login flow (QR-based)
- `src/web/login-qr.ts` — QR login with active login state management

**Inbound Pipeline**
- `src/web/inbound/monitor.ts` — Main inbox monitor: messages.upsert → dedupe → access control → extract → media → debounce → onMessage
- `src/web/inbound/extract.ts` — Text extraction (conversation, extended, captions), media placeholders, reply context, mentions, location, vCard contacts
- `src/web/inbound/types.ts` — WebInboundMessage type definition (the normalized message shape)
- `src/web/inbound/access-control.ts` — DM/group policy enforcement, pairing gate, self-chat mode
- `src/web/inbound/dedupe.ts` — 20-min TTL deduplication cache (max 5000 entries)
- `src/web/inbound/media.ts` — Inbound media download via Baileys (image, video, audio, document, sticker)
- `src/web/inbound/send-api.ts` — Send API (text, media, polls, reactions, composing indicators)

**Outbound**
- `src/web/outbound.ts` — Outbound message sending (text + media), markdown table conversion, audio codec rewrite
- `src/web/media.ts` — Media loading (HTTP + local paths)
- `src/web/vcard.ts` — vCard parser

**Channel Plugins**
- `src/channels/normalize-whatsapp.ts` — Target normalization (E.164 / group JID)
- `src/channels/outbound-whatsapp.ts` — Outbound adapter (chunking, target resolution, send)
- `src/channels/whatsapp-heartbeat.ts` — Heartbeat recipient resolution
- `src/channels/onboarding-whatsapp.ts` — Setup/onboarding wizard
- `src/channels/status-issues-whatsapp.ts` — Status and error diagnostics
- `src/channels/whatsapp-login-tool.ts` — Agent tool for WhatsApp login

**Normalization & Actions**
- `src/whatsapp/normalize.ts` — JID parsing (user JID, LID, group JID), E.164 normalization
- `src/whatsapp/whatsapp-actions.ts` — Agent tool actions (reactions)

**Config & Types**
- `src/config/types.whatsapp.ts` — Full TypeScript type definitions for WhatsApp config
- `src/config/zod-schema.providers-whatsapp.ts` — Zod validation schema

**Device Identity**
- `src/infra/device-identity.ts` — Ed25519 device identity (key generation, signing, verification)

**Extension**
- `src/extensions/whatsapp/` — WhatsApp as a standalone OpenClaw plugin (channel registration, runtime)

## Key Patterns for wax

### Message Flow (ingest pipeline)
```
WhatsApp Web (phone) → Baileys WebSocket → messages.upsert event
  → dedupe (20-min TTL, key: accountId:remoteJid:messageId)
  → access control (DM/group policy)
  → text extraction (conversation / extended / caption / vCard / location)
  → media download (image/video/audio/document/sticker, 50MB cap)
  → reply context extraction (stanzaId, quoted body, sender E.164)
  → mention extraction (contextInfo.mentionedJid)
  → debounce (optional, batches rapid messages from same sender)
  → onMessage callback → store to PostgreSQL
```

### Normalized Message Shape (WebInboundMessage)
```
id, from, conversationId, to, accountId, body, pushName, timestamp,
chatType (direct|group), chatId, senderJid, senderE164, senderName,
replyToId, replyToBody, replyToSender, replyToSenderE164,
groupSubject, groupParticipants, mentionedJids,
selfJid, selfE164, location, mediaPath, mediaType
```

### JID Formats
- User: `<number>:<device>@s.whatsapp.net` (e.g. `41796666864:0@s.whatsapp.net`)
- LID: `<id>@lid`
- Group: `<id>-<timestamp>@g.us` (e.g. `123456789-987654321@g.us`)
- Status: `status@broadcast` (filtered out)

### Auth Storage
- Creds: `~/.openclaw/credentials/whatsapp/<accountId>/creds.json`
- Backup: `creds.json.bak` (auto-restored on corruption)
- Multi-account: separate authDir per account

### 64-Key Hex Route (wax approach)
No Baileys dependency. Direct WhatsApp Web protocol using the 64-digit hex noise key for pairing. This removes the Node.js requirement entirely, enabling a pure Python implementation.
