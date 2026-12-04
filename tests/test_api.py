"""API-level tests with FastAPI TestClient; Gemini mocked; temp SQLite."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings, get_settings
from app.db import Database
from app.gemini import GeminiClient
from app.main import app, get_db, get_gemini
from app.schemas import AnalysisResult

VALID_RESULT = AnalysisResult.model_validate({
    "accessibility_status": "inaccessible",
    "confidence": 0.88,
    "detected_barriers": [{"type": "stairs_without_ramp", "severity": "high",
                           "description": "Лестница без видимого пандуса"}],
    "features": {"ramp": False, "stairs": True, "handrails": False,
                 "high_threshold": "unknown", "entrance_obstructed": False},
    "recommendations": ["Искать боковой вход"],
    "alternative_entrance_visible": False,
    "limitations": ["Точная ширина двери не измерима по фото"],
})


def make_jpeg() -> bytes:
    img = Image.new("RGB", (40, 40), (5, 5, 200))
    buf = io.BytesIO(); img.save(buf, format="JPEG")
    return buf.getvalue()


class FakeGemini(GeminiClient):
    def __init__(self, configured=True, exc=None):
        super().__init__(api_key="k" if configured else None, model="gemini-2.5-flash", api_base="x")
        self._exc = exc

    def analyze_image_jpeg(self, jpeg_bytes, element="other"):
        if self._exc:
            raise self._exc
        return VALID_RESULT, "{}", True


@pytest.fixture()
def client(tmp_path):
    db = Database(f"sqlite:///{tmp_path}/test.db")
    db.init()
    # the key is a placeholder: the result must not depend on the developer's or CI environment
    settings = Settings(photo_storage_dir=str(tmp_path / "uploads"), store_processed_photos=True,
                        gemini_api_key="placeholder")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_gemini] = lambda: FakeGemini()
    with TestClient(app) as c:
        c.tmp_path = tmp_path  # type: ignore[attr-defined]
        yield c
    app.dependency_overrides.clear()


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["service"] == "Inclusive Hub Maps"
    assert body["gemini_configured"] is True
    # no secrets leaked
    assert "api_key" not in body


def test_store_false_keeps_no_copy(client):
    r = client.post("/api/analyze-image", data={"store": "false", "element": "street"},
                    files={"file": ("s.jpg", make_jpeg(), "image/jpeg")})
    assert r.status_code == 200, r.text
    assert r.json()["image_stored"] is False
    assert not list((client.tmp_path / "uploads").glob("*.jpg"))


def test_analyze_image_end_to_end(client):
    r = client.post(
        "/api/analyze-image",
        files={"file": ("entry.jpg", make_jpeg(), "image/jpeg")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"]
    assert body["result"]["accessibility_status"] == "inaccessible"
    assert body["result"]["detected_barriers"][0]["type"] == "stairs_without_ramp"
    assert body["result"]["features"]["high_threshold"] == "unknown"  # honest unknown
    assert body["review_status"] == "pending"  # NOT auto-confirmed
    assert body["image_stored"] is True
    # stored processed photo exists and carries no EXIF
    stored = list((client.tmp_path / "uploads").glob("*.jpg"))  # type: ignore[attr-defined]
    assert len(stored) == 1
    img = Image.open(stored[0])
    assert len(img.getexif()) == 0
    # random filename, no user-controlled name
    assert stored[0].name != "entry.jpg"

    # GET /api/analysis/{id}
    got = client.get(f"/api/analysis/{body['id']}")
    assert got.status_code == 200
    rec = got.json()
    assert rec["result"]["accessibility_status"] == "inaccessible"
    assert rec["review_status"] == "pending"
    # internal storage path not exposed as URL
    assert "image_stored_path" not in rec


def test_analysis_not_found(client):
    assert client.get("/api/analysis/does-not-exist").status_code == 404


def test_rejects_bad_format_and_size(client):
    r = client.post("/api/analyze-image", files={"file": ("evil.svg", b"<svg/>", "image/svg+xml")})
    assert r.status_code == 415
    r = client.post("/api/analyze-image", files={"file": ("x.jpg", b"not an image", "image/jpeg")})
    assert r.status_code == 415
    r = client.post("/api/analyze-image", files={"file": ("x.jpg", b"", "image/jpeg")})
    assert r.status_code == 415


def test_multiple_images(client):
    files = [
        ("files", ("a.jpg", make_jpeg(), "image/jpeg")),
        ("files", ("b.jpg", make_jpeg(), "image/jpeg")),
    ]
    r = client.post("/api/analyze-multiple-images", files=files)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["images_count"] == 2
    assert len(body["per_image"]) == 2
    agg = body["aggregated"]
    assert agg["accessibility_status"] == "inaccessible"  # worst case
    assert agg["confidence"] == 0.88


def test_gemini_not_configured_503(client):
    app.dependency_overrides[get_gemini] = lambda: FakeGemini(configured=False)
    from app.gemini import GeminiNotConfigured
    app.dependency_overrides[get_gemini] = lambda: FakeGemini(exc=GeminiNotConfigured("no key"))
    r = client.post("/api/analyze-image", files={"file": ("x.jpg", make_jpeg(), "image/jpeg")})
    assert r.status_code == 503
    assert "no key" in r.json()["detail"]


def test_gemini_upstream_error_503(client):
    from app.gemini import GeminiError
    app.dependency_overrides[get_gemini] = lambda: FakeGemini(exc=GeminiError("HTTP 500"))
    r = client.post("/api/analyze-image", files={"file": ("x.jpg", make_jpeg(), "image/jpeg")})
    assert r.status_code == 503
    # nothing fabricated in error path
    assert "detected_barriers" not in r.json()


def test_service_token(client):
    app.dependency_overrides[get_settings] = lambda: Settings(service_token="s3cret")
    r = client.post("/api/analyze-image", files={"file": ("x.jpg", make_jpeg(), "image/jpeg")})
    assert r.status_code == 401
    r = client.post("/api/analyze-image", files={"file": ("x.jpg", make_jpeg(), "image/jpeg")},
                    headers={"X-Service-Token": "s3cret"})
    assert r.status_code == 200


def test_rate_limit(client):
    import app.main as main_mod
    main_mod._limiter._hits.clear()
    app.dependency_overrides[get_settings] = lambda: Settings(
        rate_limit_analyze_per_minute=2, photo_storage_dir="x", store_processed_photos=False)
    for _ in range(2):
        assert client.post("/api/analyze-image",
                           files={"file": ("x.jpg", make_jpeg(), "image/jpeg")}).status_code == 200
    r = client.post("/api/analyze-image", files={"file": ("x.jpg", make_jpeg(), "image/jpeg")})
    assert r.status_code == 429
