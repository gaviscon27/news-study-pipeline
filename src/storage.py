"""Persistence layer: canonical JSON, 14-column CSV, and GitHub Pages static JSON."""

from __future__ import annotations

import csv
import json
import logging
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import (
    ARTICLES_CSV_PATH,
    ARTICLES_JSON_PATH,
    CSV_COLUMNS_14,
    DATA_DIR,
    DOCS_DATA_DIR,
    KST,
    MANIFEST_JSON_PATH,
)
from .models import Article

logger = logging.getLogger(__name__)


def load_articles(path: Path = ARTICLES_JSON_PATH) -> list[Article]:
    """Load all persisted articles from canonical JSON store."""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        return [Article.from_dict(item) for item in raw if isinstance(item, dict)]
    except Exception as exc:
        logger.error("Failed to load %s: %s", path, exc)
        return []


def save_articles_json(
    articles: list[Article],
    path: Path = ARTICLES_JSON_PATH,
) -> None:
    """Save canonical JSON sorted by collected_at descending."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(articles, key=lambda a: (a.collected_at, a.id), reverse=True)
    payload = [a.to_dict() for a in ordered]
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def export_csv_14_columns(
    articles: list[Article],
    path: Path = ARTICLES_CSV_PATH,
) -> None:
    """Export exact 14-column CSV matching Section 4 (UTF-8 with BOM for Excel)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(articles, key=lambda a: (a.collected_at, a.id), reverse=True)
    headers = [kr_name for _, kr_name in CSV_COLUMNS_14]
    attr_names = [attr for attr, _ in CSV_COLUMNS_14]

    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for article in ordered:
            row = [getattr(article, attr, "") for attr in attr_names]
            writer.writerow(row)


def export_web_data(
    articles: list[Article],
    docs_data_dir: Path = DOCS_DATA_DIR,
    manifest_path: Path = MANIFEST_JSON_PATH,
    today_kst: str | None = None,
) -> dict[str, Any]:
    """Export per-date JSON shards and manifest.json for the static GitHub Pages viewer."""
    docs_data_dir.mkdir(parents=True, exist_ok=True)
    now_dt = datetime.now(KST)
    today_str = today_kst or now_dt.strftime("%Y-%m-%d")

    # Group completed articles by display date (analyzed_date if done, else collected_date)
    by_date_done: dict[str, list[Article]] = defaultdict(list)
    stats_by_date: dict[str, dict[str, int]] = defaultdict(
        lambda: {"done": 0, "done_no_pr": 0, "kr": 0, "us": 0, "pending": 0, "error": 0}
    )

    for a in articles:
        if a.is_done:
            day = a.analyzed_date or a.collected_date or today_str
            by_date_done[day].append(a)
            stats_by_date[day]["done"] += 1
            if a.category != "#홍보":
                stats_by_date[day]["done_no_pr"] += 1
            if a.market == "국장":
                stats_by_date[day]["kr"] += 1
            elif a.market == "미장":
                stats_by_date[day]["us"] += 1
        elif a.is_pending:
            day = a.collected_date or today_str
            stats_by_date[day]["pending"] += 1
        elif a.is_error:
            day = a.collected_date or today_str
            stats_by_date[day]["error"] += 1

    # Write per-date shard files for all dates that have completed articles
    available_dates = sorted(by_date_done.keys(), reverse=True)
    for day in available_dates:
        day_articles = sorted(
            by_date_done[day],
            key=lambda a: (a.collected_at, a.analyzed_at),
            reverse=True,
        )
        shard_payload = {
            "date": day,
            "updated_at": now_dt.strftime("%Y-%m-%d %H:%M"),
            "counts": stats_by_date[day],
            "articles": [
                {
                    "id": a.id,
                    "collected_at": a.collected_at,
                    "analyzed_at": a.analyzed_at,
                    "market": a.market,
                    "source": a.source,
                    "title": a.title,
                    "original_title": a.original_title,
                    "url": a.url,
                    "rss_summary": a.rss_summary,
                    "category": a.category,
                    "weight": a.weight,
                    "time_horizon": a.time_horizon,
                    "trigger": a.trigger,
                    "facts": a.facts,
                    "four_steps": a.four_steps,
                    "unknowns_and_check": a.unknowns_and_check,
                    "url_access_restricted": a.url_access_restricted,
                }
                for a in day_articles
            ],
        }
        shard_path = docs_data_dir / f"{day}.json"
        shard_path.write_text(
            json.dumps(shard_payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # Remove stale date shards if any date no longer exists
    valid_filenames = {"manifest.json"} | {f"{d}.json" for d in available_dates}
    for existing_file in docs_data_dir.glob("*.json"):
        if existing_file.name not in valid_filenames:
            existing_file.unlink(missing_ok=True)

    total_pending = sum(1 for a in articles if a.is_pending)
    total_error = sum(1 for a in articles if a.is_error)
    today_done = sum(
        1 for a in articles if a.is_done and (a.analyzed_date or a.collected_date) == today_str
    )

    manifest = {
        "updated_at": now_dt.strftime("%Y-%m-%d %H:%M"),
        "today": today_str,
        "today_done": today_done,
        "total_pending": total_pending,
        "total_error": total_error,
        "dates": [
            {
                "date": d,
                "done": stats_by_date[d]["done"],
                "done_no_pr": stats_by_date[d]["done_no_pr"],
                "kr": stats_by_date[d]["kr"],
                "us": stats_by_date[d]["us"],
            }
            for d in available_dates
        ],
    }
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def save_all(
    articles: list[Article],
    json_path: Path = ARTICLES_JSON_PATH,
    csv_path: Path = ARTICLES_CSV_PATH,
    docs_data_dir: Path = DOCS_DATA_DIR,
    manifest_path: Path = MANIFEST_JSON_PATH,
) -> dict[str, Any]:
    """Persist canonical JSON, 14-column CSV, and GitHub Pages JSON shards atomically."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    save_articles_json(articles, json_path)
    export_csv_14_columns(articles, csv_path)
    return export_web_data(articles, docs_data_dir, manifest_path)


def reset_error_articles(
    articles: list[Article],
    only_date: str | None = None,
) -> int:
    """Revert ERROR articles back to PENDING so they can be retried (Checkpoint #4)."""
    count = 0
    for article in articles:
        if not article.is_error:
            continue
        if only_date and article.collected_date != only_date:
            continue
        article.reset_to_pending()
        count += 1
    return count
