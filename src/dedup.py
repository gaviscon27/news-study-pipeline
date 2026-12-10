"""URL normalization and title similarity deduplication (Section 3, Steps 1 & 2)."""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from .config import TITLE_SIMILARITY_THRESHOLD
from .models import Article

# Tracking parameters stripped during URL canonicalization
_TRACKING_PARAM_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "ref", "source")

# Common low-information tokens removed before title similarity comparison
_STOPWORDS = {
    # English
    "the", "a", "an", "and", "or", "for", "of", "to", "in", "on", "at", "by",
    "with", "from", "as", "is", "are", "was", "were", "be", "been", "this",
    "that", "it", "its", "after", "before", "over", "into", "about", "says",
    "say", "here", "what", "why", "how", "will", "new", "more", "most", "up",
    "down", "out", "amid",
    # Korean press boilerplate / particles
    "종합", "속보", "단독", "특징주", "영상", "포토", "기자", "뉴스", "오늘",
    "올해", "내년", "지난해", "이번", "관련", "통해", "대한", "위해", "따라",
    "것으로", "있는", "했다", "한다", "된다", "됐다", "에서", "으로", "까지",
}

_BRACKET_TAG_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)|【[^】]*】")
_TOKEN_RE = re.compile(r"[a-z0-9]+|[가-힣]{2,}")

# Korean common trailing postpositions to strip for better token matching
_KO_PARTICLE_RE = re.compile(
    r"(에서는|으로는|에서도|까지는|부터는|이라며|이라고|에서|으로|에게|까지|부터|보다|처럼|만큼|하고|이나|이며|은|는|이|가|을|를|의|에|도|로|와|과|만)$"
)


def normalize_url(url: str) -> str:
    """Canonicalize URL by removing tracking query params, fragments, and trailing slash."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not any(k.lower().startswith(p) for p in _TRACKING_PARAM_PREFIXES)
    ]
    clean_path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower() or "https",
            parsed.netloc.lower(),
            clean_path,
            "",
            urlencode(query_pairs),
            "",
        )
    )


def tokenize_title(title: str) -> set[str]:
    """Extract normalized core keywords from Korean or English titles."""
    if not title:
        return set()
    cleaned = _BRACKET_TAG_RE.sub(" ", title.lower())
    raw_tokens = _TOKEN_RE.findall(cleaned)
    tokens: set[str] = set()
    for tok in raw_tokens:
        if len(tok) <= 1:
            continue
        if re.match(r"^[가-힣]+$", tok) and len(tok) >= 3:
            stripped = _KO_PARTICLE_RE.sub("", tok)
            if len(stripped) >= 2:
                tok = stripped
        if tok in _STOPWORDS:
            continue
        tokens.add(tok)
    return tokens


def title_similarity(title_a: str, title_b: str) -> float:
    """Compute keyword overlap similarity in [0.0, 1.0].

    Uses overlap coefficient weighted against Jaccard so closely matching
    short/long headlines covering the same news event are reliably caught.
    """
    tokens_a = tokenize_title(title_a)
    tokens_b = tokenize_title(title_b)
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = len(tokens_a & tokens_b)
    if intersection == 0:
        return 0.0
    min_len = min(len(tokens_a), len(tokens_b))
    overlap = intersection / min_len
    union = len(tokens_a | tokens_b)
    jaccard = intersection / union
    # Require at least 2 shared keywords unless both titles are very short (<=2 tokens)
    if intersection < 2 and min_len > 2:
        return jaccard
    # Combine overlap and Jaccard (overlap dominates when one title has extra sub-clause)
    return 0.7 * overlap + 0.3 * jaccard


def is_similar_title(
    title_a: str,
    title_b: str,
    threshold: float = TITLE_SIMILARITY_THRESHOLD,
) -> bool:
    """Return True if two titles refer to the same issue (>= 65% similarity)."""
    return title_similarity(title_a, title_b) >= threshold


def cleanup_pending_queue(
    articles: list[Article],
    threshold: float = TITLE_SIMILARITY_THRESHOLD,
) -> tuple[list[Article], int]:
    """Remove duplicate pending articles matching DONE articles or earlier PENDING ones.

    Implements Section 3 Step 2 ("유사 대기열 정리"):
    - Keep all DONE and ERROR articles intact.
    - For PENDING articles (evaluated from highest score / earliest collected),
      drop any article whose title (or original_title) is >= threshold similar
      to any DONE article or any already-kept PENDING article.
    """
    done_titles: list[str] = []
    for a in articles:
        if a.is_done:
            if a.title:
                done_titles.append(a.title)
            if a.original_title and a.original_title != a.title:
                done_titles.append(a.original_title)

    kept_non_pending: list[Article] = [a for a in articles if not a.is_pending]
    pending_articles: list[Article] = [a for a in articles if a.is_pending]

    # Prefer keeping higher-scored pending items when duplicates exist
    pending_sorted = sorted(
        pending_articles,
        key=lambda a: (-a.screen_score, a.collected_at),
    )

    kept_pending: list[Article] = []
    kept_pending_titles: list[str] = []
    removed_count = 0

    for item in pending_sorted:
        candidate_titles = [item.original_title or item.title]
        if item.title and item.title not in candidate_titles:
            candidate_titles.append(item.title)

        dup_with_done = any(
            is_similar_title(ct, dt, threshold)
            for ct in candidate_titles
            for dt in done_titles
        )
        if dup_with_done:
            removed_count += 1
            continue

        dup_with_pending = any(
            is_similar_title(ct, pt, threshold)
            for ct in candidate_titles
            for pt in kept_pending_titles
        )
        if dup_with_pending:
            removed_count += 1
            continue

        kept_pending.append(item)
        kept_pending_titles.extend(candidate_titles)

    # Preserve original chronological order roughly by combining & sorting by collected_at
    combined = kept_non_pending + kept_pending
    return combined, removed_count
