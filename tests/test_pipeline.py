"""Comprehensive unit tests for KR/US investment news analysis pipeline."""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from src.analyzer import QuotaExhaustedError, extract_json_object
from src.config import CSV_COLUMNS_14, STATUS_DONE, STATUS_PENDING
from src.dedup import cleanup_pending_queue, is_similar_title, normalize_url
from src.models import AnalysisResult, Article
from src.pipeline import (
    count_done_for_date,
    get_last_done_market,
    select_next_pending_article,
    step_analyze,
)
from src.screener import score_article
from src.storage import (
    export_csv_14_columns,
    export_web_data,
    load_articles,
    reset_error_articles,
    save_articles_json,
)


class TestDedupAndScreening(unittest.TestCase):
    def test_normalize_url_strips_tracking(self) -> None:
        u1 = "https://www.cnbc.com/2026/12/10/fed-cpi.html?utm_source=rss&utm_medium=feed#top"
        u2 = "https://www.cnbc.com/2026/12/10/fed-cpi.html/"
        self.assertEqual(normalize_url(u1), normalize_url(u2))

    def test_title_similarity_catches_duplicates(self) -> None:
        t1 = "미국 11월 소비자물가(CPI) 전년비 2.7% 상승…연준 금리 인하 속도 조절"
        t2 = "[속보] 미국 11월 소비자물가 CPI 2.7% 상승, 연준 금리 인하 속도 조절"
        t3 = "삼성전자 HBM4 양산 라인 증설 투자 발표"
        self.assertTrue(is_similar_title(t1, t2, threshold=0.65))
        self.assertFalse(is_similar_title(t1, t3, threshold=0.65))

    def test_cleanup_pending_removes_dups_against_done_and_pending(self) -> None:
        done = Article(
            collected_at="2026-12-10 06:00",
            market="미장",
            source="CNBC",
            title="연준 12월 FOMC 기준금리 25bp 인하 결정",
            original_title="Fed cuts interest rates by 25 bps at December FOMC meeting",
            url="https://example.com/1",
            rss_summary="",
            status=STATUS_DONE,
        )
        p_dup_done = Article(
            collected_at="2026-12-10 06:10",
            market="미장",
            source="CNBC Finance",
            title="Fed cuts interest rates by 25 bps in December FOMC meeting",
            url="https://example.com/2",
            rss_summary="",
            screen_score=10,
        )
        p_keep = Article(
            collected_at="2026-12-10 06:11",
            market="국장",
            source="한국경제",
            title="한국 12월 수출 전년비 12% 증가 반도체 호조",
            url="https://example.com/3",
            rss_summary="",
            screen_score=12,
        )
        p_dup_pending = Article(
            collected_at="2026-12-10 06:12",
            market="국장",
            source="매일경제",
            title="12월 한국 수출 12% 증가 반도체 수출 호조",
            url="https://example.com/4",
            rss_summary="",
            screen_score=8,
        )

        cleaned, removed = cleanup_pending_queue([done, p_dup_done, p_keep, p_dup_pending])
        self.assertEqual(removed, 2)
        kept_urls = {a.url for a in cleaned}
        self.assertEqual(kept_urls, {"https://example.com/1", "https://example.com/3"})

    def test_screener_prioritizes_macro_and_penalizes_pr(self) -> None:
        macro_score = score_article(
            "미국 11월 CPI 2.7% 기록…FOMC 기준금리 경로 촉각",
            "연준 물가 지표와 고용 데이터 발표 예정",
        )
        relay_score = score_article(
            "월가 주요 IB, 내년 S&P500 목표가 상향 전망",
            "골드만삭스 애널리스트 컨센서스 요약",
        )
        pr_score = score_article(
            "[특징주] A사 신제품 출시 및 MOU 체결 기념 할인 이벤트",
            "수상 기념 무료 프로모션 진행",
        )
        self.assertGreater(macro_score, relay_score)
        self.assertGreater(relay_score, pr_score)
        self.assertLess(pr_score, 0)


class TestAnalysisAndOrchestration(unittest.TestCase):
    def test_extract_json_handles_code_fence(self) -> None:
        raw = 'Here is the analysis:\n```json\n{"korean_title": "테스트", "category": "#사실"}\n```'
        parsed = extract_json_object(raw)
        self.assertEqual(parsed["korean_title"], "테스트")
        self.assertEqual(parsed["category"], "#사실")

    def test_analysis_result_enforces_pr_rule_and_restricted_flag(self) -> None:
        res_pr = AnalysisResult.from_dict(
            {
                "korean_title": "단순 신제품 출시 행사",
                "category": "#홍보",
                "weight": "최상",  # wrong weight should be corrected to 하
                "time_horizon": "초단기(1일~1주)",
                "trigger": "당일 장 마감",
                "facts": "신제품 공개",
                "four_steps": "임의 내용",
                "unknowns_and_check": "매출 기여도 불명",
            },
            fallback_title="원제",
            url_access_restricted=True,
        )
        self.assertEqual(res_pr.weight, "하")
        self.assertEqual(res_pr.four_steps, "투자 판단 배제")
        self.assertIn("원문 접근 제한", res_pr.unknowns_and_check)

    def test_today_only_quota_and_market_alternation(self) -> None:
        # 20 articles DONE yesterday must NOT block today's quota (Checkpoint #2)
        yesterday_done = [
            Article(
                collected_at="2026-12-09 07:00",
                market="국장",
                source="한국경제",
                title=f"어제 기사 {i}",
                url=f"https://example.com/old/{i}",
                rss_summary="",
                status=STATUS_DONE,
                analyzed_at="2026-12-09 07:05",
                analyzed_date="2026-12-09",
            )
            for i in range(20)
        ]
        self.assertEqual(count_done_for_date(yesterday_done, "2026-12-10"), 0)

        p_kr_hi = Article(
            collected_at="2026-12-10 06:30",
            market="국장",
            source="한국경제",
            title="한국은행 기준금리 결정",
            url="https://example.com/kr1",
            rss_summary="",
            screen_score=20,
        )
        p_us_hi = Article(
            collected_at="2026-12-10 06:31",
            market="미장",
            source="CNBC",
            title="US CPI rises",
            url="https://example.com/us1",
            rss_summary="",
            screen_score=18,
        )
        # First selection when nothing done today -> 미장
        first = select_next_pending_article([p_kr_hi, p_us_hi], last_market=None)
        self.assertEqual(first.market, "미장")
        # After 미장 -> 국장
        second = select_next_pending_article([p_kr_hi, p_us_hi], last_market="미장")
        self.assertEqual(second.market, "국장")

    def test_quota_429_breaks_immediately_without_flooding_errors(self) -> None:
        articles = [
            Article(
                collected_at="2026-12-10 06:30",
                market="미장" if i % 2 == 0 else "국장",
                source="Test",
                title=f"Pending article {i}",
                url=f"https://example.com/q/{i}",
                rss_summary="",
                screen_score=10 - i,
            )
            for i in range(5)
        ]
        fake_analyzer = MagicMock()
        fake_analyzer.analyze.side_effect = QuotaExhaustedError("429 quota exceeded")

        summary = step_analyze(articles, analyzer=fake_analyzer, daily_limit=15, max_per_run=5)
        self.assertEqual(summary["stopped_quota"], 1)
        self.assertEqual(summary["errors"], 0)
        self.assertEqual(fake_analyzer.analyze.call_count, 1)
        # All 5 articles remain PENDING instead of flooded with ERROR
        self.assertTrue(all(a.is_pending for a in articles))


class TestStorageAndRecovery(unittest.TestCase):
    def test_14_column_csv_web_export_and_error_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            json_path = tmp_path / "articles.json"
            csv_path = tmp_path / "articles.csv"
            docs_data = tmp_path / "docs_data"
            manifest_path = docs_data / "manifest.json"

            a_done = Article(
                collected_at="2026-12-10 07:00",
                market="미장",
                source="CNBC Economy",
                title="미국 11월 CPI 2.7% 기록",
                original_title="US November CPI hits 2.7%",
                url="https://example.com/a1",
                rss_summary="Inflation summary",
                status=STATUS_DONE,
                category="#사실",
                weight="상",
                time_horizon="단기(1개월)",
                trigger="차기 12월 CPI 발표일",
                facts="헤드라인 CPI 전년비 2.7%.",
                four_steps="1) 경기국면(Macro): 디스인플레이션 둔화 / 2) 트렌드(Trend): 고금리 장기화 / 3) 산업(Meso): 금융·필수소비재 / 4) 기업(Micro): 마진 방어력 점검",
                unknowns_and_check="세부 주거비 지연 반영 여부 확인 필요 (BLS 공식 발표)",
                analyzed_at="2026-12-10 07:02",
                analyzed_date="2026-12-10",
            )
            a_err = Article(
                collected_at="2026-12-10 07:05",
                market="국장",
                source="한국경제",
                title="오류난 기사",
                url="https://example.com/a2",
                rss_summary="",
            )
            a_err.mark_error("HTTP 503 overloaded")

            save_articles_json([a_done, a_err], json_path)
            reloaded = load_articles(json_path)
            self.assertEqual(len(reloaded), 2)

            export_csv_14_columns(reloaded, csv_path)
            with csv_path.open("r", encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
            expected_headers = [kr for _, kr in CSV_COLUMNS_14]
            self.assertEqual(len(rows[0]), 14)
            self.assertEqual(rows[0], expected_headers)
            self.assertEqual(len(rows), 3)  # header + 2 articles

            manifest = export_web_data(reloaded, docs_data, manifest_path, today_kst="2026-12-10")
            self.assertEqual(manifest["today_done"], 1)
            self.assertEqual(manifest["total_error"], 1)
            self.assertTrue((docs_data / "2026-12-10.json").exists())

            shard = json.loads((docs_data / "2026-12-10.json").read_text(encoding="utf-8"))
            self.assertEqual(len(shard["articles"]), 1)
            self.assertEqual(shard["articles"][0]["category"], "#사실")

            # Reset error back to PENDING (Checkpoint #4)
            reset_cnt = reset_error_articles(reloaded)
            self.assertEqual(reset_cnt, 1)
            self.assertTrue(any(a.url == "https://example.com/a2" and a.status == STATUS_PENDING for a in reloaded))


if __name__ == "__main__":
    unittest.main()
