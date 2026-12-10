"""Data models for news articles and AI analysis outputs."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from typing import Any

from .config import (
    CATEGORY_TO_WEIGHT,
    STATUS_DONE,
    STATUS_ERROR_PREFIX,
    STATUS_PENDING,
    VALID_CATEGORIES,
    VALID_TIME_HORIZONS,
)


def make_article_id(url: str) -> str:
    """Deterministic short ID from canonical article URL."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


@dataclass
class AnalysisResult:
    """Fixed 8-key schema returned by Gemini analysis (Section 2-3)."""

    korean_title: str
    category: str
    weight: str
    time_horizon: str
    trigger: str
    facts: str
    four_steps: str
    unknowns_and_check: str
    url_access_restricted: bool = False

    @classmethod
    def from_dict(
        cls,
        data: dict[str, Any],
        fallback_title: str,
        url_access_restricted: bool = False,
    ) -> "AnalysisResult":
        korean_title = str(data.get("korean_title") or "").strip() or fallback_title

        raw_cat = str(data.get("category") or "").strip()
        if raw_cat and not raw_cat.startswith("#"):
            raw_cat = f"#{raw_cat}"
        category = raw_cat if raw_cat in VALID_CATEGORIES else "#전달"

        # Always align weight strictly with category table in Section 2-1
        weight = CATEGORY_TO_WEIGHT[category]

        raw_horizon = str(data.get("time_horizon") or "").strip()
        time_horizon = _normalize_time_horizon(raw_horizon)

        trigger = str(data.get("trigger") or "").strip() or "차기 공식 발표 시점 확인 필요"
        facts = str(data.get("facts") or "").strip() or "기사 내 핵심 수치 확인 필요"

        four_steps = str(data.get("four_steps") or "").strip()
        if category == "#홍보":
            four_steps = "투자 판단 배제"
        elif not four_steps:
            four_steps = "기사 내 정보만으로 4단계 연결 제한적"

        unknowns = str(data.get("unknowns_and_check") or "").strip()
        if url_access_restricted and "원문 접근 제한" not in unknowns:
            prefix = "[원문 접근 제한: 제목 및 RSS 요약 기반 판독] "
            unknowns = f"{prefix}{unknowns}".strip()
        elif not unknowns:
            unknowns = "기사 외 추가 공식 데이터 대조 필요"

        return cls(
            korean_title=korean_title,
            category=category,
            weight=weight,
            time_horizon=time_horizon,
            trigger=trigger,
            facts=facts,
            four_steps=four_steps,
            unknowns_and_check=unknowns,
            url_access_restricted=url_access_restricted,
        )


def _normalize_time_horizon(raw: str) -> str:
    if raw in VALID_TIME_HORIZONS:
        return raw
    compact = raw.replace(" ", "")
    if "초단기" in compact or "1일" in compact or "1주" in compact:
        return "초단기(1일~1주)"
    if "장기" in compact or "1년" in compact:
        return "장기(1년+)"
    if "중기" in compact or "분기" in compact:
        return "중기(1~2분기)"
    if "단기" in compact or "개월" in compact:
        return "단기(1개월)"
    return "단기(1개월)"


@dataclass
class Article:
    """Full article record covering all 14 spec columns plus internal metadata."""

    # 14 Spec Columns (Section 4)
    collected_at: str  # A: yyyy-MM-dd HH:mm (KST)
    market: str  # B: 국장 | 미장
    source: str  # C: 언론사
    title: str  # D: 원문 제목 -> 판독 완료 시 한국어 번역 제목으로 덮어쓰기
    url: str  # E: 원문 URL
    rss_summary: str  # F: RSS 요약
    status: str = STATUS_PENDING  # G: 미판독 | 완료 | 오류: ...
    category: str = ""  # H: #분석 | #사실 | #전달 | #홍보
    weight: str = ""  # I: 최상 | 상 | 중 | 하
    time_horizon: str = ""  # J: 초단기(1일~1주) | 단기(1개월) | 중기(1~2분기) | 장기(1년+)
    trigger: str = ""  # K: 유효종료(검증) 트리거
    facts: str = ""  # L: 핵심 팩트 요약
    four_steps: str = ""  # M: 4단계 사고 연결
    unknowns_and_check: str = ""  # N: 모르는 영역 & 1차 데이터 검증 포인트

    # Internal metadata (not part of the 14 CSV columns, preserved in JSON)
    id: str = ""
    original_title: str = ""
    published_at: str = ""
    screen_score: int = 0
    url_access_restricted: bool = False
    analyzed_at: str = ""  # yyyy-MM-dd HH:mm (KST)
    analyzed_date: str = ""  # yyyy-MM-dd (KST)

    def __post_init__(self) -> None:
        if not self.id and self.url:
            self.id = make_article_id(self.url)
        if not self.original_title:
            self.original_title = self.title

    @property
    def collected_date(self) -> str:
        """Return yyyy-MM-dd portion of collected_at."""
        return self.collected_at[:10] if len(self.collected_at) >= 10 else ""

    @property
    def is_pending(self) -> bool:
        return self.status == STATUS_PENDING

    @property
    def is_done(self) -> bool:
        return self.status == STATUS_DONE

    @property
    def is_error(self) -> bool:
        return self.status.startswith(STATUS_ERROR_PREFIX)

    def apply_analysis(self, result: AnalysisResult, analyzed_at_kst: str) -> None:
        """Apply completed AI analysis to the article (overwrites title with korean_title)."""
        self.title = result.korean_title
        self.category = result.category
        self.weight = result.weight
        self.time_horizon = result.time_horizon
        self.trigger = result.trigger
        self.facts = result.facts
        self.four_steps = result.four_steps
        self.unknowns_and_check = result.unknowns_and_check
        self.url_access_restricted = result.url_access_restricted
        self.status = STATUS_DONE
        self.analyzed_at = analyzed_at_kst
        self.analyzed_date = analyzed_at_kst[:10]

    def mark_error(self, message: str) -> None:
        clean_msg = " ".join(str(message).split())[:180]
        self.status = f"{STATUS_ERROR_PREFIX} {clean_msg}"

    def reset_to_pending(self) -> None:
        self.status = STATUS_PENDING

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Article":
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)
