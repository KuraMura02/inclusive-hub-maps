"""Inclusive Hub Maps — FastAPI application.

Standalone AI backend. The main KEDERGІSІZ site talks to this service;
no Gemini logic lives in the main site. AI output is NOT auto-confirmed fact.
"""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import __version__
from .config import Settings, get_settings
from .db import Database, get_analysis, save_analysis
from .gemini import GeminiClient, GeminiError, GeminiNotConfigured
from .guardrails import apply_guardrails
from .image_processing import ImageValidationError, process_image_bytes
from .quality import assess_quality
from .ratelimit import RateLimiter
from .schemas import (
    FINDING_FEATURES,
    AnalysisResult,
    Finding,
    AnalyzeImageResponse,
    HealthResponse,
    MultiImageAnalysisResponse,
)
from .storage import store_processed_jpeg

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("inclusive_hub")

_limiter = RateLimiter()
_db: Database | None = None


def get_db() -> Database:
    global _db
    settings = get_settings()
    if _db is None:
        _db = Database(settings.database_url)
        _db.init()
    return _db


def get_gemini(settings: Settings = Depends(get_settings)) -> GeminiClient:
    return GeminiClient(
        api_key=settings.effective_gemini_api_key,
        model=settings.gemini_model,
        api_base=settings.gemini_api_base,
        timeout_seconds=settings.gemini_timeout_seconds,
        max_retries=settings.gemini_max_retries,
        temperature=settings.gemini_temperature,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        get_db().init()
    except Exception as exc:  # DB must not prevent the map from working elsewhere
        logger.error("Database init failed: %s", exc)
    yield


app = FastAPI(
    title="Inclusive Hub Maps",
    description=(
        "Standalone AI backend for accessibility analysis of building entrances. "
        "Gemini Vision analyzes user-uploaded photos; results are validated, "
        "honest ('unknown' when not determinable), and NOT auto-confirmed facts."
    ),
    version=__version__,
    lifespan=lifespan,
)

_settings = get_settings()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.cors_origins_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def check_service_token(
    settings: Settings = Depends(get_settings),
    x_service_token: str | None = Header(default=None, alias="X-Service-Token"),
) -> None:
    if settings.service_token and x_service_token != settings.service_token:
        raise HTTPException(status_code=401, detail="Invalid service token.")


def check_rate_limit(request: Request, bucket: str, per_minute: int) -> None:
    key = f"{_client_key(request)}:{bucket}"
    if not _limiter.allow(key, per_minute):
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded. Please retry later.",
            headers={"Retry-After": "60"},
        )


async def read_upload(file: UploadFile, settings: Settings) -> bytes:
    data = await file.read()
    if len(data) > settings.max_file_size_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File too large. Limit is {settings.max_file_size_bytes} bytes.",
        )
    return data


def analyze_one(
    *,
    data: bytes,
    filename: str | None,
    content_type: str | None,
    settings: Settings,
    gemini: GeminiClient,
    db: Database,
    element: str = "other",
    store: bool = True,
) -> AnalyzeImageResponse:
    try:
        processed = process_image_bytes(
            data,
            filename=filename,
            content_type=content_type,
            max_file_size_bytes=settings.max_file_size_bytes,
            max_image_dimension=settings.max_image_dimension,
            allowed_content_types=settings.allowed_types_list,
        )
    except ImageValidationError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc

    stored = store_processed_jpeg(
        processed.jpeg_bytes,
        storage_dir=settings.photo_storage_dir,
        enabled=settings.store_processed_photos and store,
    )

    try:
        result, raw, ai_parsed = gemini.analyze_image_jpeg(processed.jpeg_bytes, element)
    except GeminiNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GeminiError as exc:
        # Honest failure; main site keeps working without AI.
        logger.warning("Gemini error: %s", exc)
        raise HTTPException(status_code=503, detail=f"AI service unavailable: {exc}") from exc

    result = apply_guardrails(result, assess_quality(processed.jpeg_bytes))

    rec = save_analysis(
        db,
        result=result,
        raw_response=raw,
        ai_parsed=ai_parsed,
        source_image_sha256=stored.sha256,
        original_filename=filename,
        model=gemini.model,
        image_stored_path=stored.stored_path,
    )
    return AnalyzeImageResponse(
        id=rec.id,
        created_at=rec.created_at,
        model=rec.model,
        result=result,
        ai_parsed=ai_parsed,
        image_stored=stored.stored_path is not None,
        review_status=rec.review_status,
    )


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------
@app.get("/health", include_in_schema=False)
def health_alias(settings: Settings = Depends(get_settings)) -> HealthResponse:
    return health(settings)


@app.get("/api/health", response_model=HealthResponse, tags=["system"])
def health(settings: Settings = Depends(get_settings)) -> HealthResponse:
    db_ok = True
    try:
        get_db().init()
    except Exception:
        db_ok = False
    return HealthResponse(
        status="ok" if db_ok else "degraded",
        service=settings.app_name,
        version=__version__,
        gemini_configured=bool(settings.effective_gemini_api_key),
        database=settings.database_url.split("://", 1)[0],
        time=datetime.now(timezone.utc),
    )


@app.post(
    "/api/analyze-image",
    response_model=AnalyzeImageResponse,
    tags=["analysis"],
    dependencies=[Depends(check_service_token)],
)
async def analyze_image(
    request: Request,
    file: UploadFile = File(...),
    element: str = Form(default="other"),
    store: bool = Form(default=True),  # false: do not keep a copy of the picture
    settings: Settings = Depends(get_settings),
    gemini: GeminiClient = Depends(get_gemini),
    db: Database = Depends(get_db),
) -> AnalyzeImageResponse:
    check_rate_limit(request, "analyze", settings.rate_limit_analyze_per_minute)
    if not file.filename:
        raise HTTPException(status_code=422, detail="Filename required.")
    data = await read_upload(file, settings)
    return await run_in_threadpool(
        analyze_one,
        data=data,
        filename=file.filename,
        content_type=file.content_type,
        settings=settings,
        gemini=gemini,
        db=db,
        element=element,
        store=store,
    )


@app.post(
    "/api/analyze-multiple-images",
    response_model=MultiImageAnalysisResponse,
    tags=["analysis"],
    dependencies=[Depends(check_service_token)],
)
async def analyze_multiple_images(
    request: Request,
    files: list[UploadFile] = File(...),
    settings: Settings = Depends(get_settings),
    gemini: GeminiClient = Depends(get_gemini),
    db: Database = Depends(get_db),
) -> MultiImageAnalysisResponse:
    check_rate_limit(request, "analyze_multi", settings.rate_limit_analyze_per_minute)
    if not files:
        raise HTTPException(status_code=422, detail="At least one image required.")
    if len(files) > settings.max_images_per_request:
        raise HTTPException(
            status_code=422,
            detail=f"Too many images. Limit is {settings.max_images_per_request}.",
        )
    per_image: list[AnalyzeImageResponse] = []
    for f in files:
        data = await read_upload(f, settings)
        per_image.append(await run_in_threadpool(
            analyze_one,
            data=data,
            filename=f.filename,
            content_type=f.content_type,
            settings=settings,
            gemini=gemini,
            db=db,
        ))
    aggregated = apply_guardrails(aggregate_results([p.result for p in per_image]))
    return MultiImageAnalysisResponse(
        id=str(uuid.uuid4()),
        created_at=datetime.now(timezone.utc),
        model=gemini.model,
        images_count=len(per_image),
        per_image=per_image,
        aggregated=aggregated,
    )


@app.get("/api/analysis/{analysis_id}", tags=["analysis"], dependencies=[Depends(check_service_token)])
def read_analysis(analysis_id: str, db: Database = Depends(get_db)) -> JSONResponse:
    check_id = analysis_id.strip()
    if not check_id or "/" in check_id or ".." in check_id:
        raise HTTPException(status_code=404, detail="Analysis not found.")
    rec = get_analysis(db, check_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="Analysis not found.")
    return JSONResponse(content={
        "id": rec.id,
        "created_at": rec.created_at.isoformat(),
        "source_image_sha256": rec.source_image_sha256,
        "original_filename": rec.original_filename,
        "model": rec.model,
        "result": rec.payload,
        "ai_parsed": rec.ai_parsed,
        "review_status": rec.review_status,
        "disclaimer": "AI-анализ не является подтверждённым фактом. Требуется человеческая проверка.",
    })


# --------------------------------------------------------------------------
# Aggregation for multi-image analysis (honest, conservative)
# --------------------------------------------------------------------------
_STATUS_RANK = {"inaccessible": 0, "uncertain": 1, "partially_accessible": 2, "accessible": 3}


def aggregate_results(results: list[AnalysisResult]) -> AnalysisResult:
    if not results:
        return AnalysisResult()
    worst_status = min(results, key=lambda r: _STATUS_RANK[r.accessibility_status]).accessibility_status
    barriers = []
    seen = set()
    limitations = []
    recommendations = []
    for r in results:
        for b in r.detected_barriers:
            key = (b.type, b.severity, b.description)
            if key not in seen:
                seen.add(key)
                barriers.append(b)
        for item in r.limitations:
            if item not in limitations:
                limitations.append(item)
        for item in r.recommendations:
            if item not in recommendations:
                recommendations.append(item)

    def merge_feature(name: str):
        # Conservative tri-state merge: any visible evidence wins; else "unknown".
        vals = [getattr(r.features, name) for r in results]
        if any(v is True for v in vals):
            return True
        if any(v == "unknown" for v in vals):
            return "unknown"
        return False

    from .schemas import AccessibilityFeatures

    def merge_finding(key: str) -> Finding:
        items = [f for r in results for f in r.findings if f.feature == key]
        for wanted in ("detected", "unknown", "not_detected"):  # seen anywhere beats "not visible here"
            matching = [f for f in items if f.detection == wanted]
            if matching:
                return max(matching, key=lambda f: f.confidence).model_copy(deep=True)
        return Finding(feature=key)

    features = AccessibilityFeatures(
        ramp=merge_feature("ramp"),
        stairs=merge_feature("stairs"),
        handrails=merge_feature("handrails"),
        high_threshold=merge_feature("high_threshold"),
        entrance_obstructed=merge_feature("entrance_obstructed"),
        door_opening_visible=merge_feature("door_opening_visible"),
        alternative_entrance_visible=merge_feature("alternative_entrance_visible"),
    )
    return AnalysisResult(
        accessibility_status=worst_status,  # type: ignore[arg-type]
        confidence=min(r.confidence for r in results),
        detected_barriers=barriers,
        features=features,
        recommendations=recommendations,
        alternative_entrance_visible=any(r.alternative_entrance_visible for r in results),
        limitations=limitations + [f"Агрегация по {len(results)} фото: выбран наиболее осторожный статус."],
        photo_relevant=any(r.photo_relevant for r in results),
        findings=[merge_finding(key) for key in FINDING_FEATURES],
    )
