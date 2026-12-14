# Meeting Assistant

Records meeting audio from a browser tab (or an uploaded file), transcribes it in chunks with Gemini (free tier), then writes a summary, decisions and action items. It is a FastAPI app with a bundled web UI, and its API can be called from your own dashboard. Everything runs locally with `uvicorn`; Docker/Caddy files are included as an optional deployment path.

The app lives in `processor/`.

## How it works

```
Browser (dashboard tab)                 Server (uvicorn)
 getDisplayMedia: tab audio  ──20 min──► PUT /chunks/N ──► SQLite queue ──► worker
 + microphone (optional)                                      │ ffmpeg → mono 16 kHz mp3
 or upload a recording file ────────────► PUT /upload         │ silence check (skipped if empty)
                                                              │ Gemini: transcript per chunk
 UI: transcript appears live  ◄── SSE ◄───────────────────────┤ (fallback: captions → local Whisper)
 summary, action items        ◄───────────────────────────────┘ Gemini: summary at the end
```

- Chunks are processed as soon as they arrive, so a 2-hour meeting does not wait until it ends.
- The queue lives in SQLite: restarting the app does not lose work.
- Transcripts stay in the language that was spoken (nothing is translated). The summary follows the transcript language unless you set `SUMMARY_LANGUAGE`.
- Speaker labels look like "Speaker 1/2/..." (separated from the voices, so they can be wrong). Real names only exist when Meet captions are sent through `POST /api/meetings/{id}/captions`.

## Quick start (local)

Requirements: Python 3.12+ (the Docker image uses 3.12; the test suite also passes on 3.14) and `ffmpeg` on your `PATH` (`brew install ffmpeg`, `sudo apt install ffmpeg`).

```bash
cd services/meeting-assistant
cp .env.example .env               # then edit .env, see below
cd processor
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --env-file ../.env --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. The app refuses to start without a login, so in `.env` set `APP_PASSWORD` (or `AUTH_DISABLED=1` for a purely local setup).

**Try it without any key:** set `DRY_RUN=1` in `.env`. The transcript and summary are then sample data instead of AI output, which is enough to click through the whole flow and the UI. `127.0.0.1` counts as a secure context in browsers, so tab recording works without HTTPS.

**Get a free Gemini key:** open https://aistudio.google.com/apikey, create a key and put it in `.env` as `GEMINI_API_KEY`. Restart the app after changing `.env`.

Run the tests (offline, needs ffmpeg) from `processor/`:

```bash
pytest tests
```

Data (database, audio, Whisper models) is stored in `DATA_DIR`, which defaults to `./data` next to where you start the app. It is git-ignored.

## Configuration

Set these in `.env` (the complete list with comments is in `.env.example`).

| Variable | Purpose |
|---|---|
| `APP_PASSWORD` | Login for the web UI |
| `API_TOKEN` | Bearer token for your own dashboard or scripts |
| `AUTH_DISABLED` | `1` = no login (only for a local setup on 127.0.0.1) |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Transcription and summary (default model `gemini-3.5-flash`) |
| `GEMINI_FALLBACK_MODEL`, `GEMINI_TIMEOUT` | Automatic backup model (default `gemini-3.1-flash-lite`) and the time limit per call (default 240 s, an estimate for 20-minute chunks) |
| `SUMMARY_LANGUAGE` | Language of the summary, e.g. `English`. Empty = same language as the transcript. Transcripts are never translated |
| `CHUNK_MINUTES` | Chunk length (default 20; 25 is the safe maximum while `STALE_MINUTES=30`) |
| `WHISPER_FALLBACK`, `WHISPER_MODEL`, `WHISPER_THREADS`, `WHISPER_LANGUAGE` | Local backup when Gemini fails (needs `pip install -r requirements-whisper.txt`) |
| `WHISPER_CORRECTION`, `CORRECTION_PROVIDERS`, `LOCAL_LLM_MODEL` | Selective correction of Whisper output (text-only Gemini; a local LLM through Ollama is optional and not recommended) |
| `GLOSSARY_PROMPT_CHARS`, `WHISPER_PROMPT_CHARS` | Glossary budget in the Gemini prompt (default 6000) and the Whisper prompt (500) |
| `DELETE_AUDIO_AFTER_DONE` | Delete the audio once done, the transcript stays |
| `CORS_ORIGINS` | Dashboard origin, if it calls the API directly from the browser |
| `DRY_RUN` | Sample data instead of AI, for trying the flow |

## API

Every endpoint under `/api` accepts `Authorization: Bearer <API_TOKEN>` (or the UI login cookie).

| Endpoint | Purpose |
|---|---|
| `POST /api/meetings` `{title, source: "tab"\|"upload"\|"bot", glossary, org_id, summary_focus}` | Create a meeting. `org_id` is optional: it uses that organization's glossary |
| `GET /api/meetings?org_id=` (empty: all, `none`: without an organization) | List meetings |
| `GET/POST /api/orgs`, `PATCH/DELETE /api/orgs/{id}` | Organizations (labels; different organizations are not related) |
| `GET/POST /api/orgs/{id}/terms`, `PUT/DELETE .../terms/{tid}` | Glossary terms: `{term, aliases, kind, note, auto}`. The save response has `warnings` for risky aliases |
| `POST /api/orgs/{id}/terms/import` `{text, dry_run}`, `GET .../terms/export.csv` | Paste/CSV import (preview with `dry_run`) and export |
| `PUT /api/meetings/{id}/chunks/{n}` raw audio body, header `X-Start-Sec` | Send a recording chunk (idempotent) |
| `POST /api/meetings/{id}/finish` | Recording done, start the summary |
| `PUT /api/meetings/{id}/upload?filename=` file body | Upload a full recording |
| `POST /api/meetings/{id}/captions` `{captions:[{t,speaker,text}]}` | Meet captions from a bot/extension (real speaker names) |
| `GET /api/meetings`, `GET /api/meetings/{id}`, `GET .../utterances` | List, status, transcript |
| `GET .../export.pdf`, `.../export.md`, `.../export.txt` | Export. PDF: metadata, text with mis-heard words struck through and their corrections, bulleted summary |
| `POST .../retry`, `PATCH`, `DELETE` | Retry what failed, rename, delete |
| `POST .../resummarize` `{summary_focus}` | Save a new summary focus, then rebuild the summary from the transcript (1 Gemini request) |
| `PUT .../summary` | Save a manually edited summary (marked with `edited_at`) |
| `GET .../events` | SSE: an `update` event on every change |

Two ways to use it:

1. **Embed this UI** (iframe or link). Easiest; login uses `APP_PASSWORD`.
2. **Build your own UI.** The recorder logic is in `processor/static/app.js` (the `Rec` object) and can be copied. `EventSource` cannot send a Bearer header: from a cross-origin dashboard, poll `GET /api/meetings/{id}` every 2-3 seconds instead, or relay through your backend.

## Glossary per organization

The **Glossary** tab stores terms per organization. An organization is only a label: meetings and glossaries of different organizations are not related, and a meeting may have no organization. A term holds the correct spelling, aliases (common mishearings), a kind (name, term, abbreviation, product), a note, and an **auto** flag.

- **Gemini prompt:** the organization's terms plus the meeting's own "terms specific to this meeting" box go into the prompt, with their aliases. The budget is `GLOSSARY_PROMPT_CHARS` (6000); beyond it, terms with aliases go first.
- **Whisper prompt:** only about 500 characters, term names only, terms with aliases first.
- **Automatic replacement:** aliases flagged auto are replaced with the correct spelling without an LLM (whole words, case-insensitive, spaces and hyphens count as equal), before any LLM correction. The original text is kept and shown struck through in the PDF. It is off for new aliases: turn it on per alias and read the warning after saving (how many times the alias already appears in existing transcripts).
- **From the transcript:** select words in the transcript of a meeting that has an organization to add them as a term or alias.
- **Import:** paste a list `term | alias1, alias2 | kind | note | auto`, or a CSV exported earlier. The preview shows how many are new, merged and invalid.
- **Example data:** `processor/glossary/example.txt`. Load it with `python -m app.seed_glossary glossary/example.txt "Acme Corp"` from `processor/` (the database location follows `DATA_DIR`; safe to repeat) or paste it into the Import dialog.

## Summary focus and manual editing

Besides the general summary (topic, summary, key points, decisions, action items), each meeting can have a **summary focus**: free text (max 1500 characters) in the New meeting form, with the presets *General*, *Briefing / tutorial* (Q&A, bugs, workflows with example cases) and *Decisions and risks*. The model then fills `custom_sections`: titled sections with items made of a title, detail, example and time. The "do not invent" rule stays above the focus, and sections with no content in the transcript are not created.

The focus can be changed after the meeting is done (**Summary focus** button, regenerates the summary, 1 Gemini request). The old summary stays if generation fails. **Edit summary** opens a manual editor for all parts; the result is marked "Edited manually" and goes into the PDF and Markdown. Regenerating with AI overwrites a manual edit (the dialog warns you). The `meetings.summary_focus` column is added automatically to older databases.

## Limitations

- **Tab recording works in desktop Chrome/Edge only.** The meeting audio must come from a browser tab (Meet/Zoom web). The Zoom desktop app cannot be captured, and on macOS only tab audio can be shared.
- **You must be present** and keep the app tab open during the meeting. Wear headphones so the meeting audio is not recorded twice through the microphone.
- **No speaker names** with tab recording. Labels are separated automatically from the voices and can swap between chunks.
- If the tab/browser dies mid-chunk, at most the rest of that chunk (up to `CHUNK_MINUTES`) is lost. Chunks that were already sent are safe. An abandoned meeting is processed automatically after 30 minutes.
- Gemini free tier: quotas are small and can change, and Google may use free-tier data to improve its products, so check the current limits and terms in AI Studio. A free-tier model can allow only a few dozen requests per day; a model whose quota is used up is skipped automatically until it recovers and the app switches to `GEMINI_FALLBACK_MODEL`. A 2-hour meeting needs about 7 requests with 20-minute chunks. Model names change often (an old model can be rejected for new accounts with a 404): when the main model fails (503, timeout, quota, 404) the app uses the fallback model. If the quota is gone and Whisper is off, the chunk is marked failed and can be retried with the **Retry** button.
- No bot joins the meeting. The `source: "bot"` value and the `/captions` endpoint exist so a bot or extension can be added later without changing the backend.

## Verification status

The author has not been able to test everything. Be aware of the gaps:

| Tested | Not tested |
|---|---|
| Automated tests (login, tab recording, upload, captions, silence, stale recordings, retry, SSE, model fallback, correction, PDF, glossary, summary focus, manual edit), all offline | **Real Gemini calls** (they need an API key; the tests use fakes and `DRY_RUN`) |
| UI in a browser with a synthetic audio stream: login, recorder (chunk rotation, upload, redirect), file upload | **Tab recording from a real Meet/Zoom tab** (the tab picker window cannot be automated) |
| Docker (macOS arm64): build, healthy, non-root, restart, Caddy HTTPS, SSE through Caddy, 60 MB upload | A Linux server deployment, and the image built with `WITH_WHISPER=1` |
| Whisper fallback with the `tiny` model | Speed and accuracy of `large-v3-turbo` on a small server |

## Optional: Docker / server deployment

Local use needs none of this. To run it on a server:

```bash
cp .env.example .env               # fill in APP_PASSWORD, API_TOKEN, GEMINI_API_KEY
docker compose up -d --build
```

- Without the `caddy` profile the app is only exposed on `127.0.0.1:${PORT}`. Forward to it from a reverse proxy you already run.
- Tab recording needs **HTTPS** (except on `localhost`). If you have no proxy: set `DOMAIN` in `.env`, point DNS at the server, then `docker compose --profile caddy up -d --build` (automatic certificate).
- With your own proxy: turn off buffering for `/api/meetings/*/events` (SSE) and raise the request body limit (full recording uploads).
- Run **one process** only. The queue worker lives inside the uvicorn process, so do not add `--workers`.
- Data (database, audio, Whisper models) is in the `meeting-data` volume. Back that volume up.
- Whisper fallback: `WHISPER_FALLBACK=1`. The model is downloaded once into the volume (`large-v3-turbo` is about 1.6 GB). Build without Whisper: `WITH_WHISPER=0`.
- `TZ` (default `UTC`) sets the time zone used for default titles and exports.
