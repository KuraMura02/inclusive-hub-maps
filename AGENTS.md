# AGENTS.md — KEDERGІSІZ AI workspace

Two **independent** repositories in one workspace (see root `README.md`):

- `kedergisiz-main/` — main site + backend (Python 3.11, FastAPI, SQLAlchemy 2, Alembic; PostgreSQL design, SQLite dev; no-build JS + Leaflet/OSM frontend).
- `inclusive-hub-maps/` — standalone AI backend (Python 3.11, FastAPI, Gemini Vision, Pydantic, Pillow, SQLAlchemy; Docker; Railway).

## Ground rules (do not violate)

1. **Honesty.** Never invent accessibility, phone numbers, contacts, obstacles, road/sidewalk/crossing status. Unknowns stay `unknown`; status `uncertain` default. Unverified data is never shown as verified/accessible. Demo data must be `is_demo=true` + clearly marked test.
2. **AI ≠ fact.** AI results are `review_status=pending` until human admin review (§10). Main site has no Gemini logic; all AI via `INCLUSIVE_HUB_MAPS_URL` (§13). AI service down → site keeps working.
3. **Privacy.** Photos: validate, strip EXIF, re-encode, random names, private dir, safe serving. Secrets only via env; never commit keys (`.env` gitignored; `.env.example` no real values). No key leakage in logs/errors.
4. **Google rules.** No bulk Street View download; no harvesting Google images for training/analysis; Street View only embedded for the user; AI uses user-uploaded or openly licensed photos (per-source policy in `kedergisiz-main/backend/app/imagery/sources.py`). OSM+Leaflet default; Google optional.
5. **Routing honesty.** Never claim roads/sidewalks/crossings accessible without data. `fully_verified=false` + warnings when data insufficient. Consider ramps, steps, sidewalk, kerb lowering, accessible crossings, wheelchair approach, alternative entrances.
6. **Reports.** Unique number; statuses; rejected requires explanation; **not** claiming submission to akimat.
7. **Accessibility & i18n.** WCAG-minded; keyboard; ARIA; contrast; targets; reduced motion. Russian primary; structure for kk/en. No fake buttons; everything wired.

## Run tests

```bash
# inclusive-hub-maps
.venv/Scripts/python -m pytest -q            # mocked Gemini
# kedergisiz-main
cd kedergisiz-main/backend && ../.venv/Scripts/python -m pytest -q tests   # no network
```

## Run locally

- inclusive-hub-maps: `uvicorn app.main:app --port 8000` (needs `GEMINI_API_KEY` for real analysis; honest 503 otherwise).
- kedergisiz-main: `uvicorn app.main:app --app-dir backend --port 8080` with `INCLUSIVE_HUB_MAPS_URL=http://127.0.0.1:8000`. `alembic upgrade head`. App also `create_all`; demo data only with `SEED_DEMO_DATA=true` (default false removes demo rows). Street data: `python -m app.routing.import_osm` from `backend/`. Design docs: `kedergisiz-main/docs/`.

## Deploy

Each repo independently on Railway (`Dockerfile`, `railway.toml`, `.env.example`). PostgreSQL via `DATABASE_URL`. Set `JWT_SECRET`, `GEMINI_API_KEY`, `INCLUSIVE_HUB_MAPS_URL`, etc. **No real keys in repo. `git push` only after secret scan. Not deployed unless public URL verified.**

## Do not

Delete working code; duplicate components; claim deployment without verification; claim anything is verified/sent without evidence; reveal secrets.
