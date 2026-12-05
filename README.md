# Inclusive Hub Maps

Standalone **AI backend** for accessibility analysis of building entrances.
Part of the **KEDERGІSІZ AI** platform, but **independently deployable** (own repo, own service on Railway).

Flow (see KEDERGІSІZ §13):

```
Frontend → Main Backend → Inclusive Hub Maps API → Gemini Vision → JSON Result → Main Backend → Database → Frontend
```

The main site contains **no Gemini logic**; it calls this service via `INCLUSIVE_HUB_MAPS_URL`.
If this service is down, the main site keeps working (map, objects, existing reports); only new AI analysis is unavailable.

---

## What it does

- Accepts a photo of an entrance, ramp, sidewalk, crossing or interior (form fields `element`: `entrance|ramp|sidewalk|crossing|interior|street|other`, `store=false` to keep no copy; JPEG / PNG / WEBP, ≤ `MAX_FILE_SIZE_BYTES`, default 10 MB).
- **Pillow**: validates real image content (magic bytes + `Image.verify`), rejects corrupt/oversized/decompression-bomb files,
  converts to RGB, downscales to `MAX_IMAGE_DIMENSION`, **strips ALL EXIF/metadata** (GPS, camera, timestamps) by re-encoding a clean JPEG.
- **Google Gemini Vision** analyzes the photo (Russian-language descriptions), with structured JSON output (`responseMimeType=application/json` + `responseSchema`).
- **Pydantic** validates/normalizes the result. One JSON-repair retry. **Honesty**: anything not verifiable from the photo is `"unknown"`;
  nothing is invented; insufficient evidence → `accessibility_status: "uncertain"`. AI output is `review_status: "pending"` — **not** auto-confirmed fact (human review happens in the main admin panel).
- **Safe storage**: re-encoded EXIF-free JPEGs under a private directory, random UUID filenames, no public serving, originals never stored. `STORE_PROCESSED_PHOTOS=false` to not persist at all.
- **Persistence**: SQLAlchemy. PostgreSQL in production; SQLite for local dev. `GET /api/analysis/{id}` returns the stored result.
- **Rate limiting**: in-memory sliding window per client IP (`RATE_LIMIT_*`).
- **Optional service token**: `SERVICE_TOKEN` + header `X-Service-Token`.
- **API key security**: `GEMINI_API_KEY` read from environment only; never logged/returned; stripped from error messages.

## Gemini Vision — what is analyzed

1. Stairs (`features.stairs`) · 2. Ramp (`features.ramp`) · 3. Handrails (`features.handrails`) ·
4. High threshold (`features.high_threshold`, `"unknown"` when not measurable) · 5. Obstacles before entrance (`features.entrance_obstructed` + `detected_barriers`) ·
6. Wheelchair approach possibility (`accessibility_status` + barriers; never invented) · 7. Visible door-opening features (exact width **not** claimed) ·
8. Alternative accessible entrance if visible (`alternative_entrance_visible`).

### Per-feature findings

`findings` always lists every feature (`steps, ramp, handrails, high_kerb, kerb_lowering, sidewalk_damage, path_obstacle, narrow_passage, high_threshold, crossing, tactile_paving, sidewalk, entrance`) with `detection: detected | not_detected | unknown`, `confidence`, `description`, `limitations`. Low confidence and irrelevant photos become `unknown`. Sizes, slopes and heights are removed: a photo is not a measurement. Recognition quality on real street photos has not been evaluated.

### Output schema (required)

```json
{
  "accessibility_status": "accessible | partially_accessible | inaccessible | uncertain",
  "confidence": 0.0,
  "detected_barriers": [{ "type": "stairs_without_ramp", "severity": "high", "description": "..." }],
  "features": {
    "ramp": true, "stairs": true, "handrails": false,
    "high_threshold": "unknown", "entrance_obstructed": false
  },
  "recommendations": [],
  "alternative_entrance_visible": false,
  "limitations": []
}
```

Tri-state feature values are `true | false | "unknown"`. Extra feature keys (`door_opening_visible`, `alternative_entrance_visible` inside `features`) are included.

## API

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/health` | Liveness; `gemini_configured`, db scheme, version. No secrets. |
| `POST` | `/api/analyze-image` | multipart `file`. → `AnalyzeImageResponse`. |
| `POST` | `/api/analyze-multiple-images` | multipart `files` (≤ `MAX_IMAGES_PER_REQUEST`). Per-image + conservative `aggregated`. |
| `GET` | `/api/analysis/{id}` | Stored analysis record. |

Errors: `413` too large · `415` bad format/corrupt · `422` validation · `429` rate limit · `503` Gemini not configured / upstream error · `401` bad service token.
If `GEMINI_API_KEY` is missing, analysis endpoints return **503 with an explicit message** — no fabricated results.

## Local run

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # set GEMINI_API_KEY=...
uvicorn app.main:app --reload --port 8000
```

- Health: `http://127.0.0.1:8000/api/health`
- Docs: `http://127.0.0.1:8000/docs`

Get a Gemini key: Google AI Studio → `https://aistudio.google.com/apikey`. **Do not commit it.**

## Tests

```bash
pip install pytest
pytest -q
```

Tests use a **mocked Gemini transport** — no real API key or network needed. They cover schema validation,
tri-state honesty, EXIF stripping, size/format rejection, rate limiting, service token, error mapping, persistence, multi-image aggregation.

## Deploy on Railway (independent)

1. Create a new Railway project from this repo (root = this folder), or a separate `inclusive-hub-maps` repository.
2. Builder: **Dockerfile** (see `railway.toml`); `PORT` is injected automatically.
3. Variables (Railway → Variables): `GEMINI_API_KEY`, `GEMINI_MODEL`, `SERVICE_TOKEN`,
   `DATABASE_URL=postgresql+psycopg://...` (add Railway PostgreSQL plugin; or leave SQLite — **not durable across redeploys**, so PostgreSQL is recommended),
   `PHOTO_STORAGE_DIR=/app/storage/uploads`, `STORE_PROCESSED_PHOTOS`, `MAX_FILE_SIZE_BYTES`, `RATE_LIMIT_*`, `CORS_ORIGINS`.
   **Never put real keys in `.env.example` or committed files.**
4. Persistent volume for `/app/storage` if photos are stored (add it in Railway, not as `VOLUME` in the Dockerfile; with a volume set `RAILWAY_RUN_UID=0`, the image runs as a non-root user); PostgreSQL for results.
5. Healthcheck: `/api/health`. Deploy. Then verify a **public URL** `https://<service>.up.railway.app/api/health` before claiming it is live.

The service needs no access to the main site's database.

## Licensing / Google rules

- Photos analyzed here must be **user-uploaded or licensed for this use**.
- **Street View**: images may be shown to users per Google terms; **do not** bulk-download, harvest, store, or feed Google Street View images into this AI analysis without permission. Use user photos instead.
- Map imagery is a separate concern of the main site.

## Structure

```
app/
  main.py            FastAPI app + endpoints + conservative multi-image aggregation
  config.py          env settings (secrets only via environment)
  schemas.py         Pydantic models; tri-state; honest "uncertain" fallback
  gemini.py          Gemini Vision client; structured output; retries; no key leakage
  image_processing.py Pillow validation + EXIF strip + re-encode + downscale
  storage.py         safe private storage, random names, no traversal
  ratelimit.py       in-memory sliding-window limiter
  db.py              SQLAlchemy (PostgreSQL / SQLite) persistence
tests/               pytest suite (mocked Gemini)
Dockerfile           production image
railway.toml         Railway config-as-code
.env.example         documented env template (no real secrets)
```

## Honesty layer

- `app/quality.py` flags small, dark, washed-out or blurry photos.
- `app/guardrails.py` can only make the model's verdict more cautious; applied rules are listed in `limitations`.
- Gemini's unpaid tier may use submitted content to improve Google products and allow human review:
  use a paid (billing-enabled) key for real user photos.
