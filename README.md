# 📈 투자 공부용 국장·미장 뉴스 판독 파이프라인

매일 아침 한국(국장)·미국(미장) 주요 경제·증시 RSS 뉴스를 자동 수집하고, **Google Gemini API(`url_context` 지원)**로 팩트 중심 판독·번역·구조화한 뒤 **GitHub Pages 모바일 웹 뷰어**로 자동 배포하는 무료 자동화 파이프라인입니다.

---

## ✨ 핵심 기능

- **대칭 RSS 수집 & 2단계 중복 제거:** 한국경제·매일경제(국장)와 CNBC(미장) 피드를 1:1 교차 적재하며, 정규화 URL 일치 및 제목 핵심 키워드 유사도(65% 이상) 중복을 자동 제거합니다.
- **1차 키워드 스크리닝 & 시장 교대 판독:** 금리·CPI·고용·수출입·실적·공시 등 핵심 지표에 가점을, 이벤트·MOU·특징주에 감점을 부여해 직전 완료 시장의 반대 시장(`미장 ↔ 국장`)에서 최고점 기사를 선발합니다.
- **팩트 중심 AI 판독 (`gemini-3.5-flash-lite`):**
  - 4대 유형(`#분석` / `#사실` / `#전달` / `#홍보`) 및 가중치(`최상` / `상` / `중` / `하`) 자동 분류
  - 유효 시계열(`초단기` ~ `장기`)과 검증/소멸 트리거 명시
  - 4단계 사고 연결(`Macro → Trend → Meso → Micro`) 및 모르는 영역·1차 공식 출처(`DART`, `ECOS`, `FRED`, `BLS`, `SEC` 등) 정리
  - 영문 기사는 제목부터 본문 분석까지 자연스러운 한국어 금융 용어로 100% 번역
  - 유료벽·차단 시 제목+RSS 요약으로 자동 폴백하고 `원문 접근 제한` 명시
- **안정성 & 오류 방어:**
  - 당일(KST `yyyy-MM-dd`) 완료 건수 기준 일일 한도(`DAILY_LIMIT=15`) 적용
  - 호출 간 최소 3초 간격 + `429`/`503` 백오프 재시도 + 영구 `429` 발생 시 즉시 중단
  - 오류 행 복구 명령(`reset-errors`) 내장
- **모바일 웹 뷰어 & 선별 옵시디언 내보내기 (`docs/`):**
  - 날짜별 조회(`◀ 이전날` / 드롭다운 / `다음날 ▶`), 5개 탭 필터, 우선순위(등급 내 미장·국장 1:1 교차) ↔ 최신순 정렬, 글자 크기 3단계(`가+`), 다크/라이트 모드
  - 카드별 **1클릭 `[📋 옵시디언 복사]`** + 원하는 기사만 **`+ 담기`로 골라 일괄 복사 / `.md` 저장 / `obsidian://` 앱 바로 열기**
  - 상단 `[▶ 추가 판독]` 버튼으로 GitHub Actions 원격 실행 지원

---

## 🚀 5분 배포 가이드 (GitHub Actions + GitHub Pages)

### 1. GitHub 저장소 생성 및 코드 푸시
GitHub에서 새 저장소(예: `news-study-pipeline`, Public 권장 — 무료 GitHub Pages 지원)를 만든 뒤 이 폴더를 푸시합니다.

```bash
git init
git add .
git commit -m "init: KR/US investment news study pipeline"
git branch -M main
git remote add origin https://github.com/<내-아이디>/news-study-pipeline.git
git push -u origin main
```

### 2. Gemini API 키 등록 (GitHub Secrets)
1. [Google AI Studio](https://aistudio.google.com/apikey)에서 Gemini API 키를 발급받습니다.
2. GitHub 저장소 → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**
   - Name: `GEMINI_API_KEY`
   - Secret: 발급받은 API 키 붙여넣기

> 선택 사항: 같은 화면의 **Variables** 탭에서 `GEMINI_MODEL`(기본 `gemini-3.5-flash-lite`)이나 `DAILY_LIMIT`(기본 `15`)을 코드 수정 없이 변경할 수 있습니다.

### 3. GitHub Pages 활성화 (모바일 웹 뷰어)
1. GitHub 저장소 → **Settings** → **Pages**
2. **Build and deployment** → Source: **Deploy from a branch**
3. Branch: **`main`** / Folder: **`/docs`** 선택 후 **Save**
4. 1~2분 뒤 `https://<내-아이디>.github.io/news-study-pipeline/` 주소로 모바일/PC에서 바로 접속할 수 있습니다!

### 4. 첫 실행 테스트
GitHub 저장소 → **Actions** 탭 → **News Study Pipeline** → **Run workflow** 클릭!
완료되면 `data/articles.csv`(14개 컬럼)와 `docs/data/*.json`이 자동 커밋되며 웹 뷰어에 기사가 표시됩니다.

### 5. (선택) 모바일에서 `[▶ 추가 판독]` 1클릭 연동
웹 뷰어 상단 `[▶ 추가 판독]` 버튼을 눌렀을 때 토큰 없이도 **GitHub Actions에서 직접 실행 ↗** 링크로 바로 이동할 수 있습니다.
앱 내에서 1클릭으로 바로 실행하고 싶다면:
1. GitHub → Settings → Developer settings → Personal access tokens → **Fine-grained tokens** 생성
2. 대상 저장소를 이 저장소 1개로 제한, 권한은 **Actions: Read and write**만 부여
3. 모바일 웹 뷰어 `[▶ 추가 판독]` 모달에 토큰 입력 (토큰은 내 폰 브라우저 `localStorage`에만 저장됩니다)

---

## 💻 로컬 실행 및 테스트

```bash
# 1. 가상환경 생성 및 패키지 설치
python -m venv .venv
.venv\Scripts\activate      # Windows
pip install -r requirements.txt

# 2. 환경 변수 설정
copy .env.example .env      # .env 파일에 GEMINI_API_KEY 입력

# 3. 파이프라인 실행
python -m src.pipeline run                 # RSS 수집 + 판독 + 웹 데이터 생성
python -m src.pipeline collect             # RSS 수집만 (API 호출 없음)
python -m src.pipeline analyze --max-articles 5 --ignore-daily-limit  # 추가 판독 5건
python -m src.pipeline reset-errors        # 오류 행을 미판독으로 복구
python -m src.pipeline build-web           # CSV 및 docs/data/*.json 재생성

# 4. 로컬에서 모바일 웹 뷰어 미리보기
python -m http.server 8000 -d docs
# 브라우저에서 http://localhost:8000 접속
```

---

## 📁 프로젝트 구조

```text
news-study-pipeline/
├── .github/workflows/
│   └── news-pipeline.yml      # 매일 아침 자동 수집·판독 및 수동 추가 판독 워크플로우
├── src/
│   ├── config.py              # 모델명, 한도, RSS 피드, 1차 스크리닝 키워드 설정
│   ├── models.py              # 14개 컬럼 기사 모델 & AI JSON 스키마 검증
│   ├── dedup.py               # URL 정규화 & 제목 65% 유사도 중복 제거
│   ├── screener.py            # 제목+요약 기반 1차 키워드 점수화
│   ├── rss_collector.py       # 국장·미장 대칭 수집 & 1:1 교차 적재
│   ├── analyzer.py            # Gemini url_context 분석, RSS 폴백, 429/503 방어
│   ├── storage.py             # JSON, 14컬럼 CSV, GitHub Pages 날짜별 JSON 생성
│   └── pipeline.py            # CLI 진입점 (run / collect / analyze / reset-errors)
├── docs/                      # GitHub Pages 정적 모바일 웹 뷰어
│   ├── index.html
│   ├── styles.css
│   ├── app.js
│   └── data/                  # 날짜별 판독 결과 JSON (자동 생성)
├── data/                      # 원본 DB JSON & 14개 컬럼 CSV (자동 생성)
├── tests/                     # 핵심 비즈니스 로직 단위 테스트
└── requirements.txt
```
