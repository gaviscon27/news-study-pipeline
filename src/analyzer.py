"""Gemini-powered investment news analyzer with url_context and rate-limit defense."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any

from .config import API_DELAY_SECONDS, API_MAX_RETRIES, GEMINI_MODEL
from .models import AnalysisResult, Article

logger = logging.getLogger(__name__)


class QuotaExhaustedError(RuntimeError):
    """Raised when Gemini API returns persistent HTTP 429 quota exhaustion."""


class FatalAPIError(RuntimeError):
    """Raised on non-recoverable auth/model errors (HTTP 401/403/404)."""


class TransientAPIError(RuntimeError):
    """Raised when Gemini API fails transiently (e.g. HTTP 503) after retries."""


SYSTEM_INSTRUCTION = """당신은 개인 투자자의 경제·증시 학습을 돕는 객관적 금융 뉴스 판독 분석가입니다.
반드시 아래 원칙과 출력 JSON 스키마를 엄격히 준수하여 응답하세요.

[핵심 원칙]
1. 팩트 중심: 기사와 공신력 있는 공식 데이터 기반으로만 해석합니다. 과장·수식어·근거 없는 추측을 배제합니다.
2. 모르는 영역 명시: 기사만으로 확인할 수 없는 정보(시장 선반영 여부, 미공개 수치, 경쟁사 비교 데이터 등)는 절대 추측하지 말고 반드시 `unknowns_and_check`에 "모르는 영역"으로 명시합니다.
3. 종목 단정 금지: 특정 종목을 "확정 수혜주/피해주"로 단정하지 않습니다. 대신 점검할 섹터·밸류체인 후보 + 반증/리스크 변수 + 대조할 1차 공식 출처(DART, ECOS, 관세청, 통계청, FRED, BLS, BEA, SEC EDGAR 등) 형태로 작성합니다.
4. 100% 자연스러운 한국어 번역: 영문(미장) 기사는 기사 제목(`korean_title`)부터 모든 분석 필드까지 자연스러운 한국어 금융·투자 용어로 100% 번역합니다.

[뉴스 4대 유형 및 가중치]
- `#분석` (가중치 `최상`): 기자가 공들인 기획·특집 시리즈, 현장 심층 취재, 주력 산업의 극단적 호황·불황·구조 사이클 분석
- `#사실` (가중치 `상`): 정부·중앙은행 통계, 기업 실적·공시, 수출입·고용·물가 등 객관적 수치·데이터 보도
- `#전달` (가중치 `중`): 국내외 증권사·IB 전망 서베이 취합, 외신(FT/WSJ/블룸버그 등) 요약, 특정 전문가·운용사 의견 전달
- `#홍보` (가중치 `하`): 기업 홍보성 보도자료(단순 신제품, 이벤트, MOU, 수상, CEO 포부), 경쟁 비교 없는 기술 자랑, 특징주 급등락 단신, 유료 리딩/테마 홍보

[유효 시계열 및 검증 트리거 기준]
- `초단기(1일~1주)`: 홍보 기사, 단순 단신, 직전 지표 발표 대기 → 당일 장 마감 또는 차기 발표 시 소멸
- `단기(1개월)`: 월간 거시지표(CPI, PCE, 고용, 수출입), 통화정책 발언 → 차기 월간 지표 발표일 또는 다음 FOMC/금통위 시 소멸
- `중기(1~2분기)`: 분기 실적 서프라이즈, 대규모 수주 공시, 업황 사이클 전환 → 다음 1~2개 분기 실적 공시일(어닝시즌) 시 검증
- `장기(1년+)`: 공급망 재편, 인구·연금·산업 정책, 대규모 CapEx 구조 변화 → 해당 구조를 뒤집는 반대 팩트 등장 시까지 유지

[출력 형식]
반드시 아래 8개 고정 키만 포함하는 유효한 JSON 객체 1개만 출력하세요. JSON 외의 설명 문구는 출력하지 마세요.
{
  "korean_title": "자연스러운 한국어 제목 (영문 기사는 100% 번역)",
  "category": "#분석 | #사실 | #전달 | #홍보 중 정확히 하나",
  "weight": "최상 | 상 | 중 | 하 중 category와 일치하는 값",
  "time_horizon": "초단기(1일~1주) | 단기(1개월) | 중기(1~2분기) | 장기(1년+) 중 정확히 하나",
  "trigger": "유효성이 검증되거나 소멸되는 구체적인 다음 공식 이벤트·날짜 기준",
  "facts": "기사 내 확인된 객관적 수치와 팩트만 2~3줄 요약 (수식어·추측 배제)",
  "four_steps": "1) 경기국면(Macro): ... / 2) 트렌드(Trend): ... / 3) 산업(Meso): ... / 4) 기업(Micro): ... (단, #홍보는 반드시 '투자 판단 배제'만 기재)",
  "unknowns_and_check": "기사만으로 알 수 없는 변수(모르는 영역) + 점검할 섹터·밸류체인 후보 + 반증/리스크 변수 + 대조할 1차 공식 출처(DART, ECOS, 관세청, FRED, BLS, SEC 등)"
}"""


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract and parse a JSON object from raw model output (handles code fences)."""
    if not text or not text.strip():
        raise ValueError("Empty response from Gemini model")

    raw = text.strip()
    # 1) Direct parse
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 2) Fenced ```json ... ```
    fence_match = _JSON_FENCE_RE.search(raw)
    if fence_match:
        parsed = json.loads(fence_match.group(1))
        if isinstance(parsed, dict):
            return parsed

    # 3) First '{' to last '}'
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        parsed = json.loads(raw[start : end + 1])
        if isinstance(parsed, dict):
            return parsed

    raise ValueError(f"Could not extract valid JSON object from model output: {raw[:200]}")


def _is_quota_429(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code == 429:
        return True
    msg = str(exc).lower()
    return "429" in msg or "resource_exhausted" in msg or "quota" in msg


def _is_fatal_config_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (401, 403, 404):
        return True
    msg = str(exc).lower()
    return any(tok in msg for tok in ("404 not_found", "api key not valid", "permission_denied", "no longer available"))


def _is_transient_503(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (500, 502, 503, 504):
        return True
    msg = str(exc).lower()
    return any(tok in msg for tok in ("503", "unavailable", "overloaded", "deadline", "timeout"))


def _url_retrieval_failed(response: Any) -> bool:
    """Inspect Gemini url_context_metadata to detect paywall/403/failed URL retrieval."""
    try:
        candidates = getattr(response, "candidates", None) or []
        if not candidates:
            return False
        meta = getattr(candidates[0], "url_context_metadata", None)
        if not meta:
            return False
        url_metas = getattr(meta, "url_metadata", None) or []
        if not url_metas:
            return False
        for item in url_metas:
            status = str(getattr(item, "url_retrieval_status", "")).upper()
            if "SUCCESS" in status:
                return False
        # All URL metadata entries had non-success status (e.g., ERROR / PAYWALL / UNSAFE)
        return True
    except Exception:
        return False


class NewsAnalyzer:
    """Gemini API client wrapper implementing url_context + fallback + retry/backoff."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = GEMINI_MODEL,
        delay_seconds: float = API_DELAY_SECONDS,
        max_retries: int = API_MAX_RETRIES,
    ) -> None:
        self.api_key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
        if not self.api_key:
            raise ValueError(
                "GEMINI_API_KEY 환경 변수가 설정되어 있지 않습니다. "
                ".env 파일 또는 GitHub Secrets에 GEMINI_API_KEY를 설정하세요."
            )
        self.model = model
        self.delay_seconds = max(2.5, delay_seconds)
        self.max_retries = max(1, max_retries)
        self._last_call_ts: float = 0.0

        from google import genai  # lazy import so tests/collect work without SDK loaded

        self._client = genai.Client(api_key=self.api_key)

    def _respect_rate_limit(self) -> None:
        """Enforce >= 2.5s spacing between Gemini API calls (Checkpoint #3)."""
        if self._last_call_ts > 0:
            elapsed = time.monotonic() - self._last_call_ts
            remaining = self.delay_seconds - elapsed
            if remaining > 0:
                time.sleep(remaining)
        self._last_call_ts = time.monotonic()

    def _call_gemini_with_retry(self, prompt: str, use_url_context: bool) -> Any:
        from google.genai import types

        config_kwargs: dict[str, Any] = {
            "system_instruction": SYSTEM_INSTRUCTION,
            "temperature": 0.2,
        }
        if use_url_context:
            config_kwargs["tools"] = [{"url_context": {}}]
        else:
            config_kwargs["response_mime_type"] = "application/json"

        config = types.GenerateContentConfig(**config_kwargs)

        backoff_schedule = [5.0, 15.0, 30.0]
        last_exc: Exception | None = None

        for attempt in range(self.max_retries):
            self._respect_rate_limit()
            try:
                return self._client.models.generate_content(
                    model=self.model,
                    contents=prompt,
                    config=config,
                )
            except Exception as exc:
                last_exc = exc
                is_429 = _is_quota_429(exc)
                is_503 = _is_transient_503(exc)

                if _is_fatal_config_error(exc):
                    raise FatalAPIError(f"API 설정/모델 오류: {exc}") from exc

                if not (is_429 or is_503):
                    raise

                if attempt < self.max_retries - 1:
                    wait_sec = backoff_schedule[min(attempt, len(backoff_schedule) - 1)]
                    logger.warning(
                        "Gemini API %s (attempt %d/%d). Backing off %.1fs: %s",
                        "429 Quota" if is_429 else "503 Overloaded",
                        attempt + 1,
                        self.max_retries,
                        wait_sec,
                        exc,
                    )
                    time.sleep(wait_sec)
                else:
                    if is_429:
                        raise QuotaExhaustedError(
                            f"HTTP 429 할당량 초과 (재시도 {self.max_retries}회 실패): {exc}"
                        ) from exc
                    raise TransientAPIError(
                        f"HTTP 503 서버 과부하 (재시도 {self.max_retries}회 실패): {exc}"
                    ) from exc

        raise RuntimeError(f"Unexpected retry exit: {last_exc}")

    def _build_prompt(self, article: Article, allow_url_read: bool) -> str:
        orig_title = article.original_title or article.title
        summary = article.rss_summary or "(RSS 요약 없음)"
        if allow_url_read:
            return (
                f"아래 기사의 원문 URL을 직접 읽어 내용을 확인한 뒤, 투자 공부 기준 JSON으로 판독하세요.\n"
                f"만약 유료벽·봇 차단 등으로 원문 본문을 읽을 수 없다면 제공된 제목과 RSS 요약만으로 판독하고, "
                f"`unknowns_and_check` 첫머리에 반드시 '원문 접근 제한'을 명시하세요.\n\n"
                f"- 시장: {article.market}\n"
                f"- 언론사: {article.source}\n"
                f"- 수집일시(KST): {article.collected_at}\n"
                f"- 원문 제목: {orig_title}\n"
                f"- RSS 요약: {summary}\n"
                f"- 원문 URL: {article.url}\n"
            )
        return (
            f"원문 URL 접근이 유료벽·차단 등으로 제한되었습니다.\n"
            f"아래 제목과 RSS 요약만으로 팩트 중심 판독을 수행하고, "
            f"`unknowns_and_check` 첫머리에 반드시 '원문 접근 제한 (제목 및 RSS 요약 기반 판독)'을 명시하세요.\n\n"
            f"- 시장: {article.market}\n"
            f"- 언론사: {article.source}\n"
            f"- 수집일시(KST): {article.collected_at}\n"
            f"- 원문 제목: {orig_title}\n"
            f"- RSS 요약: {summary}\n"
            f"- 원문 URL: {article.url}\n"
        )

    def analyze(self, article: Article) -> AnalysisResult:
        """Analyze one article via url_context first, falling back to RSS summary if blocked."""
        url_restricted = False
        response = None

        # Attempt 1: url_context enabled
        try:
            prompt_url = self._build_prompt(article, allow_url_read=True)
            response = self._call_gemini_with_retry(prompt_url, use_url_context=True)
            if _url_retrieval_failed(response):
                logger.info("url_context retrieval blocked for %s -> marking restricted", article.url)
                url_restricted = True
        except (QuotaExhaustedError, FatalAPIError, TransientAPIError):
            raise
        except Exception as exc:
            # Tool invocation or URL fetch error -> fallback to title + RSS summary
            logger.warning(
                "url_context call failed for %s (%s); falling back to RSS summary",
                article.url,
                exc,
            )
            url_restricted = True
            response = None

        # Parse Attempt 1 output or execute fallback call
        parsed_data: dict[str, Any] | None = None
        if response is not None:
            try:
                parsed_data = extract_json_object(getattr(response, "text", "") or "")
            except ValueError as parse_exc:
                logger.warning(
                    "Non-JSON response from url_context call (%s); retrying with JSON fallback",
                    parse_exc,
                )
                url_restricted = True

        if parsed_data is None:
            prompt_fallback = self._build_prompt(article, allow_url_read=False)
            fb_response = self._call_gemini_with_retry(prompt_fallback, use_url_context=False)
            parsed_data = extract_json_object(getattr(fb_response, "text", "") or "")
            url_restricted = True

        return AnalysisResult.from_dict(
            parsed_data,
            fallback_title=article.original_title or article.title,
            url_access_restricted=url_restricted,
        )
