import io
import random

from PIL import Image

from app.config import Settings
from app.guardrails import apply_guardrails
from app.quality import assess_quality
from app.schemas import AnalysisResult


def result(**kw):
    base = {"accessibility_status": "accessible", "confidence": 0.9, "features": {"ramp": True, "stairs": False}}
    return AnalysisResult.model_validate({**base, **kw})


def test_clean_evidence_is_kept():
    assert apply_guardrails(result()).accessibility_status == "accessible"


def test_stairs_without_confirmed_ramp_cannot_be_accessible():
    out = apply_guardrails(result(features={"stairs": True, "ramp": "unknown"}))
    assert out.accessibility_status == "uncertain" and out.limitations


def test_low_confidence_and_no_evidence_become_uncertain():
    assert apply_guardrails(result(confidence=0.2)).accessibility_status == "uncertain"
    assert apply_guardrails(result(features={})).accessibility_status == "uncertain"


def test_high_barrier_caps_status():
    out = apply_guardrails(result(detected_barriers=[{"type": "high_threshold", "severity": "high"}]))
    assert out.accessibility_status == "partially_accessible"


def test_rules_never_make_verdict_more_optimistic():
    bad = result(accessibility_status="inaccessible", confidence=0.1)
    out = apply_guardrails(bad, ["слишком тёмный снимок"])
    assert out.accessibility_status == "inaccessible" and out.confidence == 0.1


def _jpeg(img):
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def test_quality_flags_dark_small_flat_but_not_detailed():
    assert len(assess_quality(_jpeg(Image.new("RGB", (100, 80), (5, 5, 5))))) == 3
    rng = random.Random(1)
    noisy = Image.new("L", (640, 480))
    noisy.putdata([rng.randrange(256) for _ in range(640 * 480)])
    assert assess_quality(_jpeg(noisy)) == []


def test_postgres_url_gets_psycopg_driver():
    assert Settings(database_url="postgresql://u:p@h/d").database_url.startswith("postgresql+psycopg://")


def test_findings_are_complete_cautious_and_without_measurements():
    from app.schemas import FINDING_FEATURES

    raw = AnalysisResult.model_validate({"confidence": 0.9, "findings": [
        {"feature": "ramp", "detection": "detected", "confidence": 0.9, "description": "пандус шириной около 90 см, уклон 8%"},
        {"feature": "steps", "detection": "not_detected", "confidence": 0.9},
        {"feature": "handrails", "detection": "detected", "confidence": 0.2},
        {"feature": "crossing", "detection": "maybe", "confidence": "x"},
    ]})
    assert [f.feature for f in raw.findings] == list(FINDING_FEATURES)
    out = {f.feature: f for f in apply_guardrails(raw, ["тёмное фото"]).findings}
    assert out["ramp"].detection == "detected" and "90" not in out["ramp"].description and "8%" not in out["ramp"].description
    assert out["steps"].detection == "unknown"  # poor photo cannot prove absence
    assert out["handrails"].detection == "unknown"  # low confidence
    assert out["crossing"].detection == "unknown" and out["tactile_paving"].detection == "unknown"


def test_irrelevant_photo_yields_nothing():
    raw = AnalysisResult.model_validate({
        "accessibility_status": "inaccessible", "confidence": 0.9, "photo_relevant": False,
        "features": {"stairs": True}, "detected_barriers": [{"type": "stairs_without_ramp", "severity": "high"}],
        "findings": [{"feature": "steps", "detection": "detected", "confidence": 0.9}]})
    out = apply_guardrails(raw)
    assert out.accessibility_status == "uncertain" and out.detected_barriers == [] and out.features.stairs == "unknown"
    assert all(f.detection == "unknown" for f in out.findings)
