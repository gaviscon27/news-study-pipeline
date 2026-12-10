"""Central configuration for the KR/US investment news analysis pipeline.

All model names, quotas, rate limits, RSS feeds, and screening keywords are
defined here as top-level constants (overridable via environment variables).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

# =============================================================================
# 1. Model & API Runtime Configuration (Checkpoint #3)
# =============================================================================
GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
DAILY_LIMIT: int = int(os.getenv("DAILY_LIMIT", "15"))
MAX_PER_RUN: int = int(os.getenv("MAX_PER_RUN", "15"))
API_DELAY_SECONDS: float = max(2.5, float(os.getenv("API_DELAY_SECONDS", "3.0")))
API_MAX_RETRIES: int = int(os.getenv("API_MAX_RETRIES", "3"))
RUN_TIMEOUT_SECONDS: int = int(os.getenv("RUN_TIMEOUT_SECONDS", "600"))

# Dedup & Retention
TITLE_SIMILARITY_THRESHOLD: float = float(
    os.getenv("TITLE_SIMILARITY_THRESHOLD", "0.65")
)
MAX_ITEMS_PER_FEED: int = int(os.getenv("MAX_ITEMS_PER_FEED", "25"))
PENDING_RETENTION_DAYS: int = int(os.getenv("PENDING_RETENTION_DAYS", "3"))

# Timezone (KST)
KST = ZoneInfo("Asia/Seoul")

# Paths
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
DOCS_DIR = PROJECT_ROOT / "docs"
DOCS_DATA_DIR = DOCS_DIR / "data"
ARTICLES_JSON_PATH = DATA_DIR / "articles.json"
ARTICLES_CSV_PATH = DATA_DIR / "articles.csv"
MANIFEST_JSON_PATH = DOCS_DATA_DIR / "manifest.json"

# =============================================================================
# 2. Symmetric RSS Feeds (KR <-> US)
# =============================================================================
USER_AGENT_SHORT = "Mozilla/5.0"
USER_AGENT_BROWSER = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class FeedSpec:
    market: str  # "국장" or "미장"
    source: str
    url: str
    prefer_browser_ua: bool = False


KR_FEEDS: list[FeedSpec] = [
    FeedSpec("국장", "한국경제 경제", "https://www.hankyung.com/feed/economy", prefer_browser_ua=False),
    FeedSpec("국장", "한국경제 증권", "https://www.hankyung.com/feed/finance", prefer_browser_ua=False),
    FeedSpec("국장", "매일경제 경제", "https://www.mk.co.kr/rss/30100041/", prefer_browser_ua=True),
    FeedSpec("국장", "매일경제 증권", "https://www.mk.co.kr/rss/50200011/", prefer_browser_ua=True),
]

US_FEEDS: list[FeedSpec] = [
    FeedSpec(
        "미장",
        "CNBC Top News",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
        prefer_browser_ua=False,
    ),
    FeedSpec(
        "미장",
        "CNBC Finance",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=10000664",
        prefer_browser_ua=False,
    ),
    FeedSpec(
        "미장",
        "CNBC Economy",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
        prefer_browser_ua=False,
    ),
    FeedSpec(
        "미장",
        "CNBC Investing",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839069",
        prefer_browser_ua=False,
    ),
]

ALL_FEEDS: list[FeedSpec] = KR_FEEDS + US_FEEDS

# =============================================================================
# 3. Domain Enums & 14-Column CSV Specification (Section 4)
# =============================================================================
STATUS_PENDING = "미판독"
STATUS_DONE = "완료"
STATUS_ERROR_PREFIX = "오류:"

VALID_CATEGORIES = ("#분석", "#사실", "#전달", "#홍보")
CATEGORY_TO_WEIGHT = {
    "#분석": "최상",
    "#사실": "상",
    "#전달": "중",
    "#홍보": "하",
}
VALID_WEIGHTS = ("최상", "상", "중", "하")
VALID_TIME_HORIZONS = (
    "초단기(1일~1주)",
    "단기(1개월)",
    "중기(1~2분기)",
    "장기(1년+)",
)

CSV_COLUMNS_14: list[tuple[str, str]] = [
    ("collected_at", "수집일시"),
    ("market", "시장"),
    ("source", "언론사"),
    ("title", "기사 제목"),
    ("url", "원문 URL"),
    ("rss_summary", "RSS 요약"),
    ("status", "판독상태"),
    ("category", "정보유형"),
    ("weight", "가중치"),
    ("time_horizon", "유효시계열"),
    ("trigger", "유효종료(검증) 트리거"),
    ("facts", "핵심 팩트 요약"),
    ("four_steps", "4단계 사고 연결"),
    ("unknowns_and_check", "모르는 영역 & 1차 데이터 검증 포인트"),
]

# =============================================================================
# 4. 1st-Pass Screening Keyword Weights (Section 3, Step 2)
# =============================================================================
# High positive: #분석 / #사실 candidates (macro stats, policy, earnings, structural)
HIGH_POSITIVE_KEYWORDS: dict[str, int] = {
    # Korean
    "금리": 5,
    "기준금리": 6,
    "물가": 5,
    "인플레이션": 5,
    "고용": 5,
    "실업률": 5,
    "수출": 5,
    "수입": 4,
    "무역수지": 5,
    "경상수지": 5,
    "금통위": 6,
    "한국은행": 5,
    "한은": 5,
    "연준": 6,
    "실적": 5,
    "영업이익": 5,
    "매출": 4,
    "가이던스": 6,
    "어닝": 5,
    "공시": 5,
    "수주": 5,
    "설비투자": 6,
    "공급망": 5,
    "관세": 6,
    "심층": 6,
    "기획": 5,
    "특집": 5,
    "분석+": 6,
    "사이클": 5,
    "불황": 5,
    "호황": 5,
    "구조조정": 5,
    "국채": 5,
    "채권금리": 5,
    "환율": 4,
    "반도체": 4,
    "수요": 4,
    "재고": 4,
    "가동률": 5,
    "유상증자": 5,
    "자사주": 4,
    "배당": 4,
    # English
    "cpi": 6,
    "pce": 6,
    "ppi": 5,
    "fomc": 6,
    "gdp": 6,
    "pmi": 5,
    "capex": 6,
    "inflation": 5,
    "interest rate": 6,
    "rate cut": 6,
    "rate hike": 6,
    "federal reserve": 6,
    "fed ": 5,
    "powell": 5,
    "payrolls": 6,
    "jobs report": 6,
    "unemployment": 5,
    "labor market": 5,
    "tariff": 6,
    "tariffs": 6,
    "trade deficit": 5,
    "earnings": 5,
    "revenue": 4,
    "guidance": 6,
    "quarter": 3,
    "supply chain": 5,
    "treasury": 5,
    "yield": 5,
    "bond": 4,
    "recession": 5,
    "semiconductor": 4,
    "data center": 4,
    "sec filing": 6,
    "antitrust": 5,
    "export": 4,
}

# Medium positive: #전달 candidates (brokerage, IB, Wall Street outlook, survey)
MEDIUM_POSITIVE_KEYWORDS: dict[str, int] = {
    # Korean
    "전망": 2,
    "증권사": 2,
    "목표가": 2,
    "목표주가": 2,
    "리포트": 2,
    "외신": 2,
    "월가": 3,
    "골드만": 2,
    "모건스탠리": 2,
    "jp모건": 2,
    "애널리스트": 2,
    "서베이": 3,
    "컨센서스": 3,
    "ib": 2,
    # English
    "outlook": 2,
    "forecast": 2,
    "wall street": 3,
    "analyst": 2,
    "analysts": 2,
    "price target": 2,
    "upgrade": 2,
    "downgrade": 2,
    "goldman sachs": 2,
    "morgan stanley": 2,
    "jpmorgan": 2,
    "survey": 3,
    "consensus": 3,
    "strategist": 2,
}

# Negative penalties: #홍보 / noise / clickbait candidates
NEGATIVE_KEYWORDS: dict[str, int] = {
    # Korean
    "출시": -5,
    "신제품": -5,
    "이벤트": -6,
    "프로모션": -6,
    "할인": -5,
    "mou": -6,
    "업무협약": -6,
    "수상": -6,
    "대상 수상": -7,
    "인증 획득": -5,
    "특징주": -6,
    "급등": -4,
    "급락": -4,
    "상한가": -6,
    "테마주": -6,
    "리딩": -7,
    "캠페인": -6,
    "기념": -5,
    "오픈": -4,
    "팝업": -6,
    "포부": -5,
    "사회공헌": -6,
    "기부": -5,
    "봉사": -6,
    "협약": -5,
    "제휴": -4,
    "박람회": -4,
    "전시회": -4,
    "체험": -5,
    "경품": -7,
    "무료": -4,
    # English
    "promo": -6,
    "promotion": -6,
    "giveaway": -7,
    "sponsored": -8,
    "webinar": -6,
    "award": -5,
    "partnership": -3,
    "celebrates": -5,
    "launches new": -5,
    "unveils": -4,
    "best credit card": -7,
    "mortgage rates today": -4,
    "powerball": -8,
    "mega millions": -8,
    "lottery": -8,
    "celebrity": -6,
    "horoscope": -8,
}
