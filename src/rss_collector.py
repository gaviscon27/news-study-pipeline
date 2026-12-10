"""RSS collection with symmetric KR/US interleaving and deduplication (Section 3, Step 1)."""

from __future__ import annotations

import html
import logging
import re
from datetime import datetime
from typing import Iterable

import feedparser
import requests

from .config import (
    KR_FEEDS,
    KST,
    MAX_ITEMS_PER_FEED,
    TITLE_SIMILARITY_THRESHOLD,
    US_FEEDS,
    USER_AGENT_BROWSER,
    USER_AGENT_SHORT,
    FeedSpec,
)
from .dedup import is_similar_title, normalize_url
from .models import Article, make_article_id
from .screener import score_article

logger = logging.getLogger(__name__)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _clean_text(raw: str, max_len: int = 500) -> str:
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    no_tags = _HTML_TAG_RE.sub(" ", unescaped)
    cleaned = _WS_RE.sub(" ", no_tags).strip()
    if len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _fetch_feed_xml(feed: FeedSpec, timeout: int = 15) -> bytes | None:
    """Fetch RSS XML with automatic User-Agent fallback for 403 defenses."""
    ua_order = (
        [USER_AGENT_BROWSER, USER_AGENT_SHORT]
        if feed.prefer_browser_ua
        else [USER_AGENT_SHORT, USER_AGENT_BROWSER]
    )
    last_error: str = ""
    for ua in ua_order:
        headers = {
            "User-Agent": ua,
            "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        }
        try:
            resp = requests.get(feed.url, headers=headers, timeout=timeout)
            if resp.status_code == 200 and resp.content:
                return resp.content
            last_error = f"HTTP {resp.status_code}"
        except requests.RequestException as exc:
            last_error = str(exc)
    logger.warning("RSS fetch failed for [%s] %s: %s", feed.market, feed.source, last_error)
    return None


def _extract_published_kst(entry: dict) -> str:
    parsed_tm = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed_tm:
        try:
            # feedparser returns UTC struct_time
            dt_utc = datetime(*parsed_tm[:6], tzinfo=ZoneInfo_UTC)
            return dt_utc.astimezone(KST).strftime("%Y-%m-%d %H:%M")
        except Exception:
            pass
    return ""


# Local UTC helper without extra imports
from datetime import timezone as _dt_tz

ZoneInfo_UTC = _dt_tz.utc


def fetch_feed_articles(feed: FeedSpec, collected_at_kst: str) -> list[Article]:
    """Fetch and parse up to MAX_ITEMS_PER_FEED items from a single RSS feed."""
    raw_xml = _fetch_feed_xml(feed)
    if not raw_xml:
        return []

    parsed = feedparser.parse(raw_xml)
    results: list[Article] = []
    for entry in parsed.entries[:MAX_ITEMS_PER_FEED]:
        raw_url = entry.get("link") or ""
        norm_url = normalize_url(raw_url)
        raw_title = _clean_text(entry.get("title") or "", max_len=240)
        if not norm_url or not raw_title:
            continue

        raw_summary = entry.get("summary") or entry.get("description") or ""
        summary = _clean_text(raw_summary, max_len=500)
        published_at = _extract_published_kst(entry)

        article = Article(
            id=make_article_id(norm_url),
            collected_at=collected_at_kst,
            market=feed.market,
            source=feed.source,
            title=raw_title,
            original_title=raw_title,
            url=norm_url,
            rss_summary=summary,
            published_at=published_at,
            screen_score=score_article(raw_title, summary),
        )
        results.append(article)

    logger.info("Fetched %d items from [%s] %s", len(results), feed.market, feed.source)
    return results


def _interleave_lists(list_a: list[Article], list_b: list[Article]) -> list[Article]:
    """Interleave KR 1 -> US 1 -> KR 1 -> US 1 to keep market balance."""
    out: list[Article] = []
    max_len = max(len(list_a), len(list_b))
    for i in range(max_len):
        if i < len(list_a):
            out.append(list_a[i])
        if i < len(list_b):
            out.append(list_b[i])
    return out


def _interleave_by_source(feed_batches: list[list[Article]]) -> list[Article]:
    """Round-robin across feeds within the same market so one publisher doesn't dominate."""
    out: list[Article] = []
    if not feed_batches:
        return out
    max_len = max(len(b) for b in feed_batches)
    for i in range(max_len):
        for batch in feed_batches:
            if i < len(batch):
                out.append(batch[i])
    return out


def collect_new_articles(
    existing_articles: Iterable[Article],
    kr_feeds: list[FeedSpec] = KR_FEEDS,
    us_feeds: list[FeedSpec] = US_FEEDS,
    similarity_threshold: float = TITLE_SIMILARITY_THRESHOLD,
) -> list[Article]:
    """Collect KR & US RSS feeds, deduplicate, and return interleaved new articles."""
    now_kst = datetime.now(KST).strftime("%Y-%m-%d %H:%M")

    existing_urls: set[str] = set()
    existing_titles: list[str] = []
    for a in existing_articles:
        existing_urls.add(normalize_url(a.url))
        if a.title:
            existing_titles.append(a.title)
        if a.original_title and a.original_title != a.title:
            existing_titles.append(a.original_title)

    kr_batches = [fetch_feed_articles(f, now_kst) for f in kr_feeds]
    us_batches = [fetch_feed_articles(f, now_kst) for f in us_feeds]

    kr_candidates = _interleave_by_source(kr_batches)
    us_candidates = _interleave_by_source(us_batches)

    # Deduplicate each market pool separately before KR <-> US interleaving
    def filter_unique(candidates: list[Article]) -> list[Article]:
        accepted: list[Article] = []
        for item in candidates:
            if item.url in existing_urls:
                continue
            if any(
                is_similar_title(item.original_title, et, similarity_threshold)
                for et in existing_titles
            ):
                continue
            existing_urls.add(item.url)
            existing_titles.append(item.original_title)
            accepted.append(item)
        return accepted

    unique_kr = filter_unique(kr_candidates)
    unique_us = filter_unique(us_candidates)

    interleaved = _interleave_lists(unique_kr, unique_us)
    logger.info(
        "Collected %d new unique articles (KR: %d, US: %d)",
        len(interleaved),
        len(unique_kr),
        len(unique_us),
    )
    return interleaved
