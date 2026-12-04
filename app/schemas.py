"""Pydantic schemas for structured AI output validation.

Honesty rules:
- Nothing that cannot be determined from the photo may be invented.
- Unknown values are expressed as the string "unknown".
- accessibility_status defaults to "uncertain" when evidence is insufficient.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

AccessibilityStatus = Literal["accessible", "partially_accessible", "inaccessible", "uncertain"]
Severity = Literal["high", "medium", "low", "unknown"]

# Tri-state: True / False / "unknown"
TriState = Literal["unknown"] | bool

# What cannot reliably be measured from a normal photo must stay "unknown".
Limitation = str

UNKNOWN = "unknown"


def _to_tri(value: Any) -> TriState:
    if value is None:
        return UNKNOWN
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("true", "yes", "1", "да", "есть"):
            return True
        if v in ("false", "no", "0", "нет", "отсутствует"):
            return False
        return UNKNOWN
    return UNKNOWN


class DetectedBarrier(BaseModel):
    type: str = Field(..., description="Machine-readable barrier type, e.g. stairs_without_ramp")
    severity: Severity = "unknown"
    description: str = ""

    @field_validator("type")
    @classmethod
    def _non_empty_type(cls, v: str) -> str:
        v = v.strip()
        return v or "unknown_barrier"


class AccessibilityFeatures(BaseModel):
    ramp: TriState = UNKNOWN
    stairs: TriState = UNKNOWN
    handrails: TriState = UNKNOWN
    # Cannot be reliably established from an ordinary photo -> "unknown"
    high_threshold: TriState = UNKNOWN
    entrance_obstructed: TriState = UNKNOWN
    # Optional extras (not required, but allowed)
    door_opening_visible: TriState = UNKNOWN
    alternative_entrance_visible: TriState = UNKNOWN

    @field_validator("ramp", "stairs", "handrails", "high_threshold", "entrance_obstructed",
                     "door_opening_visible", "alternative_entrance_visible", mode="before")
    @classmethod
    def _coerce_tri(cls, v: Any) -> TriState:
        return _to_tri(v)


class AnalysisResult(BaseModel):
    """Required AI output schema (see README)."""

    accessibility_status: AccessibilityStatus = "uncertain"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    detected_barriers: list[DetectedBarrier] = Field(default_factory=list)
    features: AccessibilityFeatures = Field(default_factory=AccessibilityFeatures)
    recommendations: list[str] = Field(default_factory=list)
    alternative_entrance_visible: bool = False
    limitations: list[Limitation] = Field(default_factory=list)

    @field_validator("accessibility_status", mode="before")
    @classmethod
    def _coerce_status(cls, v: Any) -> Any:
        if isinstance(v, str):
            v = v.strip().lower()
            if v in ("accessible", "partially_accessible", "inaccessible", "uncertain"):
                return v
        return "uncertain"

    @field_validator("confidence", mode="before")
    @classmethod
    def _coerce_confidence(cls, v: Any) -> float:
        try:
            f = float(v)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, f))

    @field_validator("alternative_entrance_visible", mode="before")
    @classmethod
    def _coerce_alt(cls, v: Any) -> bool:
        t = _to_tri(v)
        return t is True

    @field_validator("recommendations", "limitations", mode="before")
    @classmethod
    def _coerce_str_list(cls, v: Any) -> list[str]:
        if v is None:
            return []
        if isinstance(v, str):
            return [v]
        out = []
        for item in v:
            if isinstance(item, str):
                out.append(item)
            elif item is not None:
                out.append(str(item))
        return out

    @model_validator(mode="after")
    def _sync_alt_entrance(self) -> "AnalysisResult":
        # Keep top-level flag consistent with features block.
        if self.features.alternative_entrance_visible is True:
            self.alternative_entrance_visible = True
        return self


def uncertain_result(*, reason: str, model: str | None = None) -> AnalysisResult:
    """Honest fallback: nothing verified, nothing invented."""
    result = AnalysisResult(
        accessibility_status="uncertain",
        confidence=0.0,
        detected_barriers=[],
        features=AccessibilityFeatures(),
        recommendations=[
            "Не удалось получить надёжный AI-анализ фотографии. "
            "Проверьте вход вручную или загрузите более чёткое изображение.",
            "Для оценки доступности необходимы фото входа, пандуса/лестницы, порога и дверного проёма.",
        ],
        alternative_entrance_visible=False,
        limitations=[reason, "Поля с недостаточными данными возвращены как \"unknown\"."],
    )
    return result


class AnalysisRecord(BaseModel):
    id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source_image_sha256: str | None = None
    original_filename: str | None = None
    model: str | None = None
    result: AnalysisResult
    raw_response: str | None = None
    ai_parsed: bool = True
    image_stored_path: str | None = None  # internal path, not a public URL
    review_status: Literal["pending", "approved", "rejected"] = "pending"

    model_config = {"protected_namespaces": ()}


class AnalyzeImageResponse(BaseModel):
    id: str
    created_at: datetime
    model: str | None = None
    result: AnalysisResult
    ai_parsed: bool = True
    image_stored: bool = False
    review_status: str = "pending"
    disclaimer: str = (
        "AI-анализ не является подтверждённым фактом. Требуется человеческая проверка. "
        "Параметры, которые невозможно определить по фотографии (например, точная ширина двери "
        "или уклон пандуса), возвращаются как \"unknown\"."
    )

    model_config = {"protected_namespaces": ()}


class MultiImageAnalysisResponse(BaseModel):
    id: str
    created_at: datetime
    model: str | None = None
    images_count: int
    per_image: list[AnalyzeImageResponse]
    aggregated: AnalysisResult
    disclaimer: str = AnalyzeImageResponse.model_fields["disclaimer"].default

    model_config = {"protected_namespaces": ()}


class HealthResponse(BaseModel):
    status: str = "ok"
    service: str
    version: str
    gemini_configured: bool
    database: str
    time: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
