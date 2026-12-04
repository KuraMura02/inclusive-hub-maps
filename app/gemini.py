"""Google Gemini Vision client.

- API key read from environment; never logged; never returned to callers.
- Structured output requested via responseMimeType=application/json + responseSchema.
- Results validated with Pydantic; nothing the model cannot verify is invented.
- Errors (auth, quota, timeout, 5xx, invalid JSON) raise GeminiError; callers
  return an honest 503 / "uncertain" result, never fabricated barriers.
"""

from __future__ import annotations

import base64
import json
import logging
import time
from typing import Any

import httpx

from .schemas import DETECTIONS, FINDING_FEATURES, AnalysisResult, uncertain_result

logger = logging.getLogger("inclusive_hub.gemini")

SYSTEM_INSTRUCTION = """Ты — система анализа доступности городской инфраструктуры. Тебе показывают ОДНУ фотографию: вход в здание, пандус, тротуар, пешеходный переход, помещение или общий вид улицы.

ПРАВИЛА ЧЕСТНОСТИ (обязательны):
1. Оценивай ТОЛЬКО то, что реально видно на фотографии. Ничего не выдумывай.
2. Если что-то нельзя надёжно определить по фото — верни "unknown" для этого поля и/или добавь пункт в "limitations". Это обязательно для: точной ширины дверного проёма, уклона пандуса, точной высоты порога, ширины прохода, состояния невидимых участков тротуара, наличия внутри здания подъёмника, когда это не видно.
3. "accessible" только если видимые данные явно указывают на подъезд коляской: пандус без ступеней, отсутствие высокого порога, свободный подъезд. Если данных недостаточно — "uncertain". Никогда не объявляй объект доступным "на всякий случай".
4. Отличай видимые факты от предположений; предположения помечай в "limitations".
5. Описания барьеров и рекомендации — на русском языке.
6. Отвечай ТОЛЬКО валидным JSON по заданной схеме, без пояснений вне JSON.

Проанализируй фотографию и заполни:
1. Наличие лестниц (features.stairs).
2. Наличие пандуса (features.ramp).
3. Наличие поручней (features.handrails).
4. Высокий порог (features.high_threshold): true/false/"unknown" — точную высоту оценить нельзя, укажи "unknown" при сомнении.
5. Препятствия перед входом (features.entrance_obstructed) + список detected_barriers.
6. Возможность подъезда к входу на коляске (оцени по accessibility_status + barriers; не придумывай невидимое).
7. Видимые особенности дверного проёма (features.door_opening_visible; примечания в limitations/recommendations; точная ширина неизвестна).
8. Наличие альтернативного доступного входа, если он виден на фото (alternative_entrance_visible + features.alternative_entrance_visible).

ПРИЗНАКИ (findings) — по одному объекту на КАЖДЫЙ ключ:
steps (ступени), ramp (пандус), handrails (поручни), high_kerb (высокий бордюр без понижения), kerb_lowering (понижение бордюра), sidewalk_damage (ямы, разрушенное покрытие тротуара), path_obstacle (предмет, авто, ограждение, снег или вода на пути), narrow_passage (проход заметно узок для коляски), high_threshold (высокий порог), crossing (пешеходный переход), tactile_paving (тактильная плитка), sidewalk (пешеходный тротуар), entrance (вход в здание).
detection: "detected" — признак явно виден; "not_detected" — нужная область хорошо видна и признака на ней нет; "unknown" — область не видна, обрезана, неразборчива или признак нельзя определить. При сомнении всегда "unknown".
confidence — твоя уверенность в этом выводе от 0 до 1. description — что именно видно и где на фото (на русском). limitations — что по этому признаку определить нельзя.
НИКОГДА не называй размеры, ширину, высоту, уклон или расстояния в числах: по обычному фото они не измеряются.
На общем снимке улицы (часто из движущейся машины) мелкие детали вдалеке — "unknown"; не приписывай увиденное конкретному зданию и не суди о доступности здания по виду с дороги: accessibility_status="uncertain", если вход не виден крупно.
Если на фото нет входа, пандуса, тротуара, перехода, улицы или помещения (посторонний снимок, портрет, рисунок, схема, скриншот, вид из космоса) — photo_relevant=false и все признаки "unknown".

Типы барьеров (type): stairs_without_ramp, stairs_with_ramp, high_threshold, raised_threshold_unknown, steps_at_entrance, narrow_door_possible, entrance_obstructed, no_handrail, broken_ramp, steep_ramp_possible, blocked_approach, steep_slope, loose_surface, puddle, snow_or_ice, construction_barrier, other, unknown. Для stairs_without_ramp severity обычно "high"."""

ELEMENT_HINTS = {
    "entrance": "вход в здание", "ramp": "пандус", "sidewalk": "тротуар", "crossing": "пешеходный переход",
    "interior": "помещение внутри здания", "other": "объект городской инфраструктуры",
    "street": "общий вид улицы (снимок из открытого источника, не обязательно сделан для оценки доступности)",
}

USER_PROMPT = (
    "Проанализируй эту фотографию на доступность для инвалидной коляски. "
    "Верни строго JSON по схеме. Поля, которые невозможно определить по фотографии, "
    "заполни значением \"unknown\" и укажи причину в limitations. Ничего не выдумывай."
)

# Gemini responseSchema (OpenAPI subset). Inner tri-state requested as STRING,
# then normalized by Pydantic. Unknown must stay "unknown".
_TRI = {"type": "STRING", "enum": ["true", "false", "unknown"]}

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "required": ["accessibility_status", "confidence", "detected_barriers", "features",
                 "recommendations", "alternative_entrance_visible", "limitations"],
    "properties": {
        "accessibility_status": {
            "type": "STRING",
            "enum": ["accessible", "partially_accessible", "inaccessible", "uncertain"],
        },
        "confidence": {"type": "NUMBER"},
        "detected_barriers": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "required": ["type", "severity", "description"],
                "properties": {
                    "type": {"type": "STRING"},
                    "severity": {"type": "STRING", "enum": ["high", "medium", "low", "unknown"]},
                    "description": {"type": "STRING"},
                },
            },
        },
        "features": {
            "type": "OBJECT",
            "properties": {
                "ramp": _TRI,
                "stairs": _TRI,
                "handrails": _TRI,
                "high_threshold": _TRI,
                "entrance_obstructed": _TRI,
                "door_opening_visible": _TRI,
                "alternative_entrance_visible": _TRI,
            },
        },
        "recommendations": {"type": "ARRAY", "items": {"type": "STRING"}},
        "alternative_entrance_visible": {"type": "BOOLEAN"},
        "limitations": {"type": "ARRAY", "items": {"type": "STRING"}},
        "photo_relevant": {"type": "BOOLEAN"},
        "findings": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "required": ["feature", "detection", "confidence", "description"],
                "properties": {
                    "feature": {"type": "STRING", "enum": list(FINDING_FEATURES)},
                    "detection": {"type": "STRING", "enum": list(DETECTIONS)},
                    "confidence": {"type": "NUMBER"},
                    "description": {"type": "STRING"},
                    "limitations": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
            },
        },
    },
}
RESPONSE_SCHEMA["required"] += ["photo_relevant", "findings"]


class GeminiError(RuntimeError):
    """Gemini call failed or returned unusable output."""


class GeminiNotConfigured(GeminiError):
    """GEMINI_API_KEY is not set."""


class GeminiClient:
    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        api_base: str,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        temperature: float = 0.1,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self.model = model
        self.api_base = api_base.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)
        self.temperature = temperature
        self._http = http_client

    # -- public -----------------------------------------------------------
    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    def analyze_image_jpeg(self, jpeg_bytes: bytes, element: str = "other") -> tuple[AnalysisResult, str, bool]:
        """Returns (validated_result, raw_response_text, ai_parsed_ok)."""
        if not self.configured:
            raise GeminiNotConfigured(
                "Gemini API key is not configured on the server (GEMINI_API_KEY)."
            )
        body = self._build_request(jpeg_bytes, element)
        raw = self._generate_content(body)
        text = self._extract_text(raw)
        parsed = self._parse_model_json(text)
        if parsed is not None:
            return parsed, text, True
        # One repair retry with an explicit "JSON only" nudge.
        repair_body = dict(body)
        repair_body["contents"] = body["contents"] + [{
            "role": "user",
            "parts": [{"text": "Предыдущий ответ не был валидным JSON по схеме. "
                               "Верни ТОЛЬКО валидный JSON по заданной схеме, без markdown."}],
        }]
        raw2 = self._generate_content(repair_body)
        text2 = self._extract_text(raw2)
        parsed2 = self._parse_model_json(text2)
        if parsed2 is not None:
            return parsed2, text2, True
        # Honest fallback: nothing verified, nothing invented.
        logger.warning("Gemini returned unparseable output; returning uncertain result.")
        return (
            uncertain_result(reason="AI не вернул валидный JSON по схеме; результат не подтверждён."),
            text2 or text,
            False,
        )

    # -- internals --------------------------------------------------------
    def _build_request(self, jpeg_bytes: bytes, element: str = "other") -> dict[str, Any]:
        hint = ELEMENT_HINTS.get(element, ELEMENT_HINTS["other"])
        return {
            "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
            "contents": [{
                "role": "user",
                "parts": [
                    {"text": f"{USER_PROMPT} Автор фото указал, что на нём: {hint} (проверь это по изображению)."},
                    {"inline_data": {
                        "mime_type": "image/jpeg",
                        "data": base64.b64encode(jpeg_bytes).decode("ascii"),
                    }},
                ],
            }],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": RESPONSE_SCHEMA,
                "temperature": self.temperature,
            },
        }

    def _generate_content(self, body: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.api_base}/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self._api_key or "", "Content-Type": "application/json"}
        client = self._http or httpx.Client(timeout=self.timeout_seconds)
        owns = self._http is None
        try:
            attempt = 0
            while True:
                try:
                    resp = client.post(url, headers=headers, json=body, timeout=self.timeout_seconds)
                except httpx.HTTPError as exc:
                    if attempt < self.max_retries:
                        attempt += 1
                        time.sleep(0.5 * attempt)
                        continue
                    raise GeminiError(f"Gemini request failed: {type(exc).__name__}") from exc
                if resp.status_code == 200:
                    try:
                        return resp.json()
                    except json.JSONDecodeError as exc:
                        raise GeminiError("Gemini returned non-JSON envelope.") from exc
                # retry transient errors
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    attempt += 1
                    time.sleep(0.5 * attempt)
                    continue
                # never include headers / key in error text
                detail = resp.text[:300].replace(self._api_key or "\x00", "***")
                raise GeminiError(f"Gemini HTTP {resp.status_code}: {detail}")
        finally:
            if owns:
                client.close()

    @staticmethod
    def _extract_text(raw: dict[str, Any]) -> str:
        # Surface safety blocks / empty candidates honestly.
        prompt_feedback = raw.get("promptFeedback") or {}
        if prompt_feedback.get("blockReason"):
            raise GeminiError(f"Gemini blocked the request: {prompt_feedback.get('blockReason')}")
        candidates = raw.get("candidates") or []
        if not candidates:
            raise GeminiError("Gemini returned no candidates.")
        cand = candidates[0]
        finish = cand.get("finishReason")
        if finish and finish not in ("STOP", "MAX_TOKENS"):
            raise GeminiError(f"Gemini finishReason={finish}")
        parts = ((cand.get("content") or {}).get("parts")) or []
        texts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")]
        if not texts:
            raise GeminiError("Gemini returned empty content.")
        return "\n".join(texts)

    @staticmethod
    def _parse_model_json(text: str) -> AnalysisResult | None:
        if not text:
            return None
        candidate = text.strip()
        # Strip markdown fences if the model adds them.
        if candidate.startswith("```"):
            candidate = candidate.strip("`")
            if candidate.lower().startswith("json"):
                candidate = candidate[4:]
            candidate = candidate.strip()
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            # Try to extract the first {...} block.
            start, end = candidate.find("{"), candidate.rfind("}")
            if start >= 0 and end > start:
                try:
                    data = json.loads(candidate[start:end + 1])
                except json.JSONDecodeError:
                    return None
            else:
                return None
        try:
            return AnalysisResult.model_validate(data)
        except Exception:
            return None
