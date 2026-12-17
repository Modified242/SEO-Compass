/* Unified Radar Tabs UI: KPI Bar, Multi-Channel Trends, Competitor Spy, Hub Clusters, Site Audit & CSV Export */

import { apiFetch, exportRowsToCsv } from "./api.js";
import { state, tr } from "./state.js";
import { refreshKanban } from "./ui_kanban.js";
import { openBriefForTopicObj } from "./ui_modals.js";
import { escapeHtml, showToast } from "./utils.js";

export function switchWorkspaceTab(tabName) {
  state.activeTab = tabName;
  const allTabs = ["clusters", "titlefixes", "trends", "competitors", "hubs", "kanban", "audit"];
  allTabs.forEach((t) => {
    const panel = document.getElementById(`tabPanel-${t}`);
    if (panel) panel.classList.toggle("hidden", t !== tabName);
  });
  document.querySelectorAll(".workspace-tabs .tab-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-tab") === tabName);
  });
  updateKpiBar();
}

export function updateTabCounters() {
  const uniqueGaps = (state.competitorItems || []).filter(
    (r) => r.status_code === "unique" && !r.is_brand_noise
  ).length;
  const auditIssues = ((state.auditReport && state.auditReport.rows) || []).filter(
    (r) => r.sev_code === "crit" || r.sev_code === "warn"
  ).length;

  const setTxt = (id, key, fallback, count) => {
    const el = document.getElementById(id);
    if (!el) return;
    const tpl = tr(key, fallback);
    el.textContent = String(tpl).replace("{count}", String(count));
  };

  setTxt("tabBtnClusters", "tab_clusters_v2", "🧭 Smart Clusters ({count})", (state.clusters || []).length);
  setTxt("tabBtnTitleFixes", "tab_titlefixes", "🏷️ Title Fixes ({count})", (state.titleFixes || []).length);
  setTxt("tabBtnTrends", "tab_trends", "📡 Multi-Channel Trends ({count})", (state.trendTopics || []).length);
  setTxt("tabBtnCompetitors", "tab_comp", "🕵️ Competitor Gap ({count})", uniqueGaps);
  setTxt("tabBtnHubs", "tab_clusters", "🧩 Hub Clusters ({count})", (state.hubClusters || []).length);
  setTxt("tabBtnKanban", "tab_queue", "📋 Kanban & Queue ({count})", (state.kanbanItems || []).length);
  setTxt("tabBtnAudit", "tab_audit", "🩺 Site Health Audit ({count})", auditIssues);
}

export function updateKpiBar() {
  const tab = state.activeTab;
  const kanbanCount = (state.kanbanItems || []).length;
  const hubsCount = (state.hubClusters || []).length;

  let total = 0;
  let unique = 0;
  let dupsOrIssues = 0;

  if (tab === "titlefixes") {
    const rows = state.titleFixes || [];
    total = rows.length;
    unique = rows.length;
    dupsOrIssues = 0;
  } else if (tab === "audit") {
    const rows = (state.auditReport && state.auditReport.rows) || [];
    total = rows.length;
    unique = rows.filter((r) => r.sev_code === "ok").length;
    dupsOrIssues = rows.filter((r) => r.sev_code === "crit" || r.sev_code === "warn").length;
  } else if (tab === "competitors") {
    const rows = (state.competitorItems || []).filter((r) => !r.is_brand_noise);
    total = rows.length;
    unique = rows.filter((r) => r.status_code === "unique").length;
    dupsOrIssues = rows.filter((r) => r.status_code === "duplicate" || r.status_code === "similar").length;
  } else if (tab === "hubs") {
    const rows = state.hubClusters || [];
    total = rows.length;
    unique = rows.reduce((acc, c) => acc + (c.unique_count || 0), 0);
    dupsOrIssues = rows.reduce((acc, c) => acc + (c.existing_count || 0), 0);
  } else if (tab === "kanban") {
    const rows = state.kanbanItems || [];
    total = rows.length;
    const pub = rows.filter((r) => r.status === "published").length;
    unique = total - pub;
    dupsOrIssues = pub;
  } else if (tab === "trends") {
    const rows = (state.trendTopics || []).filter((r) => !r.is_brand_noise);
    total = rows.length;
    unique = rows.filter((r) => r.status_code === "unique").length;
    dupsOrIssues = rows.filter((r) => r.status_code === "duplicate" || r.status_code === "similar").length;
  } else {
    const rows = (state.clusters || []).filter((c) => !c.is_brand_noise);
    total = rows.length;
    unique = rows.filter((c) => c.repo_status !== "already_covered" && c.repo_status !== "in_kanban").length;
    dupsOrIssues = rows.filter((c) => c.repo_status === "already_covered").length;
  }

  document.getElementById("kpiTotalVal").textContent = String(total);
  document.getElementById("kpiUniqueVal").textContent = String(unique);
  document.getElementById("kpiKanbanVal").textContent = String(kanbanCount);
  document.getElementById("kpiDupsVal").textContent = String(dupsOrIssues);
  document.getElementById("kpiClustersVal").textContent = String(hubsCount);
  updateTabCounters();
}

export function populateTrendsPresetFilter() {
  const sel = document.getElementById("trendsPresetFilter");
  if (!sel) return;
  const prevIdx = Number(sel.value || 0);
  const filters = tr("filters", [
    "All discovered topics",
    "🟢 Unique only (Not on site yet)",
    "🟡 In Progress (Kanban / Queue)",
    "🔥 Seasonal Peak / Upcoming",
    "📌 Pinterest US only",
    "👽 Reddit US only",
    "🔴 Already Published / Duplicates",
    "Low Competition (Long-tail)",
    "Questions (How / Why / What)",
    "Score 75+ (Hot Topics)",
  ]);
  sel.innerHTML = filters
    .map((label, idx) => `<option value="${idx}">${escapeHtml(label)}</option>`)
    .join("");
  sel.value = String(prevIdx < filters.length ? prevIdx : 0);
}

export function getFilteredTrendTopics() {
  const rows = state.trendTopics || [];
  const sel = document.getElementById("trendsPresetFilter");
  const idx = sel ? Number(sel.value || 0) : 0;
  const qEl = document.getElementById("trendsSearchInput");
  const q = qEl ? qEl.value.trim().toLowerCase() : "";
  const hideBrandEl = document.getElementById("toggleHideBrandNoise");
  const hideBrandNoise = hideBrandEl ? hideBrandEl.checked : true;

  return rows.filter((r) => {
    if (hideBrandNoise && r.is_brand_noise) return false;
    if (q) {
      const hay = `${r.topic} ${r.source} ${r.intent} ${r.trend_tag || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    if (idx === 1) return r.status_code === "unique";
    if (idx === 2) return r.status_code === "queued";
    if (idx === 3) return (r.trend_tag || "").includes("🔥") || (r.trend_tag || "").includes("⚡");
    if (idx === 4) return String(r.source || "").includes("Pinterest");
    if (idx === 5) return String(r.source || "").includes("r/");
    if (idx === 6) return r.status_code === "duplicate" || r.status_code === "similar";
    if (idx === 7) return String(r.competition || "").includes("Low") || String(r.topic || "").split(" ").length >= 5;
    if (idx === 8) return /^(how|why|what|when|can|is )/i.test(String(r.topic || ""));
    if (idx === 9) return Number(r.score || 0) >= 75;
    return true;
  });
}

async function addTopicObjToKanban(rec) {
  if (!state.activeProfile) return;
  const kw = String(rec.topic || rec.primary_keyword || "").trim();
  if (!kw) return;
  await apiFetch("/api/kanban", {
    method: "POST",
    body: JSON.stringify({
      profile_id: state.activeProfile.id,
      primary_keyword: kw,
      cluster_title: kw.replace(/\b\w/g, (c) => c.toUpperCase()),
      angle_key: rec.intent || "general",
      status: "planned",
      opportunity_score: Number(rec.score || 70),
      source: rec.source || "Manual",
      trend_tag: rec.trend_tag || "",
      notes: rec.competitor_url ? `Competitor Ref: ${rec.competitor_url}` : "",
    }),
  });
  rec.status_code = "queued";
  rec.site_status = tr("st_queued", "🟡 In Progress");
  await refreshKanban();
  renderTrendsTab();
  renderCompetitorsTab();
  updateKpiBar();
  showToast(`Added "${kw}" to Kanban!`);
}

function statusBadgeHtml(rec) {
  const code = rec.status_code || "unique";
  const lbl = rec.site_status || tr("st_new", "🟢 New Topic");
  if (code === "duplicate") return `<span class="badge badge-red">${escapeHtml(lbl)}</span>`;
  if (code === "similar") return `<span class="badge badge-amber">${escapeHtml(lbl)}</span>`;
  if (code === "queued") return `<span class="badge badge-cyan">${escapeHtml(lbl)}</span>`;
  return `<span class="badge badge-green">${escapeHtml(lbl)}</span>`;
}

export function renderTrendsTab() {
  const tbody = document.getElementById("trendsTableBody");
  const badge = document.getElementById("trendsCountBadge");
  if (!tbody) return;

  const filtered = getFilteredTrendTopics();
  if (badge) badge.textContent = `${filtered.length} / ${(state.trendTopics || []).length} Topics`;

  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-table-cell">No multi-channel trend topics match the active filter.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .slice(0, 250)
    .map((r, idx) => {
      const score = Math.round(Number(r.score || 0));
      const scoreCls = score >= 75 ? "score-high" : score >= 50 ? "score-mid" : "score-low";
      const rowCls =
        r.status_code === "duplicate"
          ? "row-dimmed"
          : r.status_code === "queued"
          ? "row-queued"
          : "";
      const matchCell = r.matched_url
        ? `<a href="${escapeHtml(r.matched_url)}" target="_blank" rel="noopener" class="serp-link">${escapeHtml(r.matched_article || r.matched_url)} ↗</a>`
        : `<span class="muted-note">${escapeHtml(r.matched_article || "—")}</span>`;
      const redditLink = r.reddit_url
        ? ` <a href="${escapeHtml(r.reddit_url)}" target="_blank" rel="noopener" class="text-cyan">↗</a>`
        : "";
      return `<tr class="${rowCls}">
        <td><div class="score-pill ${scoreCls}">${score}</div></td>
        <td>${statusBadgeHtml(r)}</td>
        <td><span class="badge badge-muted">${escapeHtml(r.trend_tag || "🌲 Evergreen")}</span></td>
        <td>
          <div class="primary-kw">${escapeHtml(r.topic)}${redditLink}</div>
          <div class="proof-note">${escapeHtml(r.meta || "")} · ${escapeHtml(r.intent || "")}</div>
        </td>
        <td>${matchCell}</td>
        <td><span class="badge badge-purple">${escapeHtml(r.source || "Google US")}</span></td>
        <td>
          <div class="action-stack">
            <button class="btn btn-primary btn-xs tr-brief" data-idx="${idx}">📝 Brief</button>
            <button class="btn btn-ghost btn-xs tr-kanban" data-idx="${idx}">📌 + Kanban</button>
          </div>
        </td>
      </tr>`;
    })
    .join("");

  const slice = filtered.slice(0, 250);
  tbody.querySelectorAll(".tr-brief").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rec = slice[Number(btn.getAttribute("data-idx"))];
      if (rec) openBriefForTopicObj(rec);
    });
  });
  tbody.querySelectorAll(".tr-kanban").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rec = slice[Number(btn.getAttribute("data-idx"))];
      if (rec) addTopicObjToKanban(rec);
    });
  });
}

// ---------------- Competitor Sitemap Spy ----------------

export async function loadCompetitors() {
  if (!state.activeProfile) return;
  try {
    const res = await apiFetch(
      `/api/competitors?profile_id=${encodeURIComponent(state.activeProfile.id)}`
    );
    state.competitorSitemaps = res.sitemaps || [];
    if (res.last_scan && Array.isArray(res.last_scan.items)) {
      state.competitorItems = res.last_scan.items;
    } else {
      state.competitorItems = [];
    }
    renderCompetitorChips();
    renderCompetitorsTab();
    updateKpiBar();
  } catch (err) {
    console.error("Failed loading competitors:", err);
  }
}

export function renderCompetitorChips() {
  const wrap = document.getElementById("competitorChipsWrap");
  if (!wrap) return;
  const list = state.competitorSitemaps || [];
  if (!list.length) {
    wrap.innerHTML = `<span class="muted-note">No competitor sitemaps configured for this profile yet. Add one above!</span>`;
    return;
  }
  wrap.innerHTML = list
    .map((url) => {
      let label = url;
      try {
        label = new URL(url).hostname.replace(/^www\./, "");
      } catch (_) {}
      return `<span class="comp-chip" title="${escapeHtml(url)}">
        <span>🌐 ${escapeHtml(label)}</span>
        <button class="comp-chip-del" data-url="${escapeHtml(url)}" title="Remove sitemap">&times;</button>
      </span>`;
    })
    .join("");

  wrap.querySelectorAll(".comp-chip-del").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const url = btn.getAttribute("data-url");
      if (!url || !state.activeProfile) return;
      const res = await apiFetch(
        `/api/competitors?profile_id=${encodeURIComponent(state.activeProfile.id)}&url=${encodeURIComponent(url)}`,
        { method: "DELETE" }
      );
      state.competitorSitemaps = res.sitemaps || [];
      renderCompetitorChips();
      showToast("Removed competitor sitemap.");
    });
  });
}

export async function addCompetitorFromInput() {
  if (!state.activeProfile) return;
  const input = document.getElementById("addCompetitorInput");
  const raw = input ? input.value.trim() : "";
  if (!raw) return;
  try {
    const res = await apiFetch("/api/competitors", {
      method: "POST",
      body: JSON.stringify({ profile_id: state.activeProfile.id, url: raw }),
    });
    state.competitorSitemaps = res.sitemaps || [];
    if (input) input.value = "";
    renderCompetitorChips();
    showToast(`Added competitor sitemap: ${res.sitemap_url}`);
  } catch (err) {
    showToast(`Error: ${err.message}`);
  }
}

export async function runCompetitorScan() {
  if (!state.activeProfile) return;
  const btn = document.getElementById("runCompetitorScanBtn");
  const quickBtn = document.getElementById("quickCompScanBtn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Crawling Sitemaps...";
  }
  if (quickBtn) quickBtn.disabled = true;

  try {
    const kwInput = document.getElementById("compKeywordFilter");
    const kwFilter = kwInput ? kwInput.value.trim() : "";
    const res = await apiFetch("/api/competitors/scan", {
      method: "POST",
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        keyword_filter: kwFilter,
        lang: state.uiLang,
      }),
    });
    state.competitorItems = res.items || [];
    await rebuildHubClustersFromCombined();
    renderCompetitorsTab();
    switchWorkspaceTab("competitors");
    showToast(
      `Found ${res.unique_gap_count} unique content gaps across ${res.sitemaps_scanned} competitor sitemaps!`
    );
  } catch (err) {
    showToast(`Competitor scan error: ${err.message}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "🔍 Scan Competitor Sitemaps";
    }
    if (quickBtn) quickBtn.disabled = false;
  }
}

export function getFilteredCompetitorItems() {
  const rows = state.competitorItems || [];
  const statusSel = document.getElementById("compStatusFilter");
  const st = statusSel ? statusSel.value : "all";
  const hideBrandEl = document.getElementById("toggleHideBrandNoise");
  const hideBrandNoise = hideBrandEl ? hideBrandEl.checked : true;
  return rows.filter((r) => {
    if (st === "brand_noise") return !!r.is_brand_noise;
    if (hideBrandNoise && r.is_brand_noise) return false;
    if (st === "unique") return r.status_code === "unique";
    if (st === "queued") return r.status_code === "queued";
    if (st === "duplicate") return r.status_code === "duplicate" || r.status_code === "similar";
    return true;
  });
}

export function renderCompetitorsTab() {
  const tbody = document.getElementById("competitorsTableBody");
  const badge = document.getElementById("compGapCountBadge");
  if (!tbody) return;

  const filtered = getFilteredCompetitorItems();
  const totalGaps = (state.competitorItems || []).filter(
    (r) => r.status_code === "unique" && !r.is_brand_noise
  ).length;
  const brandCount = (state.competitorItems || []).filter((r) => r.is_brand_noise).length;
  if (badge) {
    badge.textContent = `${totalGaps} Unique Gaps (${(state.competitorItems || []).length} total${brandCount ? `, ${brandCount} brand noise` : ""})`;
  }

  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-table-cell">No competitor topics found yet. Click <strong>🔍 Scan Competitor Sitemaps</strong> above.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .slice(0, 250)
    .map((r, idx) => {
      const score = Math.round(Number(r.score || 0));
      const scoreCls = score >= 80 ? "score-high" : score >= 60 ? "score-mid" : "score-low";
      const refLink = r.competitor_url
        ? `<a href="${escapeHtml(r.competitor_url)}" target="_blank" rel="noopener" class="serp-link">${escapeHtml(r.topic)} ↗</a>`
        : escapeHtml(r.topic);
      const brandTag = r.is_brand_noise
        ? ` <span class="badge badge-red">Brand Noise (${escapeHtml(r.matched_brand || "competitor")})</span>`
        : "";
      return `<tr class="${r.status_code === "duplicate" || r.is_brand_noise ? "row-dimmed" : ""}">
        <td><div class="score-pill ${scoreCls}">${score}</div></td>
        <td>${statusBadgeHtml(r)}</td>
        <td><span class="badge badge-muted">${escapeHtml(r.trend_tag || "🌲 Evergreen")}</span></td>
        <td>
          <div class="primary-kw">${refLink}${brandTag}</div>
          ${r.matched_article && r.matched_article !== "—" ? `<div class="proof-note">Overlap: ${escapeHtml(r.matched_article)}</div>` : ""}
        </td>
        <td>
          <div><strong>${escapeHtml(r.source || "")}</strong></div>
          <div class="proof-note">Updated: ${escapeHtml(r.lastmod || "unknown")}</div>
        </td>
        <td><span class="badge badge-purple">${escapeHtml(r.intent || "")}</span></td>
        <td>
          <div class="action-stack">
            <button class="btn btn-primary btn-xs comp-brief" data-idx="${idx}">📝 Brief</button>
            <button class="btn btn-ghost btn-xs comp-kanban" data-idx="${idx}">📌 + Kanban</button>
          </div>
        </td>
      </tr>`;
    })
    .join("");

  const slice = filtered.slice(0, 250);
  tbody.querySelectorAll(".comp-brief").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rec = slice[Number(btn.getAttribute("data-idx"))];
      if (rec) openBriefForTopicObj(rec);
    });
  });
  tbody.querySelectorAll(".comp-kanban").forEach((btn) => {
    btn.addEventListener("click", () => {
      const rec = slice[Number(btn.getAttribute("data-idx"))];
      if (rec) addTopicObjToKanban(rec);
    });
  });
}

// ---------------- Hub & Spokes Clusters Matrix ----------------

export async function rebuildHubClustersFromCombined() {
  const combined = [...(state.trendTopics || []), ...(state.competitorItems || [])];
  if (!combined.length) {
    state.hubClusters = [];
    renderHubClustersTab();
    return;
  }
  try {
    const res = await apiFetch("/api/hub-clusters", {
      method: "POST",
      body: JSON.stringify({ records: combined }),
    });
    state.hubClusters = res.hub_clusters || [];
    renderHubClustersTab();
    updateKpiBar();
  } catch (err) {
    console.error("Hub cluster rebuild error:", err);
  }
}

export function renderHubClustersTab() {
  const tbody = document.getElementById("hubsTableBody");
  const badge = document.getElementById("hubsCountBadge");
  if (!tbody) return;

  const hubs = state.hubClusters || [];
  if (badge) badge.textContent = `${hubs.length} Hubs`;

  if (!hubs.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-table-cell">Run a Trend Scan or Competitor Sitemap Scan to generate your Hub &amp; Spokes coverage matrix.</td></tr>`;
    return;
  }

  tbody.innerHTML = hubs
    .map((h, idx) => {
      const cov = Number(h.coverage_pct || 0);
      const score = Math.round(Number(h.avg_score || 0));
      const scoreCls = score >= 75 ? "score-high" : score >= 55 ? "score-mid" : "score-low";
      return `<tr>
        <td><div class="score-pill ${scoreCls}">${score}</div></td>
        <td>
          <strong>${cov}%</strong>
          <div class="coverage-bar-wrap"><div class="coverage-bar-fill" style="width:${Math.min(100, cov)}%"></div></div>
        </td>
        <td><span class="badge ${h.unique_count > 0 ? "badge-green" : "badge-muted"}">🟢 +${h.unique_count}</span></td>
        <td><div class="primary-kw">${escapeHtml(h.cluster_name)}</div></td>
        <td>
          <div><strong>${escapeHtml(h.pillar_topic)}</strong></div>
          <div class="proof-note">${h.queued_count ? `🟡 ${h.queued_count} queued · ` : ""}${h.existing_count} live articles</div>
        </td>
        <td><span class="badge badge-cyan">${h.total_topics} / ${h.existing_count}</span></td>
        <td>
          <div class="action-stack">
            <button class="btn btn-primary btn-xs hub-plan-btn" data-idx="${idx}">🧩 Cluster Plan</button>
          </div>
        </td>
      </tr>`;
    })
    .join("");

  tbody.querySelectorAll(".hub-plan-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const hub = hubs[Number(btn.getAttribute("data-idx"))];
      if (hub) openHubClusterBrief(hub);
    });
  });
}

export async function openHubClusterBrief(cluster) {
  if (!state.activeProfile) return;
  try {
    const res = await apiFetch("/api/hub-clusters/brief", {
      method: "POST",
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        cluster,
      }),
    });
    document.getElementById("hubBriefModalTitle").textContent = `🧩 Hub Architecture: ${cluster.cluster_name}`;
    document.getElementById("hubBriefTextBox").value = res.brief_text || "";
    document.getElementById("hubBriefModal").classList.remove("hidden");
  } catch (err) {
    showToast(`Cluster brief error: ${err.message}`);
  }
}

// ---------------- Live Site Health Technical Audit ----------------

export async function loadCachedSiteAudit() {
  if (!state.activeProfile) return;
  try {
    const res = await apiFetch(
      `/api/site-audit?profile_id=${encodeURIComponent(state.activeProfile.id)}`
    );
    state.auditReport = res && res.rows && res.rows.length ? res : null;
    renderAuditTab();
    updateKpiBar();
  } catch (_) {}
}

export async function runSiteAudit() {
  if (!state.activeProfile) return;
  const btn = document.getElementById("runSiteAuditBtn");
  const quickBtn = document.getElementById("quickSiteAuditBtn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Auditing live site...";
  }
  if (quickBtn) quickBtn.disabled = true;

  try {
    const res = await apiFetch("/api/site-audit", {
      method: "POST",
      body: JSON.stringify({ profile_id: state.activeProfile.id }),
    });
    state.auditReport = res;
    renderAuditTab();
    switchWorkspaceTab("audit");
    showToast(
      `Site Audit complete: ${res.pages_audited} pages audited · Health Score ${res.health_score}/100`
    );
  } catch (err) {
    showToast(`Audit error: ${err.message}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "🩺 Run Full Live Site Audit";
    }
    if (quickBtn) quickBtn.disabled = false;
  }
}

export function getFilteredAuditRows() {
  const rows = (state.auditReport && state.auditReport.rows) || [];
  const sevSel = document.getElementById("auditSeverityFilter");
  const sev = sevSel ? sevSel.value : "all";
  if (sev === "all") return rows;
  return rows.filter((r) => r.sev_code === sev);
}

export function renderAuditTab() {
  const tbody = document.getElementById("auditTableBody");
  const banner = document.getElementById("auditSummaryBanner");
  const badge = document.getElementById("auditHealthBadge");
  if (!tbody) return;

  const rep = state.auditReport;
  if (!rep || !Array.isArray(rep.rows) || !rep.rows.length) {
    if (badge) badge.textContent = "Not Run Yet";
    if (banner) banner.classList.add("hidden");
    tbody.innerHTML = `<tr><td colspan="6" class="empty-table-cell">Click <strong>🩺 Run Full Live Site Audit</strong> to check sitemap.xml, orphan pages, duplicate &lt;title&gt;, meta descriptions, JSON-LD &amp; broken links.</td></tr>`;
    return;
  }

  const health = Number(rep.health_score || 0);
  if (badge) {
    badge.textContent = `Health ${health}/100`;
    badge.className = `badge ${health >= 80 ? "badge-green" : health >= 55 ? "badge-amber" : "badge-red"}`;
  }
  if (banner) {
    banner.classList.remove("hidden");
    banner.innerHTML = `
      <div class="flex-gap-sm">
        <span class="badge badge-cyan">Domain: ${escapeHtml(rep.base_url || "")}</span>
        <span class="badge badge-muted">Pages Audited: ${rep.pages_audited || 0}</span>
        <span class="badge badge-red">🔴 Critical: ${rep.critical_count || 0}</span>
        <span class="badge badge-amber">🟠 Warnings: ${rep.warning_count || 0}</span>
      </div>
      <span class="proof-note">Last audited: ${escapeHtml(rep.audited_at || "")}</span>
    `;
  }

  const filtered = getFilteredAuditRows();
  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-table-cell">No audit findings match this severity filter.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((r) => {
      const sevCls =
        r.sev_code === "crit" ? "badge-red" : r.sev_code === "warn" ? "badge-amber" : "badge-green";
      const rowCls =
        r.sev_code === "crit" ? "row-audit-crit" : r.sev_code === "warn" ? "row-audit-warn" : "";
      return `<tr class="${rowCls}">
        <td><span class="badge ${sevCls}">${escapeHtml(r.severity || "")}</span></td>
        <td><strong>${escapeHtml(r.issue_type || "")}</strong></td>
        <td><span class="badge badge-muted">${r.inbound_links ?? 0}</span></td>
        <td>
          <div class="primary-kw" style="font-size: 13px;">${escapeHtml(r.page_title || "")}</div>
          <div class="slug-preview"><a href="${escapeHtml(r.url || "#")}" target="_blank" rel="noopener" class="serp-link">${escapeHtml(r.url || "")} ↗</a></div>
        </td>
        <td class="metric-text-sm">${escapeHtml(r.details || "")}</td>
        <td class="proof-note" style="color: var(--text-secondary);">${escapeHtml(r.fix_hint || "")}</td>
      </tr>`;
    })
    .join("");
}

// ---------------- Live Site Sync, Release Auto-Check & CSV Export ----------------

export async function runLiveSiteSync(onAfterSync = null) {
  if (!state.activeProfile) return;
  const btn = document.getElementById("liveSiteSyncBtn");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳";
  }
  try {
    const res = await apiFetch("/api/site-monitor/sync", {
      method: "POST",
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        lang: state.uiLang,
      }),
    });
    state.siteIndex = res.site_index;
    await refreshKanban();
    if (onAfterSync) await onAfterSync();
    const pubCount = (res.release_sync && res.release_sync.published_detected) || 0;
    showToast(
      `Synced ${res.site_index.count} live articles` +
        (pubCount > 0 ? ` · Auto-promoted ${pubCount} published Kanban item(s)!` : "!")
    );
  } catch (err) {
    showToast(`Live sync error: ${err.message}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "🌐 Sync";
    }
  }
}

export async function runKanbanReleaseSync() {
  if (!state.activeProfile) return;
  const btn = document.getElementById("syncKanbanReleasesBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await apiFetch("/api/kanban/sync-releases", {
      method: "POST",
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        lang: state.uiLang,
      }),
    });
    await refreshKanban();
    updateKpiBar();
    showToast(
      res.published_detected > 0
        ? `Auto-detected ${res.published_detected} live published article(s) in Kanban!`
        : `Checked ${res.checked_count} Kanban item(s) — none newly published yet.`
    );
  } catch (err) {
    showToast(`Release sync error: ${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

export async function exportCurrentTabCsv() {
  const tab = state.activeTab;
  let kind = "trends";
  let rows = [];

  if (tab === "clusters") {
    kind = "clusters";
    rows = state.clusters || [];
  } else if (tab === "trends") {
    kind = "trends";
    rows = getFilteredTrendTopics();
  } else if (tab === "competitors") {
    kind = "competitors";
    rows = getFilteredCompetitorItems();
  } else if (tab === "hubs") {
    kind = "hub_clusters";
    rows = state.hubClusters || [];
  } else if (tab === "kanban") {
    kind = "kanban";
    rows = state.kanbanItems || [];
  } else if (tab === "audit") {
    kind = "audit";
    rows = getFilteredAuditRows();
  }

  if (!rows.length) {
    showToast(tr("msg_no_export", "No rows available to export."));
    return;
  }
  try {
    const stamp = new Date().toISOString().slice(0, 10);
    await exportRowsToCsv(kind, rows, `seo_compass_${kind}_${stamp}.csv`);
    showToast(`Exported ${rows.length} rows to Excel CSV!`);
  } catch (err) {
    showToast(`CSV export failed: ${err.message}`);
  }
}
