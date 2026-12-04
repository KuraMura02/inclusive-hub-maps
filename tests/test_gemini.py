"""Gemini client: request construction, parsing, honest fallback, error mapping. No network."""

import base64
import json

import httpx
import pytest

from app.gemini import GeminiClient, GeminiError, GeminiNotConfigured

VALID_RESULT = {
    "accessibility_status": "partially_accessible",
    "confidence": 0.62,
    "detected_barriers": [{"type": "no_handrail", "severity": "medium", "description": "Нет поручня"}],
    "features": {"ramp": True, "stairs": False, "handrails": False,
                 "high_threshold": "unknown", "entrance_obstructed": False},
    "recommendations": ["Проверить ширину двери"],
    "alternative_entrance_visible": False,
    "limitations": ["Уклон пандуса не измерить по фото"],
}


def make_client(handler) -> GeminiClient:
    transport = httpx.MockTransport(handler)
    return GeminiClient(
        api_key="TEST_KEY_NOT_REAL",
        model="gemini-2.5-flash",
        api_base="https://example.test/v1beta",
        http_client=httpx.Client(transport=transport),
        max_retries=0,
    )


def gemini_envelope(text: str) -> dict:
    return {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]}


def test_not_configured():
    c = GeminiClient(api_key=None, model="m", api_base="x")
    with pytest.raises(GeminiNotConfigured):
        c.analyze_image_jpeg(b"\xff\xd8\xff\x00")


def test_request_construction_and_parse():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["key_header"] = request.headers.get("x-goog-api-key")
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(200, json=gemini_envelope(json.dumps(VALID_RESULT)))

    client = make_client(handler)
    result, raw, ok = client.analyze_image_jpeg(b"fake-jpeg-bytes")

    assert ok is True
    assert result.accessibility_status == "partially_accessible"
    assert result.features.ramp is True
    assert result.features.high_threshold == "unknown"
    assert captured["url"].endswith("/models/gemini-2.5-flash:generateContent")
    assert captured["key_header"] == "TEST_KEY_NOT_REAL"
    body = captured["body"]
    assert body["generationConfig"]["responseMimeType"] == "application/json"
    assert "responseSchema" in body["generationConfig"]
    # image sent as base64 inline data
    parts = body["contents"][0]["parts"]
    inline = [p for p in parts if "inline_data" in p][0]["inline_data"]
    assert inline["mime_type"] == "image/jpeg"
    assert base64.b64decode(inline["data"]) == b"fake-jpeg-bytes"
    assert body["systemInstruction"]["parts"][0]["text"]
    # key never placed in the JSON body
    assert "TEST_KEY_NOT_REAL" not in json.dumps(body)


def test_json_repair_retry():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json=gemini_envelope("not json at all"))
        return httpx.Response(200, json=gemini_envelope(json.dumps(VALID_RESULT)))

    result, raw, ok = make_client(handler).analyze_image_jpeg(b"x")
    assert calls["n"] == 2
    assert ok is True
    assert result.accessibility_status == "partially_accessible"


def test_unparseable_returns_honest_uncertain():
    def handler(request):
        return httpx.Response(200, json=gemini_envelope("still not json"))

    result, raw, ok = make_client(handler).analyze_image_jpeg(b"x")
    assert ok is False
    assert result.accessibility_status == "uncertain"
    assert result.confidence == 0.0
    assert result.detected_barriers == []  # nothing invented
    assert result.features.ramp == "unknown"


def test_markdown_fenced_json_parsed():
    fenced = "```json\n" + json.dumps(VALID_RESULT) + "\n```"
    result, _, ok = make_client(lambda r: httpx.Response(200, json=gemini_envelope(fenced))).analyze_image_jpeg(b"x")
    assert ok is True


def test_http_error_raises_and_does_not_leak_key():
    def handler(request):
        return httpx.Response(500, text="server error; key TEST_KEY_NOT_REAL leaked?")

    with pytest.raises(GeminiError) as ei:
        make_client(handler).analyze_image_jpeg(b"x")
    assert "TEST_KEY_NOT_REAL" not in str(ei.value)


def test_safety_block_raises():
    def handler(request):
        return httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})

    with pytest.raises(GeminiError):
        make_client(handler).analyze_image_jpeg(b"x")


def test_transient_retry_then_success():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, text="try again")
        return httpx.Response(200, json=gemini_envelope(json.dumps(VALID_RESULT)))

    transport = httpx.MockTransport(handler)
    client = GeminiClient(api_key="k", model="m", api_base="https://example.test",
                          http_client=httpx.Client(transport=transport), max_retries=1)
    result, _, ok = client.analyze_image_jpeg(b"x")
    assert ok is True
    assert calls["n"] == 2
