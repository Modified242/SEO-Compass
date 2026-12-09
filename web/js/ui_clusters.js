/* Search Recommendations Spotlight, Modifier Radar & Clusters Table UI (ES6 Module) */

import { state } from "./state.js";
import { addClusterToKanban } from "./ui_kanban.js";
import {
  openBriefForKeyword,
  openKeywordRecommenderModal,
  openSerpPeekForKeyword,
} from "./ui_modals.js";
import { escapeHtml, renderSparklineSvg, showToast } from "./utils.js";

export function buildFallbackRecommendationsFromClusters(clusters) {
  const eligible = clusters.filter(
    (c) => c.repo_status !== "already_covered" && c.repo_status !== "in_kanban"
  );
  const pool = eligible.length ? eligible : clusters;
  const picks = pool.slice(0, 3).map((c, idx) => ({
    archetype: idx === 0 ? "best_overall" : idx === 1 ? "quick_win" : "high_demand",
    badge_title:
      idx === 0
        ? "🥇 #1 Best Overall Keyword"
        : idx === 1
        ? "⚡ Runner-Up Angle"
        : "🔥 High Demand Angle",
    primary_keyword: c.primary_keyword,
    opportunity_score: c.opportunity_score,
    suggested_slug: c.suggested_slug,
    angle: c.angle,
    intent: c.intent,
    headline_reason: `Opportunity Score ${c.opportunity_score}/100 (${c.repo_badge}).`,
    evidence_points: [
      `Chrome Relevance: ${c.chrome_relevance} · ${c.member_count} variants`,
      `Specificity: ${c.attainability_score}/100 attainability (${c.intent})`,
      `Repo Fit: ${c.repo_badge}`,
    ],
    sub_keywords: (c.supporting_keywords || [])
      .slice(0, 3)
      .map((s) => ({ keyword: s, role: "Subheading", chrome_relevance: "" })),
  }));
  return {
    total_evaluated_queries: clusters.reduce((a, c) => a + (c.member_count || 1), 0),
    top_picks: picks,
    modifier_radar: [],
  };
}

export function renderRecommendationsPanel(onRunSeed) {
  const sec = document.getElementById("recommendationsSection");
  const rec = state.recommendations;
  if (!rec || !Array.isArray(rec.top_picks) || !rec.top_picks.length) {
    sec.classList.add("hidden");
    return;
  }

  sec.classList.remove("hidden");
  document.getElementById("recEvaluatedBadge").textContent = `${rec.total_evaluated_queries || 0} Queries Analyzed`;

  const grid = document.getElementById("topPicksGrid");
  grid.innerHTML = rec.top_picks
    .map((pick, idx) => {
      const cardCls = idx === 0 ? "rec-card rec-card-best" : "rec-card";
      const badgeCls = idx === 0 ? "badge-amber" : idx === 1 ? "badge-cyan" : "badge-green";
      const evidenceHtml = (pick.evidence_points || [])
        .map((pt) => `<li>${escapeHtml(pt)}</li>`)
        .join("");

      const subKwsHtml =
        pick.sub_keywords && pick.sub_keywords.length
          ? `<div class="rec-sub-box">
              <strong>Cluster Variants:</strong>
              <div class="variants-wrap">
                ${pick.sub_keywords
                  .map(
                    (sk) =>
                      `<span class="variant-tag">${escapeHtml(sk.keyword)}${sk.chrome_relevance ? ` <strong class="text-cyan">· ${sk.chrome_relevance}</strong>` : ""}</span>`
                  )
                  .join("")}
              </div>
            </div>`
          : "";

      return `<div class="${cardCls}">
        <div>
          <div class="flex-between">
            <span class="badge ${badgeCls}">${escapeHtml(pick.badge_title)}</span>
            <span class="badge badge-green">Score ${Math.round(pick.opportunity_score)}/100</span>
          </div>
          <div class="rec-kw-headline">"${escapeHtml(pick.primary_keyword)}"</div>
          <div class="rec-reason-text">${escapeHtml(pick.headline_reason)}</div>
        </div>

        <ul class="rec-evidence-list">${evidenceHtml}</ul>
        ${subKwsHtml}

        <div class="flex-gap-sm">
          <button class="btn btn-primary btn-xs rec-open-brief" data-kw="${escapeHtml(pick.primary_keyword)}">📝 Brief &amp; In-Article Keywords</button>
          <button class="btn btn-ghost btn-xs rec-copy-kw" data-kw="${escapeHtml(pick.primary_keyword)}">📋 Copy</button>
        </div>
      </div>`;
    })
    .join("");

  grid.querySelectorAll(".rec-open-brief").forEach((b) => {
    b.addEventListener("click", () => openBriefForKeyword(b.getAttribute("data-kw")));
  });
  grid.querySelectorAll(".rec-copy-kw").forEach((b) => {
    b.addEventListener("click", () => {
      const kw = b.getAttribute("data-kw");
      navigator.clipboard.writeText(kw);
      showToast(`Copied keyword: "${kw}"`);
    });
  });

  const modBar = document.getElementById("modifierRadarBar");
  const modWrap = document.getElementById("modifierRadarChips");
  const mods = rec.modifier_radar || [];
  if (!mods.length) {
    modBar.classList.add("hidden");
  } else {
    modBar.classList.remove("hidden");
    modWrap.innerHTML = mods
      .map(
        (m) =>
          `<button class="modifier-chip" data-seed="${escapeHtml(m.drilldown_seed)}" title="Best example: '${escapeHtml(m.best_example)}' (max rel ${m.max_relevance})">
            <strong>+${escapeHtml(m.modifier)}</strong>
            <span class="chip-meta">(${m.query_count} hits · avg rel ${m.avg_relevance})</span>
          </button>`
      )
      .join("");

    modWrap.querySelectorAll(".modifier-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        if (onRunSeed) onRunSeed(chip.getAttribute("data-seed"));
      });
    });
  }
}

export function populateAngleFilterOptions() {
  const sel = document.getElementById("angleFilterSelect");
  const angles = Array.from(new Set(state.clusters.map((c) => c.angle))).sort();
  sel.innerHTML =
    `<option value="all">All Angles (${state.clusters.length})</option>` +
    angles
      .map((a) => `<option value="${escapeHtml(a)}">${escapeHtml(a.replace(/_/g, " "))}</option>`)
      .join("");
}

export function renderKeywords(data) {
  const section = document.getElementById("extractedKeywordsSection");
  const modeSelector = document.getElementById("extraction-mode");
  const subtitleEl = document.getElementById("keywords-subtitle");
  const badgeEl = document.getElementById("keywordsModeBadge");
  const container = document.getElementById("keyword-list");

  const activeMode =
    (data && data.mode_used) || (modeSelector ? modeSelector.value : "consensus");

  // Dynamic UI subtitle routing
  if (subtitleEl) {
    subtitleEl.textContent =
      activeMode === "consensus"
        ? "Scored by Top 20 Frequency"
        : "Scored by #1 Competitive Edge";
  }
  if (badgeEl) {
    badgeEl.textContent =
      activeMode === "consensus" ? "Consensus (Top 20)" : "Edge (Compare #1)";
  }

  if (!container) return;

  const keywords = (data && Array.isArray(data.keywords) ? data.keywords : []);
  if (!keywords.length) {
    if (section) section.classList.add("hidden");
    container.innerHTML = "";
    return;
  }

  if (section) section.classList.remove("hidden");
  if (keywords[0] && keywords[0].error) {
    container.innerHTML = `<div class="muted-note">TF-IDF unavailable: ${escapeHtml(keywords[0].error)}</div>`;
    return;
  }

  container.innerHTML = keywords
    .map(
      (kw) =>
        `<div class="kw-tag">${escapeHtml(kw.keyword)} <span class="score">${Number(kw.score || 0).toFixed(3)}</span></div>`
    )
    .join("");
}

export function renderClustersTable() {
  const tbody = document.getElementById("clustersTableBody");
  const hideCovered = document.getElementById("toggleHideCovered").checked;
  const serpEnabled = document.getElementById("toggleSerp").checked;
  const qFilter = document.getElementById("tableFilterInput").value.trim().toLowerCase();
  const intentFilter = document.getElementById("intentFilterSelect").value;
  const angleFilter = document.getElementById("angleFilterSelect").value;

  let hiddenDuplicates = 0;
  const filtered = state.clusters.filter((c) => {
    if (hideCovered && (c.repo_status === "already_covered" || c.repo_status === "in_kanban")) {
      hiddenDuplicates++;
      return false;
    }
    if (intentFilter !== "all" && c.intent !== intentFilter) return false;
    if (angleFilter !== "all" && c.angle !== angleFilter) return false;
    if (qFilter) {
      const hay = `${c.primary_keyword} ${(c.supporting_keywords || []).join(" ")} ${(c.question_keywords || []).join(" ")}`.toLowerCase();
      if (!hay.includes(qFilter)) return false;
    }
    return true;
  });

  const tel = state.lastTelemetry || {};
  document.getElementById("telemetryStats").innerHTML = `
    <span class="badge badge-cyan">Showing ${filtered.length} / ${state.clusters.length} Clusters</span>
    ${hiddenDuplicates > 0 ? `<span class="badge badge-green">🛡️ ${hiddenDuplicates} Covered/Planned Shielded</span>` : ""}
    ${tel.mode_used ? `<span class="badge badge-purple">Mode: ${escapeHtml(tel.mode_used === "edge" ? "Edge (#1)" : "Consensus (Top 20)")}</span>` : ""}
    <span class="badge badge-muted">Autocomplete: ${escapeHtml(tel.autocomplete_status || "n/a")}</span>
    <span class="badge badge-muted">Trends (${escapeHtml(tel.anchor_keyword || "anchor")}): ${escapeHtml(tel.trends_status || "off")}</span>
  `;

  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-table-cell">
      No clusters match the current filters (${hiddenDuplicates > 0 ? `${hiddenDuplicates} covered duplicates hidden` : "try another seed keyword"}).
    </td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((c) => {
      const scoreCls =
        c.opportunity_score >= 70 ? "score-high" : c.opportunity_score >= 48 ? "score-mid" : "score-low";
      const isCovered = c.repo_status === "already_covered" || c.repo_status === "in_kanban";

      const subRecs = (c.recommended_keywords || []).slice(1, 6);
      const variantsHtml = subRecs
        .map((rk) => {
          const cls = rk.role_code === "faq" ? "variant-tag variant-question" : "variant-tag";
          const prefix = rk.role_code === "faq" ? "❓ " : rk.role_code === "h2" ? "H2: " : "";
          return `<span class="${cls}" title="${escapeHtml(rk.role)} — ${escapeHtml(rk.evidence_summary)}">${prefix}${escapeHtml(rk.keyword)} <strong>(${rk.chrome_relevance})</strong></span>`;
        })
        .join("");

      const trendBadgeCls =
        c.trend_direction === "rising"
          ? "badge-green"
          : c.trend_direction === "declining"
          ? "badge-amber"
          : "badge-muted";
      const seasonTagHtml =
        c.trend_tag && !String(c.trend_tag).includes("Evergreen")
          ? `<div class="mt-xs"><span class="badge badge-amber">${escapeHtml(c.trend_tag)}</span></div>`
          : "";
      const sourceTagHtml =
        c.source_label && c.source_label !== "Google US"
          ? `<div class="mt-xs"><span class="badge badge-purple">${escapeHtml(c.source_label)}</span></div>`
          : "";

      const importedLine = c.imported_volume
        ? `<div class="imported-metric-line">CSV Vol: <strong>${escapeHtml(c.imported_volume)}</strong> ${c.imported_kd ? `· KD ${escapeHtml(c.imported_kd)}` : ""}</div>`
        : "";

      let repoBadgeCls = "badge-cyan";
      if (c.repo_status === "fresh_spinoff") repoBadgeCls = "badge-green";
      else if (c.repo_status === "already_covered") repoBadgeCls = "badge-red";
      else if (c.repo_status === "in_kanban") repoBadgeCls = "badge-amber";

      const pillarsLine =
        c.pillar_links && c.pillar_links.length
          ? `<div class="pillar-links-mini">↗ Upward links: ${c.pillar_links.map((p) => `<code>${escapeHtml(p.rel_path.split("/").pop())}</code>`).join(", ")}</div>`
          : "";
      const widgetsLine =
        c.matched_widgets && c.matched_widgets.length
          ? `<div class="pillar-links-mini text-accent">⚡ CTA: ${c.matched_widgets.map((w) => escapeHtml(w.url)).join(", ")}</div>`
          : "";

      const cachedSerp = state.serpCache[c.primary_keyword];
      const serpMini = cachedSerp
        ? `<div class="mt-xs"><span class="badge ${cachedSerp.openness_level === "high" ? "badge-green" : cachedSerp.openness_level === "low" ? "badge-red" : "badge-amber"}">${escapeHtml(cachedSerp.openness_label)}</span></div>`
        : "";

      const recCount = (c.recommended_keywords || []).length || c.member_count || 1;

      return `<tr class="${isCovered ? "row-dimmed" : ""}">
        <td>
          <div class="score-pill ${scoreCls}" title="Demand: ${c.demand_score} | Attainability: ${c.attainability_score} | Repo Fit: ${c.repo_status}">
            ${Math.round(c.opportunity_score)}
          </div>
        </td>
        <td>
          <div class="primary-kw">🎯 ${escapeHtml(c.primary_keyword)}</div>
          ${c.primary_recommendation_proof ? `<div class="proof-note">${escapeHtml(c.primary_recommendation_proof)}</div>` : ""}
          <div class="slug-preview">→ ${escapeHtml(c.suggested_slug)}</div>
          <div class="variants-wrap">${variantsHtml}</div>
        </td>
        <td>
          <div class="metric-text-sm">
            Chrome Rel: <strong>${c.chrome_relevance}</strong> ${c.relevance_top_pct ? `<span class="text-green">(Top ${c.relevance_top_pct}%)</span>` : ""}
            ${c.trends_score !== null ? `<br>Trends: <strong>${c.trends_score}/100</strong>` : ""}
          </div>
          <div class="mt-xs"><span class="badge ${trendBadgeCls}">${escapeHtml(c.trend_badge)}</span></div>
          ${seasonTagHtml}
          ${sourceTagHtml}
          ${renderSparklineSvg(c.sparkline)}
          ${importedLine}
        </td>
        <td>
          <div><span class="badge badge-purple">${escapeHtml(c.intent)}</span></div>
          <div class="angle-meta">Angle: <strong>${escapeHtml(c.angle.replace(/_/g, " "))}</strong></div>
          <div class="time-meta">Time: ${escapeHtml(c.timeframe)}</div>
        </td>
        <td>
          <span class="badge ${repoBadgeCls}">${escapeHtml(c.repo_badge)}</span>
          ${pillarsLine}
          ${widgetsLine}
          ${serpMini}
        </td>
        <td>
          <div class="action-stack">
            <button class="btn btn-primary btn-xs act-brief" data-kw="${escapeHtml(c.primary_keyword)}">📝 Brief</button>
            <button class="btn btn-ghost btn-xs act-kws" data-kw="${escapeHtml(c.primary_keyword)}" title="Cluster phrasing variants">📊 Variants (${recCount})</button>
            ${serpEnabled ? `<button class="btn btn-secondary btn-xs act-serp" data-kw="${escapeHtml(c.primary_keyword)}">🔍 Top 20</button>` : ""}
            <button class="btn btn-ghost btn-xs act-kanban" data-kw="${escapeHtml(c.primary_keyword)}" title="Add to Kanban">📌 + Kanban</button>
          </div>
        </td>
      </tr>`;
    })
    .join("");

  tbody.querySelectorAll(".act-brief").forEach((btn) => {
    btn.addEventListener("click", () => openBriefForKeyword(btn.getAttribute("data-kw")));
  });
  tbody.querySelectorAll(".act-kws").forEach((btn) => {
    btn.addEventListener("click", () => openKeywordRecommenderModal(btn.getAttribute("data-kw")));
  });
  tbody.querySelectorAll(".act-serp").forEach((btn) => {
    btn.addEventListener("click", () => openSerpPeekForKeyword(btn.getAttribute("data-kw"), renderClustersTable));
  });
  tbody.querySelectorAll(".act-kanban").forEach((btn) => {
    btn.addEventListener("click", () =>
      addClusterToKanban(btn.getAttribute("data-kw"), "planned", "", () => {
        renderRecommendationsPanel();
        renderClustersTable();
      })
    );
  });
}
