"""Pydantic validation + honesty rules."""

from app.schemas import AccessibilityFeatures, AnalysisResult, uncertain_result


def test_tri_state_parsing():
    f = AccessibilityFeatures.model_validate({
        "ramp": "true", "stairs": "false", "handrails": None,
        "high_threshold": "unknown", "entrance_obstructed": "maybe",
    })
    assert f.ramp is True
    assert f.stairs is False
    assert f.handrails == "unknown"
    assert f.high_threshold == "unknown"
    assert f.entrance_obstructed == "unknown"  # not guessable -> unknown


def test_status_fallback_uncertain():
    r = AnalysisResult.model_validate({"accessibility_status": "definitely accessible!", "confidence": 5})
    assert r.accessibility_status == "uncertain"
    assert r.confidence == 1.0  # clamped


def test_confidence_clamped_and_default():
    assert AnalysisResult.model_validate({"confidence": "junk"}).confidence == 0.0
    assert AnalysisResult.model_validate({"confidence": -3}).confidence == 0.0


def test_unknown_fields_default():
    r = AnalysisResult.model_validate({})
    assert r.accessibility_status == "uncertain"
    assert r.features.ramp == "unknown"
    assert r.features.high_threshold == "unknown"
    assert r.detected_barriers == []
    assert r.alternative_entrance_visible is False


def test_uncertain_result_invents_nothing():
    r = uncertain_result(reason="test")
    assert r.accessibility_status == "uncertain"
    assert r.confidence == 0.0
    assert r.detected_barriers == []
    assert r.alternative_entrance_visible is False
    assert any("unknown" in lim.lower() or "unknown" in lim for lim in r.limitations) or r.limitations


def test_alt_entrance_sync():
    r = AnalysisResult.model_validate({"features": {"alternative_entrance_visible": True}})
    assert r.alternative_entrance_visible is True


def test_barrier_example_shape():
    r = AnalysisResult.model_validate({
        "accessibility_status": "inaccessible",
        "confidence": 0.9,
        "detected_barriers": [{"type": "stairs_without_ramp", "severity": "high",
                               "description": "Лестница без видимого пандуса"}],
        "features": {"ramp": False, "stairs": True, "handrails": False,
                     "high_threshold": "unknown", "entrance_obstructed": False},
        "recommendations": ["Проверить боковой вход"],
        "alternative_entrance_visible": False,
        "limitations": ["Уклон пандуса не измерить по фото"],
    })
    assert r.detected_barriers[0].type == "stairs_without_ramp"
    assert r.detected_barriers[0].severity == "high"
    assert r.features.high_threshold == "unknown"
