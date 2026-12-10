"""Main CLI orchestrator for the KR/US investment news analysis pipeline.

Subcommands:
  run           Collect RSS -> deduplicate/screen -> analyze (alternating US<->KR) -> build web
  collect       Collect RSS -> deduplicate/screen -> build web (no Gemini API calls)
  analyze       Analyze pending articles only (useful for manual '[▶ 추가 판독]' dispatch)
  reset-errors  Reset '오류: ...' rows back to '미판독' (Checkpoint #4)
  build-web     Rebuild 14-column CSV and docs/data/*.json from data/articles.json
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import datetime, timedelta

from dotenv import load_dotenv

from .analyzer import FatalAPIError, NewsAnalyzer, QuotaExhaustedError, TransientAPIError
from .config import (
    DAILY_LIMIT,
    GEMINI_MODEL,
    KST,
    MAX_PER_RUN,
    PENDING_RETENTION_DAYS,
    RUN_TIMEOUT_SECONDS,
)
from .dedup import cleanup_pending_queue
from .models import Article
from .rss_collector import collect_new_articles
from .screener import score_pending_articles
from .storage import load_articles, reset_error_articles, save_all

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("pipeline")


def get_today_kst() -> str:
    return datetime.now(KST).strftime("%Y-%m-%d")


def count_done_for_date(articles: list[Article], date_str: str) -> int:
    """Count ONLY articles completed on the target date (Checkpoint #2)."""
    return sum(
        1
        for a in articles
        if a.is_done and (a.analyzed_date or a.collected_date) == date_str
    )


def get_last_done_market(articles: list[Article], date_str: str) -> str | None:
    """Return the market ('국장' or '미장') of the most recently completed article today."""
    today_done = [
        a
        for a in articles
        if a.is_done and (a.analyzed_date or a.collected_date) == date_str
    ]
    if not today_done:
        return None
    latest = max(today_done, key=lambda a: (a.analyzed_at or a.collected_at, a.id))
    return latest.market


def select_next_pending_article(
    articles: list[Article],
    last_market: str | None,
) -> Article | None:
    """Pick the highest-scored PENDING article from the opposite market (Section 3, Step 3)."""
    pending = [a for a in articles if a.is_pending]
    if not pending:
        return None

    # Default to '미장' first if nothing completed today yet, otherwise alternate
    preferred_market = "미장" if last_market in (None, "국장") else "국장"
    preferred_pool = [a for a in pending if a.market == preferred_market]
    pool = preferred_pool if preferred_pool else pending

    # Pick highest screening score, tie-break by newest collected_at
    return max(pool, key=lambda a: (a.screen_score, a.collected_at))


def prune_stale_pending(articles: list[Article], retention_days: int = PENDING_RETENTION_DAYS) -> tuple[list[Article], int]:
    """Drop very old unanalyzed PENDING items so the queue stays fresh."""
    cutoff = (datetime.now(KST) - timedelta(days=retention_days)).strftime("%Y-%m-%d")
    kept: list[Article] = []
    pruned = 0
    for a in articles:
        if a.is_pending and a.collected_date and a.collected_date < cutoff:
            pruned += 1
            continue
        kept.append(a)
    return kept, pruned


def step_collect_and_screen(articles: list[Article]) -> list[Article]:
    """Step 1 & 2: RSS collection, dedup, stale pending pruning, screening."""
    new_items = collect_new_articles(articles)
    articles.extend(new_items)

    articles, pruned = prune_stale_pending(articles)
    if pruned:
        logger.info("Pruned %d stale pending items older than %d days", pruned, PENDING_RETENTION_DAYS)

    score_pending_articles(articles)
    articles, removed_dups = cleanup_pending_queue(articles)
    if removed_dups:
        logger.info("Cleaned up %d similar duplicate pending articles", removed_dups)

    return articles


def step_analyze(
    articles: list[Article],
    analyzer: NewsAnalyzer,
    daily_limit: int = DAILY_LIMIT,
    max_per_run: int = MAX_PER_RUN,
    ignore_daily_limit: bool = False,
    timeout_seconds: int = RUN_TIMEOUT_SECONDS,
) -> dict[str, int]:
    """Step 3: Analyze pending articles alternating US<->KR within today's quota."""
    today_str = get_today_kst()
    today_done = count_done_for_date(articles, today_str)

    if ignore_daily_limit:
        target_count = max_per_run
        logger.info(
            "Manual extra run (%s): today_done=%d, analyzing up to %d more articles",
            today_str,
            today_done,
            target_count,
        )
    else:
        logger.info(
            "Today (%s) completed: %d / %d (max_per_run=%d)",
            today_str,
            today_done,
            daily_limit,
            max_per_run,
        )
        if today_done >= daily_limit:
            logger.info("Daily target (%d) already reached for %s. Skipping analysis.", daily_limit, today_str)
            return {"analyzed": 0, "errors": 0, "stopped_quota": 0}
        remaining_daily = daily_limit - today_done
        target_count = min(remaining_daily, max_per_run)
    last_market = get_last_done_market(articles, today_str)

    start_ts = time.monotonic()
    analyzed_count = 0
    error_count = 0
    stopped_quota = 0

    for _ in range(target_count):
        elapsed = time.monotonic() - start_ts
        if elapsed >= timeout_seconds:
            logger.warning("Soft timeout (%.0fs) reached. Stopping safely.", elapsed)
            break

        candidate = select_next_pending_article(articles, last_market)
        if candidate is None:
            logger.info("No pending articles remaining.")
            break

        logger.info(
            "Analyzing [%s | score=%d] %s (%s)",
            candidate.market,
            candidate.screen_score,
            candidate.original_title[:60],
            candidate.source,
        )

        try:
            result = analyzer.analyze(candidate)
            now_kst = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
            candidate.apply_analysis(result, analyzed_at_kst=now_kst)
            last_market = candidate.market
            analyzed_count += 1
            logger.info(
                "  -> DONE [%s | %s | %s] %s",
                result.category,
                result.weight,
                result.time_horizon,
                result.korean_title[:60],
            )
            # Save after each completed item to guarantee zero progress loss
            save_all(articles)
        except QuotaExhaustedError as exc:
            # Checkpoint #3: IMMEDIATELY break on 429 so remaining pending items are NOT flooded with errors
            logger.error("Quota exhausted (HTTP 429). Aborting remaining queue immediately: %s", exc)
            stopped_quota = 1
            break
        except FatalAPIError as exc:
            # Immediately break on 401/403/404 (invalid key or deprecated model) without flooding rows
            logger.error("Fatal API/model error. Aborting remaining queue immediately: %s", exc)
            stopped_quota = 1
            break
        except TransientAPIError as exc:
            logger.error("Transient API error (HTTP 503): %s", exc)
            candidate.mark_error(str(exc))
            error_count += 1
            save_all(articles)
        except Exception as exc:
            logger.exception("Analysis failed for %s: %s", candidate.url, exc)
            candidate.mark_error(str(exc))
            error_count += 1
            save_all(articles)

    return {
        "analyzed": analyzed_count,
        "errors": error_count,
        "stopped_quota": stopped_quota,
    }


def main(argv: list[str] | None = None) -> int:
    load_dotenv()

    parser = argparse.ArgumentParser(
        description="KR/US Investment Study News Analysis Pipeline"
    )
    parser.add_argument(
        "command",
        choices=["run", "collect", "analyze", "reset-errors", "build-web"],
        default="run",
        nargs="?",
        help="Pipeline command to run",
    )
    parser.add_argument(
        "--daily-limit",
        type=int,
        default=DAILY_LIMIT,
        help=f"Daily completed article limit for today (default: {DAILY_LIMIT})",
    )
    parser.add_argument(
        "--max-articles",
        type=int,
        default=MAX_PER_RUN,
        help=f"Maximum articles to analyze in this execution (default: {MAX_PER_RUN})",
    )
    parser.add_argument(
        "--ignore-daily-limit",
        action="store_true",
        help="Ignore daily-limit cap and analyze up to --max-articles more (for '[▶ 추가 판독]')",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=GEMINI_MODEL,
        help=f"Gemini model ID (default: {GEMINI_MODEL})",
    )
    parser.add_argument(
        "--only-today",
        action="store_true",
        help="For reset-errors: only reset errors collected today",
    )

    args = parser.parse_args(argv)
    articles = load_articles()

    if args.command == "build-web":
        manifest = save_all(articles)
        logger.info("Rebuilt CSV and web data. Dates available: %d", len(manifest["dates"]))
        return 0

    if args.command == "reset-errors":
        target_date = get_today_kst() if args.only_today else None
        count = reset_error_articles(articles, only_date=target_date)
        score_pending_articles(articles)
        save_all(articles)
        logger.info("Reset %d error articles back to PENDING.", count)
        return 0

    if args.command == "collect":
        articles = step_collect_and_screen(articles)
        manifest = save_all(articles)
        logger.info(
            "Collect finished. Pending=%d, TodayDone=%d",
            manifest["total_pending"],
            manifest["today_done"],
        )
        return 0

    if args.command == "run":
        articles = step_collect_and_screen(articles)
        save_all(articles)

    # 'run' and 'analyze' proceed to Gemini analysis
    analyzer = NewsAnalyzer(model=args.model)
    summary = step_analyze(
        articles,
        analyzer=analyzer,
        daily_limit=args.daily_limit,
        max_per_run=args.max_articles,
        ignore_daily_limit=args.ignore_daily_limit,
    )
    manifest = save_all(articles)
    logger.info(
        "Pipeline complete | analyzed=%d, errors=%d, quota_stop=%d, today_done=%d, pending=%d",
        summary["analyzed"],
        summary["errors"],
        summary["stopped_quota"],
        manifest["today_done"],
        manifest["total_pending"],
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
