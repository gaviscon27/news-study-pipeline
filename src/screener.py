"""1st-pass keyword screening before LLM analysis (Section 3, Step 2)."""

from __future__ import annotations

from .config import (
    HIGH_POSITIVE_KEYWORDS,
    MEDIUM_POSITIVE_KEYWORDS,
    NEGATIVE_KEYWORDS,
)
from .models import Article


def score_article(title: str, rss_summary: str = "") -> int:
    """Score an article using title + RSS summary keywords.

    Title matches receive 1.5x weight (rounded) compared to RSS summary matches,
    prioritizing #분석/#사실 candidates and penalizing #홍보 noise.
    """
    title_l = (title or "").lower()
    summary_l = (rss_summary or "").lower()

    score = 0

    for kw, weight in HIGH_POSITIVE_KEYWORDS.items():
        if kw in title_l:
            score += int(round(weight * 1.5))
        elif kw in summary_l:
            score += weight

    for kw, weight in MEDIUM_POSITIVE_KEYWORDS.items():
        if kw in title_l:
            score += int(round(weight * 1.5))
        elif kw in summary_l:
            score += weight

    for kw, penalty in NEGATIVE_KEYWORDS.items():
        if kw in title_l:
            score += int(round(penalty * 1.5))
        elif kw in summary_l:
            score += penalty

    # Small bonus if headline contains concrete numeric figures (%, $, 조, 억, bp)
    if any(ch.isdigit() for ch in title_l) and any(
        unit in title_l for unit in ("%", "조", "억", "bp", "billion", "million", "trillion", "$")
    ):
        score += 3

    return score


def score_pending_articles(articles: list[Article]) -> None:
    """Update screen_score in-place for all pending articles."""
    for article in articles:
        if article.is_pending:
            article.screen_score = score_article(
                article.original_title or article.title,
                article.rss_summary,
            )
