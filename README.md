# Blink Downloader

Unofficial Python CLI to archive videos from your own Blink account.

## Important

- This project is unofficial and is not affiliated with, endorsed by, or sponsored by Blink or Amazon.
- Use it only for accounts and recordings you are authorized to access.
- Review Blink terms and any local privacy or recording laws before using it.
- Do not commit downloads, session files, tokens, or local archive databases to source control.
- If you want a commercial or formally supported integration, use the official Blink data portability or onboarding path instead of this tool.

## What it does

Built on top of `blinkpy`, with extra archive-focused behavior:

- interactive login and 2FA
- saved session state without storing your password in plaintext
- SQLite-based resume and dedupe
- incremental sync with overlap to reduce missed clips
- verification of archived files on disk

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
```

## Commands

```bash
.venv/bin/blink-archive login
.venv/bin/blink-archive cameras
.venv/bin/blink-archive sync --dest ./downloads --full-history
.venv/bin/blink-archive verify --dest ./downloads
.venv/bin/blink-archive logout
```

## Typical first run

```bash
.venv/bin/blink-archive sync --dest ./downloads --full-history
```

The tool will prompt for:

- Blink username/email
- Blink password
- 2FA code, if Blink requires one

## Local data

- Session state is stored at `~/.local/state/blink-downloader/session.json`.
- The archive database is stored at `~/.local/state/blink-downloader/archive.sqlite`.
- Existing files are skipped automatically.
- Incremental sync overlaps the stored watermark by 48 hours and dedupes locally.
- The tool never deletes anything from Blink.

