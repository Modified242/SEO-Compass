/* SEO Compass — Frontend Application Controller */

const state = {
  profiles: [],
  activeProfile: null,
  repoScan: null,
  clusters: [],
  recommendations: null,
  lastTelemetry: null,
  kanbanItems: [],
  serpCache: {},
  articleKeywordsCache: {},
  activeBriefCluster: null,
  activeBriefData: null,
};

// ---------------- Utilities ----------------

function escapeHtml(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(msg) {
  const container = document.getElementById("toastContainer");
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  container.appendChild(el);
  setTimeout(() => el.remove(), 3400);
}

async function apiFetch(url, options = {}) {
  const opts = {
    headers: { "Content-Type": "application/json" },
    ...options,
  };
  const resp = await fetch(url, opts);
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.error || `Request failed (${resp.status})`);
  }
  return data;
}

function renderSparklineSvg(points) {
  if (!Array.isArray(points) || points.length < 2) return "";
  const w = 112;
  const h = 24;
  const max = Math.max(...points, 1);
  const min = Math.min(...points, 0);
  const span = Math.max(max - min, 1);
  const coords = points.map((v, i) => {
    const x = ((i / (points.length - 1)) * (w - 4) + 2).toFixed(1);
    const y = (h - 3 - ((v - min) / span) * (h - 6)).toFixed(1);
    return `${x},${y}`;
  });
  const last = points[points.length - 1];
  const first = points[0];
  const stroke = last >= first ? "#10b981" : "#f59e0b";
  return `<svg class="sparkline-svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-label="12-month Google Trends curve">
    <polyline fill="none" stroke="${stroke}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points="${coords.join(" ")}" />
  </svg>`;
}

// ---------------- Initialization ----------------

document.addEventListener("DOMContentLoaded", async () => {
  bindEvents();
  await loadProfiles();
});

async function loadProfiles(selectId = null) {
  const data = await apiFetch("/api/profiles");
  state.profiles = data.profiles || [];
  const sel = document.getElementById("profileSelect");
  sel.innerHTML = state.profiles
    .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)} (${escapeHtml(p.language.toUpperCase())})</option>`)
    .join("");

  const targetId = selectId || (state.activeProfile && state.activeProfile.id) || (state.profiles[0] && state.profiles[0].id);
  const chosen = state.profiles.find((p) => p.id === targetId) || state.profiles[0];
  if (chosen) {
    sel.value = chosen.id;
    await activateProfile(chosen);
  }
}

async function activateProfile(profile) {
  state.activeProfile = profile;
  const t = profile.toggles || {};
  document.getElementById("toggleTrends").checked = !!t.trends_enabled;
  document.getElementById("toggleSerp").checked = !!t.serp_peek_enabled;
  document.getElementById("toggleKanban").checked = !!t.kanban_enabled;
  document.getElementById("toggleAstro").checked = !!t.astro_radar_enabled;
  document.getElementById("toggleHideCovered").checked = t.hide_covered_duplicates !== false;

  applyVisibilityFromToggles();

  if (Array.isArray(profile.seed_suggestions) && profile.seed_suggestions.length) {
    document.getElementById("seedInput").placeholder =
      "Enter 1–4 seeds, e.g. " + profile.seed_suggestions.slice(0, 3).join(", ");
  }

  await Promise.all([
    refreshRepoScan(),
    refreshKanban(),
    refreshHistory(),
    t.astro_radar_enabled ? refreshAstroRadar() : Promise.resolve(),
  ]);

  if (state.clusters.length > 0) {
    renderRecommendationsPanel();
    renderClustersTable();
  }
}

function applyVisibilityFromToggles() {
  const t = (state.activeProfile && state.activeProfile.toggles) || {};
  document.getElementById("astroRadarSection").classList.toggle("hidden", !t.astro_radar_enabled);
  document.getElementById("kanbanSection").classList.toggle("hidden", !t.kanban_enabled);
}

// ---------------- Data Loaders ----------------

async function refreshRepoScan() {
  if (!state.activeProfile) return;
  const dot = document.getElementById("repoStatusDot");
  const txt = document.getElementById("repoSummaryText");
  try {
    const scan = await apiFetch(`/api/repo-scan?profile_id=${encodeURIComponent(state.activeProfile.id)}`);
    state.repoScan = scan;
    if (scan.accessible) {
      dot.className = "dot dot-green";
      txt.textContent = `${scan.page_count} Repo Pages Protected`;
    } else if (!scan.repo_path) {
      dot.className = "dot dot-amber";
      txt.textContent = "No Local Repo Configured";
    } else {
      dot.className = "dot dot-amber";
      txt.textContent = `Repo Unavailable (${scan.mode})`;
    }
  } catch (err) {
    dot.className = "dot dot-amber";
    txt.textContent = "Repo Scan Error";
  }
}

async function refreshAstroRadar() {
  try {
    const data = await apiFetch("/api/astro-radar?days=75");
    const grid = document.getElementById("astroRadarGrid");
    const events = (data.events || []).slice(0, 8);
    grid.innerHTML = events
      .map((ev) => {
        const badgeCls =
          ev.urgency === "high" ? "badge-green" : ev.urgency === "medium" ? "badge-amber" : "badge-muted";
        return `<div class="radar-card">
          <div>
            <div class="radar-card-top">
              <span>${escapeHtml(ev.date)} (${ev.days_away}d away)</span>
              <span class="badge ${badgeCls}">${escapeHtml(ev.window_badge)}</span>
            </div>
            <div class="radar-event-title" style="margin-top:5px;">${escapeHtml(ev.title)}</div>
          </div>
          <div class="radar-card-bottom">
            <code style="font-size:11px; color:#94a3b8;">${escapeHtml(ev.recommended_seed)}</code>
            <button class="btn btn-ghost btn-xs radar-seed-btn" data-seed="${escapeHtml(ev.recommended_seed)}">Research →</button>
          </div>
        </div>`;
      })
      .join("");

    grid.querySelectorAll(".radar-seed-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const seed = btn.getAttribute("data-seed");
        document.getElementById("seedInput").value = seed;
        runKeywordResearch();
      });
    });
  } catch (err) {
    console.error("Astro radar error:", err);
  }
}

async function refreshKanban() {
  if (!state.activeProfile) return;
  const data = await apiFetch(`/api/kanban?profile_id=${encodeURIComponent(state.activeProfile.id)}`);
  state.kanbanItems = data.items || [];
  renderKanban();
}

async function refreshHistory() {
  if (!state.activeProfile) return;
  const data = await apiFetch(`/api/history?profile_id=${encodeURIComponent(state.activeProfile.id)}`);
  const rows = data.history || [];
  const bar = document.getElementById("historyBar");
  const wrap = document.getElementById("historyChips");
  if (!rows.length) {
    bar.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  wrap.innerHTML = rows
    .map(
      (r) =>
        `<button class="seed-chip history-chip" data-id="${r.id}" title="Reload cached run (${r.cluster_count} clusters)">↺ ${escapeHtml(r.seed_query)} <span style="opacity:0.6;">(${r.cluster_count})</span></button>`
    )
    .join("");
  wrap.querySelectorAll(".history-chip").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const rec = await apiFetch(`/api/history/${btn.getAttribute("data-id")}`);
      document.getElementById("seedInput").value = rec.seed_query || "";
      state.clusters = rec.clusters || [];
      state.recommendations = buildFallbackRecommendationsFromClusters(state.clusters);
      state.lastTelemetry = {
        raw_keyword_count: state.clusters.reduce((a, c) => a + (c.member_count || 1), 0),
        cluster_count: state.clusters.length,
        autocomplete_status: "history",
        trends_status: "cached",
        anchor_keyword: state.activeProfile.anchor_keyword,
      };
      populateAngleFilterOptions();
      renderRecommendationsPanel();
      document.getElementById("resultsSection").classList.remove("hidden");
      renderClustersTable();
      showToast(`Loaded saved run: ${rec.seed_query}`);
    });
  });
}

// ---------------- Core Search & Auto-Discovery ----------------

async function runKeywordResearch() {
  if (!state.activeProfile) return;
  const seedRaw = document.getElementById("seedInput").value.trim();
  if (!seedRaw) {
    showToast("Enter at least one seed keyword (or click ✨ Auto-Find Repo Gaps).");
    return;
  }

  const btn = document.getElementById("runSearchBtn");
  const origLabel = btn.textContent;
  btn.disabled = true;
  btn.textContent = "⏳ Harvesting & Scoring...";

  try {
    const res = await apiFetch("/api/research", {
      method: "POST",
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        seed: seedRaw,
        deep_mode: document.getElementById("deepModeCheck").checked,
        trends_enabled: document.getElementById("toggleTrends").checked,
      }),
    });

    state.clusters = res.clusters || [];
    state.recommendations = res.recommendations || buildFallbackRecommendationsFromClusters(state.clusters);
    state.lastTelemetry = res;
    populateAngleFilterOptions();
    renderRecommendationsPanel();
    document.getElementById("resultsSection").classList.remove("hidden");
    renderClustersTable();
    await refreshHistory();
    showToast(`Recommended top keywords from ${res.raw_keyword_count} evaluated queries!`);
  } catch (err) {
    showToast(`Error: ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = origLabel;
  }
}

async function runSmartAutoDiscovery() {
  if (!state.activeProfile) return;
  const btn = document.getElementById("smartDiscoverBtn");
  btn.disabled = true;
  try {
    const data = await apiFetch(`/api/smart-discovery?profile_id=${encodeURIComponent(state.activeProfile.id)}`);
    const seeds = data.seeds || [];
    const bar = document.getElementById("smartSeedsBar");
    const list = document.getElementById("smartSeedsList");
    if (!seeds.length) {
      showToast("No automatic seed suggestions found.");
      return;
    }
    bar.classList.remove("hidden");
    list.innerHTML = seeds
      .map(
        (s) =>
          `<button class="seed-chip smart-chip" data-seed="${escapeHtml(s.seed)}" title="${escapeHtml(s.reason)}">✨ ${escapeHtml(s.seed)} <span style="opacity:0.65;">· ${escapeHtml(s.category)}</span></button>`
      )
      .join("");
    list.querySelectorAll(".smart-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.getElementById("seedInput").value = chip.getAttribute("data-seed");
        runKeywordResearch();
      });
    });
    showToast(`Generated ${seeds.length} unwritten topic seeds from your repo & calendar.`);
  } catch (err) {
    showToast(`Discovery error: ${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

// ---------------- Data-Backed Keyword Recommender Panel ----------------

function buildFallbackRecommendationsFromClusters(clusters) {
  const eligible = clusters.filter((c) => c.repo_status !== "already_covered" && c.repo_status !== "in_kanban");
  const pool = eligible.length ? eligible : clusters;
  const picks = pool.slice(0, 3).map((c, idx) => ({
    archetype: idx === 0 ? "best_overall" : idx === 1 ? "quick_win" : "high_demand",
    badge_title: idx === 0 ? "🥇 #1 Best Overall Keyword" : idx === 1 ? "⚡ Runner-Up Angle" : "🔥 High Demand Angle",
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
    sub_keywords: (c.supporting_keywords || []).slice(0, 3).map((s) => ({ keyword: s, role: "Subheading", chrome_relevance: "" })),
  }));
  return {
    total_evaluated_queries: clusters.reduce((a, c) => a + (c.member_count || 1), 0),
    top_picks: picks,
    modifier_radar: [],
  };
}

function renderRecommendationsPanel() {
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
              <strong>Recommended H2 / FAQ Sub-Keywords:</strong>
              <div class="variants-wrap" style="margin-top:4px;">
                ${pick.sub_keywords
                  .map(
                    (sk) =>
                      `<span class="variant-tag">${escapeHtml(sk.keyword)}${sk.chrome_relevance ? ` <strong style="color:#67e8f9;">· ${sk.chrome_relevance}</strong>` : ""}</span>`
                  )
                  .join("")}
              </div>
            </div>`
          : "";

      return `<div class="${cardCls}">
        <div>
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
            <span class="badge ${badgeCls}">${escapeHtml(pick.badge_title)}</span>
            <span class="badge badge-green">Score ${Math.round(pick.opportunity_score)}/100</span>
          </div>
          <div class="rec-kw-headline">"${escapeHtml(pick.primary_keyword)}"</div>
          <div class="rec-reason-text">${escapeHtml(pick.headline_reason)}</div>
        </div>

        <ul class="rec-evidence-list">${evidenceHtml}</ul>
        ${subKwsHtml}

        <div style="display:flex; gap:6px; flex-wrap:wrap; margin-top:2px;">
          <button class="btn btn-primary btn-xs rec-open-brief" data-kw="${escapeHtml(pick.primary_keyword)}">📝 Build Brief</button>
          <button class="btn btn-secondary btn-xs rec-open-kws" data-kw="${escapeHtml(pick.primary_keyword)}">📊 Keyword Data</button>
          <button class="btn btn-ghost btn-xs rec-copy-kw" data-kw="${escapeHtml(pick.primary_keyword)}">📋 Copy Keyword</button>
        </div>
      </div>`;
    })
    .join("");

  grid.querySelectorAll(".rec-open-brief").forEach((b) => {
    b.addEventListener("click", () => openBriefForKeyword(b.getAttribute("data-kw")));
  });
  grid.querySelectorAll(".rec-open-kws").forEach((b) => {
    b.addEventListener("click", () => openKeywordRecommenderModal(b.getAttribute("data-kw")));
  });
  grid.querySelectorAll(".rec-copy-kw").forEach((b) => {
    b.addEventListener("click", () => {
      const kw = b.getAttribute("data-kw");
      navigator.clipboard.writeText(kw);
      showToast(`Copied keyword: "${kw}"`);
    });
  });

  // Render In-Search Sub-Topic Modifier Radar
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
            <span style="opacity:0.75; font-size:11px;">(${m.query_count} hits · avg rel ${m.avg_relevance})</span>
          </button>`
      )
      .join("");

    modWrap.querySelectorAll(".modifier-chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        document.getElementById("seedInput").value = chip.getAttribute("data-seed");
        runKeywordResearch();
      });
    });
  }
}

// ---------------- Per-Cluster Keyword Recommender Modal ----------------

function openKeywordRecommenderModal(primaryKw) {
  const cluster = state.clusters.find((c) => c.primary_keyword === primaryKw);
  if (!cluster) return;

  const modal = document.getElementById("kwRecommenderModal");
  const body = document.getElementById("kwRecModalBody");
  document.getElementById("kwRecModalTitle").textContent = `📊 Data-Backed Keyword Recommendations: "${cluster.primary_keyword}"`;

  const recs = cluster.recommended_keywords && cluster.recommended_keywords.length
    ? cluster.recommended_keywords
    : [
        {
          keyword: cluster.primary_keyword,
          role: "Primary Target (<title> & <h1>)",
          role_code: "primary",
          selection_score: cluster.suggest_score || 75,
          chrome_relevance: cluster.chrome_relevance || 600,
          best_rank: cluster.best_rank || 1,
          hit_count: cluster.hit_count || 1,
          word_count: cluster.primary_keyword.split(" ").length,
          imported_volume: cluster.imported_volume || "",
          evidence_summary: `Chrome Rel ${cluster.chrome_relevance}`,
        },
      ];

  const rowsHtml = recs
    .map((rk, i) => {
      const roleBadge =
        rk.role_code === "primary"
          ? `<span class="badge badge-amber">🎯 ${escapeHtml(rk.role)}</span>`
          : rk.role_code === "faq"
          ? `<span class="badge badge-purple">❓ ${escapeHtml(rk.role)}</span>`
          : rk.role_code === "h2"
          ? `<span class="badge badge-cyan">📑 ${escapeHtml(rk.role)}</span>`
          : `<span class="badge badge-muted">${escapeHtml(rk.role)}</span>`;

      const promoteBtn =
        i > 0
          ? `<button class="btn btn-ghost btn-xs kw-promote-btn" data-cluster="${escapeHtml(cluster.primary_keyword)}" data-newkw="${escapeHtml(rk.keyword)}" title="Promote this phrasing to Primary Keyword for your article & brief">⭐ Set Primary</button>`
          : `<span class="badge badge-green">Active Primary</span>`;

      return `<tr>
        <td>
          <div style="font-weight:700; color:#fff;">${escapeHtml(rk.keyword)}</div>
          <div style="font-size:11px; color:#94a3b8; margin-top:2px;">${escapeHtml(rk.evidence_summary || "")}</div>
        </td>
        <td>${roleBadge}</td>
        <td>
          <div class="mini-bar-track"><div class="mini-bar-fill" style="width:${Math.min(100, Math.round(rk.selection_score))}%;"></div></div>
          <strong>${rk.selection_score}</strong>
        </td>
        <td><strong>${rk.chrome_relevance}</strong></td>
        <td>#${rk.best_rank}</td>
        <td>${rk.hit_count}x</td>
        <td style="text-align:right;">
          <div style="display:flex; gap:5px; justify-content:flex-end; align-items:center;">
            <button class="btn btn-ghost btn-xs kw-copy-btn" data-kw="${escapeHtml(rk.keyword)}">📋</button>
            ${promoteBtn}
          </div>
        </td>
      </tr>`;
    })
    .join("");

  body.innerHTML = `
    <div class="meta-preview-box" style="margin-bottom:14px; border-color:rgba(16,185,129,0.4);">
      <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap;">
        <div>
          <div class="field-label" style="color:#34d399;">Why "${escapeHtml(cluster.primary_keyword)}" Is Recommended as Primary Keyword</div>
          <div style="color:#e2e8f0; font-size:13px;">${escapeHtml(cluster.primary_recommendation_proof || "Top-scoring phrasing in this topic cluster.")}</div>
        </div>
        <button class="btn btn-primary btn-sm" id="kwModalToBriefBtn">📝 Generate Content Brief</button>
      </div>
    </div>

    <div class="table-wrap">
      <table class="clusters-table">
        <thead>
          <tr>
            <th>Recommended Keyword</th>
            <th>Recommended Placement</th>
            <th>Selection Score</th>
            <th>Chrome Rel</th>
            <th>Slot</th>
            <th>Hits</th>
            <th style="text-align:right;">Action</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
  `;

  body.querySelectorAll(".kw-copy-btn").forEach((b) => {
    b.addEventListener("click", () => {
      const kw = b.getAttribute("data-kw");
      navigator.clipboard.writeText(kw);
      showToast(`Copied: "${kw}"`);
    });
  });

  body.querySelectorAll(".kw-promote-btn").forEach((b) => {
    b.addEventListener("click", () => {
      const oldPrimary = b.getAttribute("data-cluster");
      const newPrimary = b.getAttribute("data-newkw");
      promoteVariantToPrimary(oldPrimary, newPrimary);
    });
  });

  document.getElementById("kwModalToBriefBtn").addEventListener("click", () => {
    modal.classList.add("hidden");
    openBriefForKeyword(cluster.primary_keyword);
  });

  modal.classList.remove("hidden");
}

function promoteVariantToPrimary(oldPrimaryKw, newPrimaryKw) {
  const cluster = state.clusters.find((c) => c.primary_keyword === oldPrimaryKw);
  if (!cluster) return;

  const recs = cluster.recommended_keywords || [];
  const chosenIdx = recs.findIndex((r) => r.keyword === newPrimaryKw);
  if (chosenIdx > 0) {
    const [chosen] = recs.splice(chosenIdx, 1);
    recs[0].role = "Recommended Subheading (<h2>)";
    recs[0].role_code = "h2";
    chosen.role = "Primary Target (<title> & <h1>)";
    chosen.role_code = "primary";
    recs.unshift(chosen);

    cluster.primary_keyword = newPrimaryKw;
    cluster.chrome_relevance = chosen.chrome_relevance;
    cluster.best_rank = chosen.best_rank;
    cluster.hit_count = chosen.hit_count;
    cluster.primary_recommendation_proof = `Manually promoted by user (${chosen.selection_score}/100 Selection Score, Chrome Rel ${chosen.chrome_relevance}, Slot #${chosen.best_rank}).`;

    // Rebuild supporting & slug
    cluster.supporting_keywords = recs
      .slice(1)
      .filter((r) => r.role_code !== "faq")
      .map((r) => r.keyword)
      .slice(0, 8);
    const baseParts = cluster.suggested_slug.split("/");
    const slugTail = newPrimaryKw.replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").split("-").slice(0, 8).join("-");
    baseParts[baseParts.length - 1] = `${slugTail}.html`;
    cluster.suggested_slug = baseParts.join("/");
  }

  state.recommendations = buildFallbackRecommendationsFromClusters(state.clusters);
  renderRecommendationsPanel();
  renderClustersTable();
  openKeywordRecommenderModal(newPrimaryKw);
  showToast(`Promoted "${newPrimaryKw}" to Primary Keyword!`);
}

// ---------------- Rendering Clusters Table ----------------

function populateAngleFilterOptions() {
  const sel = document.getElementById("angleFilterSelect");
  const angles = Array.from(new Set(state.clusters.map((c) => c.angle))).sort();
  sel.innerHTML =
    `<option value="all">All Angles (${state.clusters.length})</option>` +
    angles.map((a) => `<option value="${escapeHtml(a)}">${escapeHtml(a.replace(/_/g, " "))}</option>`).join("");
}

function renderClustersTable() {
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
    ${hiddenDuplicates > 0 ? `<span class="badge badge-green">🛡️ ${hiddenDuplicates} Covered/Planned Duplicates Shielded</span>` : ""}
    <span class="badge badge-muted">Autocomplete: ${escapeHtml(tel.autocomplete_status || "n/a")}</span>
    <span class="badge badge-muted">Trends (${escapeHtml(tel.anchor_keyword || "anchor")}): ${escapeHtml(tel.trends_status || "off")}</span>
  `;

  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="6" style="text-align:center; padding:28px; color:#94a3b8;">
      No clusters match the current filters (${hiddenDuplicates > 0 ? `${hiddenDuplicates} covered duplicates hidden — toggle off "Hide Covered Duplicates" to view them` : "try another seed keyword"}).
    </td></tr>`;
    return;
  }

  tbody.innerHTML = filtered
    .map((c) => {
      const scoreCls = c.opportunity_score >= 70 ? "score-high" : c.opportunity_score >= 48 ? "score-mid" : "score-low";
      const isCovered = c.repo_status === "already_covered" || c.repo_status === "in_kanban";

      // Show recommended sub-keywords with their real Chrome Relevance numbers!
      const subRecs = (c.recommended_keywords || []).slice(1, 7);
      let variantsHtml = "";
      if (subRecs.length) {
        variantsHtml = subRecs
          .map((rk) => {
            const cls = rk.role_code === "faq" ? "variant-tag variant-question" : "variant-tag";
            const prefix = rk.role_code === "faq" ? "❓ " : rk.role_code === "h2" ? "H2: " : "";
            return `<span class="${cls}" title="${escapeHtml(rk.role)} — ${escapeHtml(rk.evidence_summary)}">${prefix}${escapeHtml(rk.keyword)} <strong style="opacity:0.75;">(${rk.chrome_relevance})</strong></span>`;
          })
          .join("");
      } else {
        const qTags = (c.question_keywords || [])
          .slice(0, 3)
          .map((q) => `<span class="variant-tag variant-question">❓ ${escapeHtml(q)}</span>`)
          .join("");
        const sTags = (c.supporting_keywords || [])
          .slice(0, 4)
          .map((s) => `<span class="variant-tag">${escapeHtml(s)}</span>`)
          .join("");
        variantsHtml = qTags + sTags;
      }

      const trendBadgeCls =
        c.trend_direction === "rising"
          ? "badge-green"
          : c.trend_direction === "declining"
          ? "badge-amber"
          : "badge-muted";

      const importedLine = c.imported_volume
        ? `<div style="margin-top:4px; font-size:11.5px; color:#67e8f9;">CSV Vol: <strong>${escapeHtml(c.imported_volume)}</strong> ${c.imported_kd ? `· KD ${escapeHtml(c.imported_kd)}` : ""}</div>`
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
          ? `<div class="pillar-links-mini" style="color:#fbbf24;">⚡ CTA: ${c.matched_widgets.map((w) => escapeHtml(w.url)).join(", ")}</div>`
          : "";

      const cachedSerp = state.serpCache[c.primary_keyword];
      const serpMini = cachedSerp
        ? `<div style="margin-top:5px;"><span class="badge ${cachedSerp.openness_level === "high" ? "badge-green" : cachedSerp.openness_level === "low" ? "badge-red" : "badge-amber"}">${escapeHtml(cachedSerp.openness_label)}</span></div>`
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
          <div style="font-size:12px;">
            Chrome Rel: <strong>${c.chrome_relevance}</strong> ${c.relevance_top_pct ? `<span style="color:#34d399;">(Top ${c.relevance_top_pct}%)</span>` : ""}
            ${c.trends_score !== null ? `<br>Trends: <strong>${c.trends_score}/100</strong>` : ""}
          </div>
          <div style="margin-top:4px;"><span class="badge ${trendBadgeCls}">${escapeHtml(c.trend_badge)}</span></div>
          ${renderSparklineSvg(c.sparkline)}
          ${importedLine}
        </td>
        <td>
          <div><span class="badge badge-purple">${escapeHtml(c.intent)}</span></div>
          <div style="margin-top:5px; font-size:12px; color:#94a3b8;">Angle: <strong>${escapeHtml(c.angle.replace(/_/g, " "))}</strong></div>
          <div style="font-size:11.5px; color:#64748b;">Time: ${escapeHtml(c.timeframe)}</div>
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
            <button class="btn btn-ghost btn-xs act-kws" data-kw="${escapeHtml(c.primary_keyword)}" title="Inspect all recommended keywords & data proof for this topic">📊 Keywords (${recCount})</button>
            ${serpEnabled ? `<button class="btn btn-secondary btn-xs act-serp" data-kw="${escapeHtml(c.primary_keyword)}">🔍 Top 10</button>` : ""}
            <button class="btn btn-ghost btn-xs act-kanban" data-kw="${escapeHtml(c.primary_keyword)}" title="Add to Editorial Kanban Board">📌 + Kanban</button>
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
    btn.addEventListener("click", () => openSerpPeekForKeyword(btn.getAttribute("data-kw")));
  });
  tbody.querySelectorAll(".act-kanban").forEach((btn) => {
    btn.addEventListener("click", () => addClusterToKanban(btn.getAttribute("data-kw"), "planned"));
  });
}

// ---------------- Modals: Content Brief & SERP Peek ----------------

async function openBriefForKeyword(primaryKw, opts = {}) {
  const cluster = state.clusters.find((c) => c.primary_keyword === primaryKw);
  if (!cluster || !state.activeProfile) return;

  state.activeBriefCluster = cluster;
  const serpData = state.serpCache[primaryKw] || null;
  const modal = document.getElementById("briefModal");
  const loadingBanner = document.getElementById("briefLoadingBanner");
  const contentWrap = document.getElementById("briefContentWrap");

  document.getElementById("briefModalTitle").textContent = `📝 Content Brief & In-Topic Keywords: "${cluster.primary_keyword}"`;
  modal.classList.remove("hidden");

  const cachedAk = opts.forceRefresh ? null : (opts.articleKeywords || state.articleKeywordsCache[primaryKw] || null);
  const isLiveFetch = !cachedAk || !!opts.runTrends;

  if (isLiveFetch) {
    loadingBanner.classList.remove("hidden");
    if (!state.activeBriefData || state.activeBriefData.primary_keyword !== primaryKw) {
      contentWrap.style.opacity = "0.45";
    }
  }

  try {
    const brief = await apiFetch("/api/brief", {
      method: "POST",
      body: JSON.stringify({
        profile_id: state.activeProfile.id,
        cluster,
        serp_data: serpData,
        article_keywords: opts.runTrends ? null : cachedAk,
        run_trends: !!opts.runTrends,
      }),
    });
    state.activeBriefData = brief;
    if (brief.article_keywords) {
      state.articleKeywordsCache[primaryKw] = brief.article_keywords;
    }

    document.getElementById("briefMetaCards").innerHTML = `
      <div class="meta-preview-box">
        <div class="field-label">&lt;title&gt; (${brief.seo_title.length} chars)</div>
        <div style="color:#fff; font-weight:600;">${escapeHtml(brief.seo_title)}</div>
      </div>
      <div class="meta-preview-box">
        <div class="field-label">&lt;meta description&gt; (${brief.meta_description.length} chars)</div>
        <div style="color:#cbd5e1;">${escapeHtml(brief.meta_description)}</div>
      </div>
    `;
    renderInBriefKeywordPicker(primaryKw, brief.article_keywords);
    document.getElementById("briefPromptBox").value = brief.antigravity_prompt || "";
    document.getElementById("briefMarkdownBox").value = brief.brief_markdown || "";
  } catch (err) {
    showToast(`Brief error: ${err.message}`);
  } finally {
    loadingBanner.classList.add("hidden");
    contentWrap.style.opacity = "1";
  }
}

function renderInBriefKeywordPicker(primaryKw, ak) {
  const bucketsEl = document.getElementById("briefKwBuckets");
  const telemetryEl = document.getElementById("briefKwTelemetry");
  const countBadge = document.getElementById("briefKwCountBadge");

  if (!ak || !ak.groups) {
    bucketsEl.innerHTML = `<p style="color:#94a3b8; font-size:12.5px;">No in-article topic keywords available.</p>`;
    countBadge.textContent = "0 Selected";
    return;
  }

  const groups = ak.groups;
  const allRows = [...(groups.h2 || []), ...(groups.semantic || []), ...(groups.faq || [])];
  const selectedCount = allRows.filter((k) => k.selected !== false).length;
  countBadge.textContent = `${selectedCount} / ${allRows.length} Included in Brief`;

  telemetryEl.innerHTML = `Mined from <strong>${ak.serp_docs_analyzed || 0}</strong> ranking SERP articles (<strong>${ak.serp_concepts_mined || 0}</strong> competitor sub-concepts) + <strong>${ak.domain_concepts_seeded || 0}</strong> domain entities · Validated via <strong>${ak.suggest_prompts_run || 0}</strong> Chrome Suggest prompts (<code>${escapeHtml(ak.autocomplete_status || "n/a")}</code>${ak.trends_status && ak.trends_status !== "disabled" ? `, Trends: ${escapeHtml(ak.trends_status)}` : ""}).`;

  const bucketDefs = [
    { key: "h2", title: "📑 Subtopic <h2> Keywords", subtitle: "Dedicate a section" },
    { key: "semantic", title: "🧠 In-Topic Concepts & Entities", subtitle: "Weave into body copy" },
    { key: "faq", title: "❓ Reader FAQ Questions", subtitle: "FAQPage schema" },
  ];

  bucketsEl.innerHTML = bucketDefs
    .map((b) => {
      const items = groups[b.key] || [];
      const itemsHtml = items.length
        ? items
            .map((item, idx) => {
              const isChecked = item.selected !== false;
              const score = Math.round(item.topic_score ?? item.recommendation_score ?? 80);
              const scoreCls = score >= 75 ? "badge-green" : score >= 55 ? "badge-cyan" : "badge-muted";
              return `<label class="brief-kw-item ${isChecked ? "" : "unchecked"}">
                <input type="checkbox" class="brief-kw-toggle" data-group="${b.key}" data-idx="${idx}" ${isChecked ? "checked" : ""}>
                <div style="flex:1;">
                  <div style="display:flex; justify-content:space-between; align-items:center; gap:6px;">
                    <span class="brief-kw-name">${escapeHtml(item.keyword)}</span>
                    <span class="badge ${scoreCls}" title="In-Article Topic Score">${score}</span>
                  </div>
                  <div class="brief-kw-proof">${escapeHtml(item.evidence || "Custom keyword")}</div>
                </div>
              </label>`;
            })
            .join("")
        : `<div style="color:#64748b; font-size:12px; padding:8px 0;">No items in this bucket yet.</div>`;

      return `<div class="brief-bucket-col">
        <div class="brief-bucket-heading">
          <span>${b.title}</span>
          <span style="font-size:11px; font-weight:400; color:#94a3b8;">${b.subtitle}</span>
        </div>
        <div>${itemsHtml}</div>
      </div>`;
    })
    .join("");

  bucketsEl.querySelectorAll(".brief-kw-toggle").forEach((chk) => {
    chk.addEventListener("change", async (e) => {
      const grp = e.target.getAttribute("data-group");
      const idx = Number(e.target.getAttribute("data-idx"));
      if (ak.groups[grp] && ak.groups[grp][idx]) {
        ak.groups[grp][idx].selected = e.target.checked;
        state.articleKeywordsCache[primaryKw] = ak;
        await openBriefForKeyword(primaryKw, { articleKeywords: ak });
      }
    });
  });
}

async function openSerpPeekForKeyword(primaryKw) {
  const modal = document.getElementById("serpModal");
  const body = document.getElementById("serpModalBody");
  document.getElementById("serpModalTitle").textContent = `🔍 Live Top-10 SERP: "${primaryKw}"`;
  body.innerHTML = `<p style="color:#94a3b8; padding:16px 0;">Fetching live organic top 10 &amp; extracting competitor headings...</p>`;
  modal.classList.remove("hidden");

  try {
    const serp = await apiFetch("/api/serp-peek", {
      method: "POST",
      body: JSON.stringify({ keyword: primaryKw, fetch_headings: true }),
    });
    state.serpCache[primaryKw] = serp;
    renderClustersTable();

    const badgeCls =
      serp.openness_level === "high"
        ? "badge-green"
        : serp.openness_level === "low"
        ? "badge-red"
        : "badge-amber";

    const rowsHtml = (serp.results || [])
      .map((r) => {
        const tierBadge =
          r.tier === "weak_spot_ugc"
            ? `<span class="badge badge-green">🟢 Weak Spot (Forum/UGC)</span>`
            : r.tier === "authority_giant"
            ? `<span class="badge badge-red">🏛️ Authority Giant</span>`
            : `<span class="badge badge-cyan">📘 Indie / Niche Site</span>`;
        const h2List =
          r.headings && r.headings.length
            ? `<div style="margin-top:6px; font-size:11.5px; color:#94a3b8;"><strong>H2/H3 Outline:</strong> ${r.headings.map((h) => escapeHtml(h)).join(" · ")}</div>`
            : "";
        return `<div class="serp-row">
          <div style="display:flex; justify-content:space-between; gap:8px; align-items:center;">
            <div><strong>#${r.position}</strong> · <span style="color:#67e8f9;">${escapeHtml(r.domain)}</span></div>
            ${tierBadge}
          </div>
          <div style="font-weight:600; margin-top:4px;">
            <a href="${escapeHtml(r.url)}" target="_blank" rel="noopener" style="color:#fff; text-decoration:none;">${escapeHtml(r.title)} ↗</a>
          </div>
          ${r.snippet ? `<div style="font-size:12px; color:#94a3b8; margin-top:3px;">${escapeHtml(r.snippet)}</div>` : ""}
          ${h2List}
        </div>`;
      })
      .join("");

    body.innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px; flex-wrap:wrap; gap:8px;">
        <span class="badge ${badgeCls}" style="font-size:12.5px; padding:4px 12px;">${escapeHtml(serp.openness_label)}</span>
        <button class="btn btn-primary btn-sm" id="serpToBriefBtn">📝 Open Content Brief (with these Competitor H2s)</button>
      </div>
      ${rowsHtml || `<p style="color:#94a3b8;">No organic rows returned (${escapeHtml(serp.source_status)}).</p>`}
    `;

    const briefBtn = document.getElementById("serpToBriefBtn");
    if (briefBtn) {
      briefBtn.addEventListener("click", () => {
        modal.classList.add("hidden");
        openBriefForKeyword(primaryKw);
      });
    }
  } catch (err) {
    body.innerHTML = `<p style="color:#fca5a5;">SERP Peek failed: ${escapeHtml(err.message)}</p>`;
  }
}

// ---------------- Kanban Board ----------------

async function addClusterToKanban(primaryKw, status = "planned", briefMd = "") {
  const cluster = state.clusters.find((c) => c.primary_keyword === primaryKw);
  if (!cluster || !state.activeProfile) return;

  await apiFetch("/api/kanban", {
    method: "POST",
    body: JSON.stringify({
      profile_id: state.activeProfile.id,
      primary_keyword: cluster.primary_keyword,
      cluster_title: cluster.cluster_title,
      angle_key: cluster.angle,
      fingerprint: cluster.fingerprint,
      status,
      suggested_slug: cluster.suggested_slug,
      supporting_keywords: cluster.supporting_keywords,
      opportunity_score: cluster.opportunity_score,
      brief_markdown: briefMd,
    }),
  });

  cluster.repo_status = "in_kanban";
  cluster.repo_badge = `In Kanban (${status.charAt(0).toUpperCase() + status.slice(1)})`;
  await refreshKanban();
  renderRecommendationsPanel();
  renderClustersTable();
  showToast(`Saved "${primaryKw}" to Kanban (${status}).`);
}

function renderKanban() {
  const stages = ["idea", "planned", "drafting", "published"];
  document.getElementById("kanbanCountBadge").textContent = `${state.kanbanItems.length} Articles`;

  stages.forEach((st, stIdx) => {
    const col = document.getElementById(`col-${st}`);
    const items = state.kanbanItems.filter((i) => i.status === st);
    document.getElementById(`count-${st}`).textContent = String(items.length);

    col.innerHTML = items
      .map((item) => {
        const prevStage = stIdx > 0 ? stages[stIdx - 1] : null;
        const nextStage = stIdx < stages.length - 1 ? stages[stIdx + 1] : null;
        return `<div class="kanban-card">
          <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:6px;">
            <div class="kanban-card-title">${escapeHtml(item.primary_keyword)}</div>
            <span class="badge badge-green">${Math.round(item.opportunity_score || 0)}</span>
          </div>
          <div class="kanban-card-slug">${escapeHtml(item.suggested_slug || item.angle_key)}</div>
          <div class="kanban-card-actions">
            <div style="display:flex; gap:4px;">
              ${prevStage ? `<button class="btn btn-ghost btn-xs kb-move" data-id="${item.id}" data-to="${prevStage}" title="Move to ${prevStage}">←</button>` : ""}
              ${nextStage ? `<button class="btn btn-ghost btn-xs kb-move" data-id="${item.id}" data-to="${nextStage}" title="Move to ${nextStage}">→</button>` : ""}
            </div>
            <button class="btn btn-ghost btn-xs kb-del" data-id="${item.id}" title="Remove from Kanban">&times;</button>
          </div>
        </div>`;
      })
      .join("");

    col.querySelectorAll(".kb-move").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiFetch(`/api/kanban/${b.getAttribute("data-id")}`, {
          method: "PATCH",
          body: JSON.stringify({ status: b.getAttribute("data-to") }),
        });
        await refreshKanban();
      });
    });

    col.querySelectorAll(".kb-del").forEach((b) => {
      b.addEventListener("click", async () => {
        await apiFetch(`/api/kanban/${b.getAttribute("data-id")}`, { method: "DELETE" });
        await refreshKanban();
      });
    });
  });
}

// ---------------- Event Bindings ----------------

function bindEvents() {
  document.getElementById("profileSelect").addEventListener("change", async (e) => {
    const chosen = state.profiles.find((p) => p.id === e.target.value);
    if (chosen) {
      state.clusters = [];
      state.recommendations = null;
      document.getElementById("recommendationsSection").classList.add("hidden");
      document.getElementById("resultsSection").classList.add("hidden");
      await activateProfile(chosen);
    }
  });

  const toggleMap = [
    ["toggleTrends", "trends_enabled"],
    ["toggleSerp", "serp_peek_enabled"],
    ["toggleKanban", "kanban_enabled"],
    ["toggleAstro", "astro_radar_enabled"],
    ["toggleHideCovered", "hide_covered_duplicates"],
  ];

  toggleMap.forEach(([domId, key]) => {
    document.getElementById(domId).addEventListener("change", async (e) => {
      if (!state.activeProfile) return;
      const checked = e.target.checked;
      state.activeProfile.toggles[key] = checked;
      applyVisibilityFromToggles();
      if (key === "astro_radar_enabled" && checked) {
        await refreshAstroRadar();
      }
      if (state.clusters.length > 0) {
        renderClustersTable();
      }
      await apiFetch("/api/profiles/toggles", {
        method: "POST",
        body: JSON.stringify({
          profile_id: state.activeProfile.id,
          toggles: { [key]: checked },
        }),
      });
    });
  });

  document.getElementById("runSearchBtn").addEventListener("click", runKeywordResearch);
  document.getElementById("seedInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") runKeywordResearch();
  });
  document.getElementById("smartDiscoverBtn").addEventListener("click", runSmartAutoDiscovery);

  document.getElementById("tableFilterInput").addEventListener("input", renderClustersTable);
  document.getElementById("intentFilterSelect").addEventListener("change", renderClustersTable);
  document.getElementById("angleFilterSelect").addEventListener("change", renderClustersTable);

  document.getElementById("repoInspectBtn").addEventListener("click", () => {
    const scan = state.repoScan;
    const body = document.getElementById("repoModalBody");
    if (!scan || !scan.pages || !scan.pages.length) {
      body.innerHTML = `<p style="color:#94a3b8;">No local HTML pages scanned yet. Configure a valid <code>Local HTML Repo Path</code> in ⚙ Profile.</p>`;
    } else {
      body.innerHTML = `
        <p class="panel-desc" style="margin-bottom:12px;">
          Path: <code>${escapeHtml(scan.repo_path)}</code> · Mode: <code>${escapeHtml(scan.mode)}</code> ·
          <strong>${scan.page_count}</strong> existing pages protected from duplicate rewrites.
        </p>
        <div class="table-wrap">
          <table class="clusters-table">
            <thead><tr><th>File Path</th><th>Title / Topic</th><th>Protected Angle Fingerprint</th></tr></thead>
            <tbody>
              ${scan.pages
                .map(
                  (p) => `<tr>
                  <td><code>${escapeHtml(p.rel_path)}</code></td>
                  <td>${escapeHtml(p.title)}</td>
                  <td><span class="badge badge-muted">${escapeHtml(p.fingerprint)}</span></td>
                </tr>`
                )
                .join("")}
            </tbody>
          </table>
        </div>`;
    }
    document.getElementById("repoModal").classList.remove("hidden");
  });

  document.getElementById("editProfileBtn").addEventListener("click", () => {
    const p = state.activeProfile || {};
    document.getElementById("profName").value = p.name || "";
    document.getElementById("profId").value = p.id || "";
    document.getElementById("profDomain").value = p.domain || "";
    document.getElementById("profRepoPath").value = p.repo_path || "";
    document.getElementById("profLang").value = p.language || "en";
    document.getElementById("profCountry").value = p.country || "us";
    document.getElementById("profTrendsGeo").value = p.trends_geo || "";
    document.getElementById("profAnchor").value = p.anchor_keyword || "seo";
    document.getElementById("profBaseDir").value = p.article_base_dir || "articles";
    document.getElementById("profileModal").classList.remove("hidden");
  });

  document.getElementById("newProfileBlankBtn").addEventListener("click", () => {
    document.getElementById("profName").value = "My New Website";
    document.getElementById("profId").value = "my-new-website";
    document.getElementById("profDomain").value = "https://example.com";
    document.getElementById("profRepoPath").value = "";
    document.getElementById("profLang").value = "en";
    document.getElementById("profCountry").value = "us";
    document.getElementById("profTrendsGeo").value = "";
    document.getElementById("profAnchor").value = "guide";
    document.getElementById("profBaseDir").value = "blog";
  });

  document.getElementById("saveProfileBtn").addEventListener("click", async () => {
    const existing = state.activeProfile || {};
    const newId = document.getElementById("profId").value.trim();
    const isSame = existing.id === newId;
    const payload = {
      ...(isSame ? existing : {}),
      name: document.getElementById("profName").value.trim(),
      id: newId,
      domain: document.getElementById("profDomain").value.trim(),
      repo_path: document.getElementById("profRepoPath").value.trim(),
      language: document.getElementById("profLang").value.trim() || "en",
      country: document.getElementById("profCountry").value.trim() || "us",
      trends_geo: document.getElementById("profTrendsGeo").value.trim(),
      anchor_keyword: document.getElementById("profAnchor").value.trim() || "seo",
      article_base_dir: document.getElementById("profBaseDir").value.trim() || "articles",
    };
    const res = await apiFetch("/api/profiles", { method: "POST", body: JSON.stringify(payload) });
    document.getElementById("profileModal").classList.add("hidden");
    await loadProfiles(res.profile.id);
    showToast(`Saved profile: ${res.profile.name}`);
  });

  document.getElementById("copyPromptBtn").addEventListener("click", () => {
    navigator.clipboard.writeText(document.getElementById("briefPromptBox").value);
    showToast("Copied Antigravity Build Prompt to clipboard!");
  });

  document.getElementById("copyBriefBtn").addEventListener("click", () => {
    navigator.clipboard.writeText(document.getElementById("briefMarkdownBox").value);
    showToast("Copied Markdown Content Brief to clipboard!");
  });

  document.getElementById("downloadBriefBtn").addEventListener("click", () => {
    if (!state.activeBriefData) return;
    const blob = new Blob([state.activeBriefData.brief_markdown], { type: "text/markdown;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `brief-${state.activeBriefData.primary_keyword.replace(/\s+/g, "-")}.md`;
    a.click();
  });

  document.getElementById("briefAddToKanbanBtn").addEventListener("click", async () => {
    if (!state.activeBriefCluster || !state.activeBriefData) return;
    await addClusterToKanban(
      state.activeBriefCluster.primary_keyword,
      "planned",
      state.activeBriefData.brief_markdown
    );
  });

  document.getElementById("briefRunTrendsBtn").addEventListener("click", async () => {
    if (!state.activeBriefCluster) return;
    showToast("Checking Google Trends share for in-article concepts...");
    await openBriefForKeyword(state.activeBriefCluster.primary_keyword, {
      runTrends: true,
      forceRefresh: true,
    });
  });

  document.getElementById("addCustomBriefKwBtn").addEventListener("click", async () => {
    if (!state.activeBriefCluster) return;
    const kwInput = document.getElementById("customBriefKwInput");
    const roleSel = document.getElementById("customBriefKwRole");
    const kw = kwInput.value.trim().toLowerCase();
    if (!kw) return;
    const pk = state.activeBriefCluster.primary_keyword;
    const ak = state.articleKeywordsCache[pk] || {
      primary_keyword: pk,
      groups: { h2: [], semantic: [], faq: [] },
    };
    const role = roleSel.value || "semantic";
    ak.groups[role] = ak.groups[role] || [];
    ak.groups[role].unshift({
      keyword: kw,
      role_code: role,
      role_label: role === "h2" ? "Subtopic <h2> Heading" : role === "faq" ? "FAQ Question" : "In-Topic Entity",
      topic_score: 95,
      evidence: "Added manually by editor",
      usage:
        role === "h2"
          ? `Dedicate an <h2> section to '${kw}'.`
          : role === "faq"
          ? `Answer '${kw}?' concisely in the FAQPage section.`
          : `Weave '${kw}' naturally into body paragraphs.`,
      selected: true,
    });
    kwInput.value = "";
    state.articleKeywordsCache[pk] = ak;
    await openBriefForKeyword(pk, { articleKeywords: ak });
    showToast(`Added "${kw}" to in-article brief!`);
  });

  document.getElementById("csvImportBtn").addEventListener("click", () => {
    document.getElementById("csvModal").classList.remove("hidden");
  });

  document.getElementById("csvFileInput").addEventListener("change", (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      document.getElementById("csvTextInput").value = String(reader.result || "");
    };
    reader.readAsText(file);
  });

  document.getElementById("runCsvImportBtn").addEventListener("click", async () => {
    const csvText = document.getElementById("csvTextInput").value.trim();
    if (!csvText) return;
    const res = await apiFetch("/api/import-csv", {
      method: "POST",
      body: JSON.stringify({ csv_text: csvText, source: "csv" }),
    });
    document.getElementById("csvModal").classList.add("hidden");
    showToast(`Imported metrics for ${res.imported_count} keywords! Re-run search to merge.`);
  });

  document.querySelectorAll(".modal-close").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById(btn.getAttribute("data-close")).classList.add("hidden");
    });
  });
  document.querySelectorAll(".modal-backdrop").forEach((bd) => {
    bd.addEventListener("click", (e) => {
      if (e.target === bd) bd.classList.add("hidden");
    });
  });
}
