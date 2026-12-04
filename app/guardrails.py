"""Deterministic honesty rules applied on top of the model's answer.

They can only make a verdict more cautious, never more optimistic, and every
applied rule is written into `limitations` so a reviewer sees why.
"""

from __future__ import annotations

import re

from .schemas import AccessibilityFeatures, AnalysisResult

MIN_CONFIDENCE = 0.5
_OPTIMISM = {"inaccessible": 0, "uncertain": 1, "partially_accessible": 2, "accessible": 3}
# A number followed by a unit of length, angle or slope: not measurable from an ordinary photo.
_MEASUREMENT = re.compile(
    r"(?:около|примерно|приблизительно|~|≈)?\s*\d+(?:[.,]\d+)?(?:\s*[-–]\s*\d+(?:[.,]\d+)?)?\s*"
    r"(?:мм|см|метр(?:а|ов)?|м(?![а-яё])|mm|cm|m(?![a-z])|%|°|градус(?:а|ов)?)", re.IGNORECASE)
_NO_SIZE = " [размер по фото не измеряется]"


def _strip_measurements(text: str) -> str:
    return _MEASUREMENT.sub(_NO_SIZE, text).strip()


def _guard_findings(out: AnalysisResult, quality_issues: list[str] | None) -> None:
    for item in out.findings:
        item.description = _strip_measurements(item.description)
        item.limitations = [_strip_measurements(x) for x in item.limitations]
        reason = None
        if not out.photo_relevant:
            reason = "на фото не распознана инфраструктура."
        elif item.detection != "unknown" and item.confidence < MIN_CONFIDENCE:
            reason = "низкая уверенность модели."
        elif item.detection == "not_detected" and quality_issues:
            reason = "качество фото не позволяет утверждать, что признака нет."
        if reason and item.detection != "unknown":
            item.detection = "unknown"
            item.limitations.append(f"Автоматическое правило: {reason}")
    for barrier in out.detected_barriers:
        barrier.description = _strip_measurements(barrier.description)
    out.recommendations = [_strip_measurements(x) for x in out.recommendations]


def apply_guardrails(result: AnalysisResult, quality_issues: list[str] | None = None) -> AnalysisResult:
    out = result.model_copy(deep=True)
    _guard_findings(out, quality_issues)
    if not out.photo_relevant:
        out.features = AccessibilityFeatures()
        out.detected_barriers = []
        out.accessibility_status = "uncertain"
        out.limitations.append("Автоматическое правило: фото не показывает вход, пандус, тротуар, переход или помещение.")
    features = out.features

    def cap(status: str, reason: str) -> None:
        if _OPTIMISM[out.accessibility_status] > _OPTIMISM[status]:
            out.accessibility_status = status
            out.limitations.append(f"Автоматическое правило: {reason}")

    if features.stairs is True and features.ramp is not True:
        cap("uncertain", "видна лестница, а пандус не подтверждён.")
    if features.high_threshold is True or features.entrance_obstructed is True:
        cap("partially_accessible", "виден высокий порог или препятствие перед входом.")
    if any(b.severity == "high" for b in out.detected_barriers):
        cap("partially_accessible", "обнаружен серьёзный барьер.")
    if out.accessibility_status == "accessible" and not (features.ramp is True or features.stairs is False):
        cap("uncertain", "на фото нет явных признаков безбарьерного подъезда.")
    if out.confidence < MIN_CONFIDENCE:
        cap("uncertain", "низкая уверенность модели.")
    if quality_issues:
        out.limitations.append("Качество фото: " + ", ".join(quality_issues) + ".")
        cap("uncertain", "качество фото не позволяет сделать положительный вывод.")
    return out
