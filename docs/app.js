/**
 * KR/US Investment News Study Viewer
 * - Date navigation (dropdown + prev/next)
 * - 5 Filter tabs (default: 전체 홍보제외)
 * - Priority sort (#분석 -> #사실 -> #전달 -> #홍보 with 1:1 US<->KR interleaving per tier) & Latest sort
 * - 3-step font size (가+) & Dark/Light theme
 * - Accordion cards with 1-click Obsidian Markdown copy (Section 5-2 exact format)
 * - Selective multi-article Obsidian export (batch copy, .md download, obsidian:// URI)
 * - GitHub Actions workflow_dispatch trigger for '[▶ 추가 판독]'
 */

(() => {
  "use strict";

  const CATEGORY_ORDER = ["#분석", "#사실", "#전달", "#홍보"];
  const FONT_STEPS = ["sm", "md", "lg"];
  const WEEKDAYS_KO = ["일", "월", "화", "수", "목", "금", "토"];

  const STORAGE_KEYS = {
    theme: "news_study_theme",
    font: "news_study_font",
    repo: "news_study_gh_repo",
    pat: "news_study_gh_pat",
  };

  const state = {
    manifest: null,
    dates: [],
    currentDate: "",
    dayArticles: [],
    activeTab: "all_no_pr",
    sortMode: "priority",
    searchQuery: "",
    expandedIds: new Set(),
    selectedArticles: new Map(), // id -> article object (persists across filter/date switches)
    cacheByDate: new Map(),
  };

  // DOM References
  const el = {
    statusMeta: document.getElementById("statusMeta"),
    btnFontSize: document.getElementById("btnFontSize"),
    btnTheme: document.getElementById("btnTheme"),
    btnExtraRun: document.getElementById("btnExtraRun"),
    btnPrevDate: document.getElementById("btnPrevDate"),
    btnNextDate: document.getElementById("btnNextDate"),
    dateSelect: document.getElementById("dateSelect"),
    tabBtns: Array.from(document.querySelectorAll(".tab-btn")),
    sortBtns: Array.from(document.querySelectorAll(".sort-btn")),
    visibleCount: document.getElementById("visibleCount"),
    searchInput: document.getElementById("searchInput"),
    feedContainer: document.getElementById("feedContainer"),
    basketBar: document.getElementById("basketBar"),
    basketCount: document.getElementById("basketCount"),
    btnClearBasket: document.getElementById("btnClearBasket"),
    btnCopySelected: document.getElementById("btnCopySelected"),
    btnDownloadSelected: document.getElementById("btnDownloadSelected"),
    btnOpenObsidian: document.getElementById("btnOpenObsidian"),
    extraRunModal: document.getElementById("extraRunModal"),
    btnCloseModal: document.getElementById("btnCloseModal"),
    inputRepo: document.getElementById("inputRepo"),
    selectRunMode: document.getElementById("selectRunMode"),
    selectMaxArticles: document.getElementById("selectMaxArticles"),
    inputPat: document.getElementById("inputPat"),
    dispatchStatus: document.getElementById("dispatchStatus"),
    linkActionsDirect: document.getElementById("linkActionsDirect"),
    btnTriggerWorkflow: document.getElementById("btnTriggerWorkflow"),
    toast: document.getElementById("toast"),
  };

  let toastTimer = null;

  function showToast(message) {
    el.toast.textContent = message;
    el.toast.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.toast.classList.add("hidden");
    }, 2400);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function getWeekdayKo(dateStr) {
    if (!dateStr || dateStr.length < 10) return "";
    const [y, m, d] = dateStr.slice(0, 10).split("-").map(Number);
    const dt = new Date(y, m - 1, d);
    return WEEKDAYS_KO[dt.getDay()] || "";
  }

  function formatTimePart(collectedAt) {
    if (!collectedAt) return "";
    const parts = collectedAt.split(" ");
    return parts[1] || "";
  }

  // =========================================================================
  // Theme & Font Size (3-step 가+)
  // =========================================================================
  function initPreferences() {
    const savedTheme = localStorage.getItem(STORAGE_KEYS.theme);
    const prefersDark =
      window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    applyTheme(savedTheme || (prefersDark ? "dark" : "light"));

    const savedFont = localStorage.getItem(STORAGE_KEYS.font) || "md";
    applyFont(FONT_STEPS.includes(savedFont) ? savedFont : "md");
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    el.btnTheme.textContent = theme === "dark" ? "☀️" : "🌙";
    localStorage.setItem(STORAGE_KEYS.theme, theme);
  }

  function applyFont(step) {
    document.documentElement.setAttribute("data-font", step);
    const labels = { sm: "가-", md: "가+", lg: "가++" };
    el.btnFontSize.textContent = labels[step] || "가+";
    localStorage.setItem(STORAGE_KEYS.font, step);
  }

  function cycleFontSize() {
    const cur = document.documentElement.getAttribute("data-font") || "md";
    const next = FONT_STEPS[(FONT_STEPS.indexOf(cur) + 1) % FONT_STEPS.length];
    applyFont(next);
    const names = { sm: "작게", md: "보통", lg: "크게" };
    showToast(`글자 크기: ${names[next]}`);
  }

  // =========================================================================
  // Data Fetching
  // =========================================================================
  async function loadManifest() {
    try {
      const res = await fetch(`./data/manifest.json?t=${Date.now()}`, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const manifest = await res.json();
      state.manifest = manifest;
      state.dates = Array.isArray(manifest.dates) ? manifest.dates : [];

      updateHeaderMeta(manifest);
      renderDateOptions();

      if (state.dates.length > 0) {
        await selectDate(state.dates[0].date);
      } else {
        renderEmptyState(
          "아직 판독 완료된 뉴스가 없습니다",
          "GitHub Actions가 실행되거나 로컬에서 파이프라인을 실행하면 날짜별 브리핑이 여기에 표시됩니다."
        );
      }
    } catch (err) {
      console.error("Failed to load manifest:", err);
      el.statusMeta.textContent = "데이터를 불러오지 못했습니다";
      renderEmptyState(
        "데이터 파일을 찾을 수 없습니다",
        "로컬에서 확인 중이라면 `python -m http.server -d docs` 로 실행한 뒤 접속해 주세요."
      );
    }
  }

  function updateHeaderMeta(manifest) {
    const updated = manifest.updated_at || "-";
    const todayDone = manifest.today_done ?? 0;
    const pending = manifest.total_pending ?? 0;
    el.statusMeta.textContent = `업데이트 ${updated} · 오늘 완료 ${todayDone}건 · 대기 ${pending}건`;
  }

  function renderDateOptions() {
    el.dateSelect.innerHTML = "";
    if (state.dates.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "판독 내역 없음";
      el.dateSelect.appendChild(opt);
      el.btnPrevDate.disabled = true;
      el.btnNextDate.disabled = true;
      return;
    }

    for (const item of state.dates) {
      const opt = document.createElement("option");
      opt.value = item.date;
      const dow = getWeekdayKo(item.date);
      opt.textContent = `${item.date} (${dow}) · ${item.done_no_pr ?? item.done}건`;
      el.dateSelect.appendChild(opt);
    }
  }

  function updateDateNavButtons() {
    const idx = state.dates.findIndex((d) => d.date === state.currentDate);
    // dates are sorted descending (index 0 = newest)
    el.btnNextDate.disabled = idx <= 0;
    el.btnPrevDate.disabled = idx === -1 || idx >= state.dates.length - 1;
  }

  async function selectDate(dateStr) {
    if (!dateStr) return;
    state.currentDate = dateStr;
    el.dateSelect.value = dateStr;
    updateDateNavButtons();

    if (state.cacheByDate.has(dateStr)) {
      state.dayArticles = state.cacheByDate.get(dateStr);
      renderFeed();
      return;
    }

    el.feedContainer.innerHTML = `
      <div class="empty-state">
        <div class="spinner" aria-hidden="true"></div>
        <p>${escapeHtml(dateStr)} 리포트를 불러오는 중...</p>
      </div>
    `;

    try {
      const res = await fetch(`./data/${dateStr}.json?t=${Date.now()}`, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const shard = await res.json();
      const articles = Array.isArray(shard.articles) ? shard.articles : [];
      state.cacheByDate.set(dateStr, articles);
      state.dayArticles = articles;
      renderFeed();
    } catch (err) {
      console.error("Failed to load day shard:", err);
      renderEmptyState("해당 날짜 데이터를 불러오지 못했습니다", String(err));
    }
  }

  // =========================================================================
  // Filtering & Sorting (Section 5-1)
  // =========================================================================
  function getFilteredAndSortedArticles() {
    let list = state.dayArticles.slice();

    // 1) Tab filter
    switch (state.activeTab) {
      case "all_no_pr":
        list = list.filter((a) => a.category !== "#홍보");
        break;
      case "core":
        list = list.filter((a) => a.category === "#분석" || a.category === "#사실");
        break;
      case "us":
        list = list.filter((a) => a.market === "미장" && a.category !== "#홍보");
        break;
      case "kr":
        list = list.filter((a) => a.market === "국장" && a.category !== "#홍보");
        break;
      case "all_with_pr":
      default:
        break;
    }

    // 2) Keyword search filter
    const q = state.searchQuery.trim().toLowerCase();
    if (q) {
      list = list.filter((a) => {
        const hay = [
          a.title,
          a.original_title,
          a.source,
          a.facts,
          a.four_steps,
          a.unknowns_and_check,
          a.trigger,
          a.category,
        ]
          .join(" ")
          .toLowerCase();
        return hay.includes(q);
      });
    }

    // 3) Sort
    if (state.sortMode === "latest") {
      list.sort((a, b) => (b.collected_at || "").localeCompare(a.collected_at || ""));
      return list;
    }

    // Priority sort: #분석 -> #사실 -> #전달 -> #홍보
    // Within each tier, 1:1 alternating 미장 <-> 국장 (newest first within each market)
    const result = [];
    for (const cat of CATEGORY_ORDER) {
      const tier = list.filter((a) => a.category === cat);
      if (tier.length === 0) continue;

      const usPool = tier
        .filter((a) => a.market === "미장")
        .sort((a, b) => (b.collected_at || "").localeCompare(a.collected_at || ""));
      const krPool = tier
        .filter((a) => a.market === "국장")
        .sort((a, b) => (b.collected_at || "").localeCompare(a.collected_at || ""));
      const otherPool = tier.filter((a) => a.market !== "미장" && a.market !== "국장");

      const maxLen = Math.max(usPool.length, krPool.length);
      for (let i = 0; i < maxLen; i++) {
        if (i < usPool.length) result.push(usPool[i]);
        if (i < krPool.length) result.push(krPool[i]);
      }
      result.push(...otherPool);
    }
    return result;
  }

  // =========================================================================
  // Rendering
  // =========================================================================
  function getCategoryBadgeClass(cat) {
    if (cat === "#분석") return "badge-cat-analysis";
    if (cat === "#사실") return "badge-cat-fact";
    if (cat === "#전달") return "badge-cat-relay";
    return "badge-cat-pr";
  }

  function renderFourStepsHtml(raw) {
    const text = (raw || "").trim();
    if (!text || text === "투자 판단 배제") {
      return `<p class="report-text">${escapeHtml(text || "투자 판단 배제")}</p>`;
    }

    // Try splitting structured "1) ... / 2) ... / 3) ... / 4) ..." into readable rows
    const parts = text
      .split(/\s*\/\s*(?=[2-4]\)\s*)|\n+/)
      .map((s) => s.trim())
      .filter(Boolean);

    if (parts.length <= 1) {
      return `<p class="report-text">${escapeHtml(text)}</p>`;
    }

    const rowsHtml = parts
      .map((part) => {
        const match = part.match(/^([1-4]\)\s*[^:：]+[:：])\s*(.*)$/);
        if (match) {
          return `<div class="step-row"><span class="step-tag">${escapeHtml(match[1])}</span>${escapeHtml(match[2])}</div>`;
        }
        return `<div class="step-row">${escapeHtml(part)}</div>`;
      })
      .join("");

    return `<div class="steps-list">${rowsHtml}</div>`;
  }

  function renderEmptyState(title, desc) {
    el.visibleCount.textContent = "0건";
    el.feedContainer.innerHTML = `
      <div class="empty-state">
        <h3>${escapeHtml(title)}</h3>
        <p>${escapeHtml(desc)}</p>
      </div>
    `;
  }

  function renderFeed() {
    const items = getFilteredAndSortedArticles();
    el.visibleCount.textContent = `${items.length}건`;

    if (items.length === 0) {
      renderEmptyState(
        "조건에 맞는 기사가 없습니다",
        "다른 탭을 선택하거나 검색어를 지워보세요."
      );
      return;
    }

    const fragment = document.createDocumentFragment();
    for (const article of items) {
      const isExpanded = state.expandedIds.has(article.id);
      const isSelected = state.selectedArticles.has(article.id);
      const isPr = article.category === "#홍보";

      const card = document.createElement("article");
      card.className = `news-card${isExpanded ? " expanded" : ""}${isSelected ? " selected" : ""}${isPr ? " is-pr" : ""}`;
      card.dataset.id = article.id;

      const marketBadgeClass = article.market === "미장" ? "badge-market-us" : "badge-market-kr";
      const marketLabel = article.market === "미장" ? "🇺🇸 미장" : "🇰🇷 국장";
      const catBadgeClass = getCategoryBadgeClass(article.category);
      const timeOnly = formatTimePart(article.collected_at);
      const showOrigTitle =
        article.original_title &&
        article.original_title.trim() !== (article.title || "").trim();

      card.innerHTML = `
        <div class="card-header" role="button" tabindex="0" aria-expanded="${isExpanded}">
          <div class="card-badges-row">
            <div class="badge-group">
              <span class="badge ${marketBadgeClass}">${marketLabel}</span>
              <span class="badge ${catBadgeClass}">${escapeHtml(article.category)} · ${escapeHtml(article.weight)}</span>
              <span class="badge badge-horizon">⏱ ${escapeHtml(article.time_horizon)}</span>
              ${article.url_access_restricted ? `<span class="badge badge-restricted">⚠️ 원문 제한</span>` : ""}
            </div>
            <button
              type="button"
              class="pick-btn${isSelected ? " picked" : ""}"
              data-action="pick"
              aria-pressed="${isSelected}"
              title="옵시디언 내보내기 바구니에 담기"
            >${isSelected ? "✓ 담김" : "+ 담기"}</button>
          </div>

          <div class="card-title-row">
            <h2 class="card-title">${escapeHtml(article.title)}</h2>
            <span class="chevron" aria-hidden="true">▼</span>
          </div>

          <div class="card-meta">
            <span>${escapeHtml(article.source)}</span>
            <span>·</span>
            <span>${escapeHtml(timeOnly || article.collected_at)}</span>
          </div>
        </div>

        <div class="card-body">
          ${showOrigTitle ? `<p class="orig-title">원제: ${escapeHtml(article.original_title)}</p>` : ""}

          <section class="report-section">
            <h3 class="section-label">⏳ 유효 종료(검증) 트리거</h3>
            <div class="trigger-box">${escapeHtml(article.trigger)}</div>
          </section>

          <section class="report-section">
            <h3 class="section-label">📌 핵심 팩트 요약</h3>
            <p class="report-text">${escapeHtml(article.facts)}</p>
          </section>

          <section class="report-section">
            <h3 class="section-label">🧭 4단계 사고 연결 (Macro → Trend → Meso → Micro)</h3>
            ${renderFourStepsHtml(article.four_steps)}
          </section>

          <section class="report-section">
            <h3 class="section-label">🔍 모르는 영역 &amp; 1차 데이터 검증 포인트</h3>
            <p class="report-text">${escapeHtml(article.unknowns_and_check)}</p>
          </section>

          <div class="card-footer-actions">
            <div class="card-action-group">
              <button type="button" class="card-btn obsidian-btn" data-action="copy-one">
                📋 옵시디언 복사
              </button>
              <button type="button" class="card-btn" data-action="pick">
                ${isSelected ? "✓ 선택 해제" : "🟣 골라 담기"}
              </button>
            </div>
            <a
              class="card-btn"
              href="${escapeHtml(article.url)}"
              target="_blank"
              rel="noopener noreferrer"
            >원문 기사 ↗</a>
          </div>
        </div>
      `;

      // Bind events
      const headerEl = card.querySelector(".card-header");
      headerEl.addEventListener("click", (evt) => {
        if (evt.target.closest("[data-action='pick']")) return;
        toggleExpand(article.id, card);
      });
      headerEl.addEventListener("keydown", (evt) => {
        if (evt.key === "Enter" || evt.key === " ") {
          evt.preventDefault();
          toggleExpand(article.id, card);
        }
      });

      card.querySelectorAll("[data-action='pick']").forEach((btn) => {
        btn.addEventListener("click", (evt) => {
          evt.stopPropagation();
          toggleSelectArticle(article);
        });
      });

      card.querySelector("[data-action='copy-one']").addEventListener("click", async (evt) => {
        evt.stopPropagation();
        const md = formatObsidianSingle(article);
        await copyToClipboard(md);
        showToast("옵시디언 마크다운을 복사했습니다");
      });

      fragment.appendChild(card);
    }

    el.feedContainer.innerHTML = "";
    el.feedContainer.appendChild(fragment);
  }

  function toggleExpand(articleId, cardEl) {
    if (state.expandedIds.has(articleId)) {
      state.expandedIds.delete(articleId);
      cardEl.classList.remove("expanded");
      cardEl.querySelector(".card-header").setAttribute("aria-expanded", "false");
    } else {
      state.expandedIds.add(articleId);
      cardEl.classList.add("expanded");
      cardEl.querySelector(".card-header").setAttribute("aria-expanded", "true");
    }
  }

  // =========================================================================
  // Selective Obsidian Basket & Exact Section 5-2 Markdown Formatting
  // =========================================================================
  function toggleSelectArticle(article) {
    if (state.selectedArticles.has(article.id)) {
      state.selectedArticles.delete(article.id);
    } else {
      state.selectedArticles.set(article.id, article);
    }
    updateBasketUI();
    renderFeed();
  }

  function updateBasketUI() {
    const count = state.selectedArticles.size;
    if (count === 0) {
      el.basketBar.classList.add("hidden");
      return;
    }
    el.basketCount.textContent = `선택됨 ${count}건`;
    el.basketBar.classList.remove("hidden");
  }

  function formatObsidianSingle(article) {
    const datePart = (article.collected_at || state.currentDate || "").slice(0, 10);
    const timePart = formatTimePart(article.collected_at) || "00:00";
    const weekday = getWeekdayKo(datePart);
    const marketTag = article.market === "미장" ? "#미장" : "#국장";

    return [
      `### 📰 [${datePart}] ${article.title}`,
      `- **날짜:** [[${datePart}]] (${weekday}) ${timePart}`,
      `- **분류:** ${marketTag} ${article.category} (가중치: ${article.weight}) | ⏱ ${article.time_horizon}`,
      `- **출처:** ${article.source} ([원문 기사](${article.url}))`,
      ``,
      `#### ⏳ 유효 종료(검증) 트리거`,
      `> ${article.trigger}`,
      ``,
      `#### 📌 핵심 팩트 요약`,
      `${article.facts}`,
      ``,
      `#### 🧭 4단계 사고 연결 (Macro → Trend → Meso → Micro)`,
      `${article.four_steps}`,
      ``,
      `#### 🔍 모르는 영역 & 1차 데이터 검증 포인트`,
      `${article.unknowns_and_check}`,
      ``,
      `#### ✍️ 내 메모 & 연결 종목`,
      `- `,
    ].join("\n");
  }

  function formatObsidianBatch(articles, includeFrontmatter = false) {
    const today = state.currentDate || new Date().toISOString().slice(0, 10);
    const blocks = articles.map((a) => formatObsidianSingle(a)).join("\n\n---\n\n");
    if (!includeFrontmatter) {
      return blocks;
    }
    return [
      `---`,
      `date: ${today}`,
      `tags: [투자공부, 뉴스판독]`,
      `count: ${articles.length}`,
      `---`,
      ``,
      `# 📈 [${today}] 선별 투자 뉴스 판독 (${articles.length}건)`,
      ``,
      blocks,
      ``,
    ].join("\n");
  }

  async function copyToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
  }

  function downloadMarkdownFile(filename, content) {
    const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  // =========================================================================
  // GitHub Actions Remote Dispatch Modal ([▶ 추가 판독])
  // =========================================================================
  function detectGithubRepoFromLocation() {
    // Auto-detect from https://<owner>.github.io/<repo>/
    const host = window.location.hostname || "";
    if (host.endsWith(".github.io")) {
      const owner = host.replace(/\.github\.io$/, "");
      const segs = window.location.pathname.split("/").filter(Boolean);
      const repo = segs[0] || `${owner}.github.io`;
      return `${owner}/${repo}`;
    }
    return "";
  }

  function updateActionsDirectLink() {
    const repo = el.inputRepo.value.trim();
    if (repo && repo.includes("/")) {
      el.linkActionsDirect.href = `https://github.com/${repo}/actions/workflows/news-pipeline.yml`;
    } else {
      el.linkActionsDirect.href = "https://github.com";
    }
  }

  function openExtraRunModal() {
    const savedRepo = localStorage.getItem(STORAGE_KEYS.repo) || detectGithubRepoFromLocation();
    const savedPat = localStorage.getItem(STORAGE_KEYS.pat) || "";
    el.inputRepo.value = savedRepo;
    el.inputPat.value = savedPat;
    el.dispatchStatus.classList.add("hidden");
    el.dispatchStatus.classList.remove("error");
    updateActionsDirectLink();
    el.extraRunModal.classList.remove("hidden");
  }

  function closeExtraRunModal() {
    el.extraRunModal.classList.add("hidden");
  }

  async function triggerGithubWorkflow() {
    const repo = el.inputRepo.value.trim();
    const pat = el.inputPat.value.trim();
    const mode = el.selectRunMode.value;
    const maxArticles = el.selectMaxArticles.value;

    if (!repo || !repo.includes("/")) {
      setDispatchStatus("저장소를 'owner/repo' 형식으로 입력해 주세요.", true);
      return;
    }
    localStorage.setItem(STORAGE_KEYS.repo, repo);
    updateActionsDirectLink();

    if (!pat) {
      setDispatchStatus(
        "토큰이 입력되지 않았습니다. 'GitHub Actions에서 직접 실행 ↗' 버튼을 눌러 수동 실행하세요.",
        true
      );
      return;
    }
    localStorage.setItem(STORAGE_KEYS.pat, pat);

    el.btnTriggerWorkflow.disabled = true;
    setDispatchStatus("GitHub Actions 워크플로우 실행을 요청하는 중...", false);

    try {
      const apiUrl = `https://api.github.com/repos/${repo}/actions/workflows/news-pipeline.yml/dispatches`;
      const res = await fetch(apiUrl, {
        method: "POST",
        headers: {
          Accept: "application/vnd.github+json",
          Authorization: `Bearer ${pat}`,
          "X-GitHub-Api-Version": "2022-11-28",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          ref: "main",
          inputs: {
            mode,
            max_articles: String(maxArticles),
            ignore_daily_limit: "true",
          },
        }),
      });

      if (res.status === 204) {
        setDispatchStatus(
          `✅ 실행 요청 완료! (${mode}, 최대 ${maxArticles}건) 약 1~2분 뒤 새로고침하세요.`,
          false
        );
        showToast("추가 판독 워크플로우가 시작되었습니다");
      } else {
        const errBody = await res.text();
        setDispatchStatus(`실행 실패 (HTTP ${res.status}): ${errBody.slice(0, 140)}`, true);
      }
    } catch (err) {
      setDispatchStatus(`네트워크 오류: ${err.message}`, true);
    } finally {
      el.btnTriggerWorkflow.disabled = false;
    }
  }

  function setDispatchStatus(msg, isError) {
    el.dispatchStatus.textContent = msg;
    el.dispatchStatus.classList.remove("hidden");
    el.dispatchStatus.classList.toggle("error", Boolean(isError));
  }

  // =========================================================================
  // Event Binding
  // =========================================================================
  function bindEvents() {
    el.btnFontSize.addEventListener("click", cycleFontSize);
    el.btnTheme.addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "light";
      applyTheme(cur === "dark" ? "light" : "dark");
    });

    // Date navigation
    el.dateSelect.addEventListener("change", (e) => selectDate(e.target.value));
    el.btnPrevDate.addEventListener("click", () => {
      const idx = state.dates.findIndex((d) => d.date === state.currentDate);
      if (idx !== -1 && idx < state.dates.length - 1) {
        selectDate(state.dates[idx + 1].date);
      }
    });
    el.btnNextDate.addEventListener("click", () => {
      const idx = state.dates.findIndex((d) => d.date === state.currentDate);
      if (idx > 0) {
        selectDate(state.dates[idx - 1].date);
      }
    });

    // Tabs
    el.tabBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        state.activeTab = btn.dataset.tab;
        el.tabBtns.forEach((b) => b.classList.toggle("active", b === btn));
        renderFeed();
      });
    });

    // Sort
    el.sortBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        state.sortMode = btn.dataset.sort;
        el.sortBtns.forEach((b) => b.classList.toggle("active", b === btn));
        renderFeed();
      });
    });

    // Search
    el.searchInput.addEventListener("input", (e) => {
      state.searchQuery = e.target.value || "";
      renderFeed();
    });

    // Basket actions
    el.btnClearBasket.addEventListener("click", () => {
      state.selectedArticles.clear();
      updateBasketUI();
      renderFeed();
      showToast("선택 항목을 모두 해제했습니다");
    });

    el.btnCopySelected.addEventListener("click", async () => {
      const list = Array.from(state.selectedArticles.values());
      if (!list.length) return;
      const md = formatObsidianBatch(list, false);
      await copyToClipboard(md);
      showToast(`선택한 ${list.length}건을 옵시디언 형식으로 복사했습니다`);
    });

    el.btnDownloadSelected.addEventListener("click", () => {
      const list = Array.from(state.selectedArticles.values());
      if (!list.length) return;
      const md = formatObsidianBatch(list, true);
      const dateStr = state.currentDate || new Date().toISOString().slice(0, 10);
      downloadMarkdownFile(`${dateStr}-투자뉴스-선별(${list.length}건).md`, md);
      showToast(`${list.length}건 마크다운(.md) 파일을 저장했습니다`);
    });

    el.btnOpenObsidian.addEventListener("click", async () => {
      const list = Array.from(state.selectedArticles.values());
      if (!list.length) return;
      const dateStr = state.currentDate || new Date().toISOString().slice(0, 10);
      const noteName = `${dateStr} 투자뉴스 판독`;
      const md = formatObsidianBatch(list, true);

      // Copy to clipboard as safety net if URL is too long for OS URI handler
      await copyToClipboard(md);

      const uri = `obsidian://new?name=${encodeURIComponent(noteName)}&content=${encodeURIComponent(md)}`;
      if (uri.length > 7500) {
        showToast("선택 분량이 커 클립보드에 복사했습니다. 옵시디언에 붙여넣기하세요!");
        return;
      }
      window.location.href = uri;
      showToast("옵시디언 앱으로 노트를 전송합니다 (클립보드에도 백업됨)");
    });

    // Extra Run Modal
    el.btnExtraRun.addEventListener("click", openExtraRunModal);
    el.btnCloseModal.addEventListener("click", closeExtraRunModal);
    el.extraRunModal.addEventListener("click", (evt) => {
      if (evt.target === el.extraRunModal) closeExtraRunModal();
    });
    el.inputRepo.addEventListener("input", updateActionsDirectLink);
    el.btnTriggerWorkflow.addEventListener("click", triggerGithubWorkflow);
  }

  // Boot
  initPreferences();
  bindEvents();
  loadManifest();
})();
