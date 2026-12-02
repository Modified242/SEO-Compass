/* SEO Compass — Main ES6 Entrypoint Module */

import { apiFetch, generateBrief } from "./api.js";
import { applyThemeAttributes, state, toggleColorMode } from "./state.js";
import {
  buildFallbackRecommendationsFromClusters,
  populateAngleFilterOptions,
  renderClustersTable,
  renderKeywords,
  renderRecommendationsPanel,
} from "./ui_clusters.js";
import {
  addClusterToKanban,
  refreshAstroRadar,
  refreshKanban,
  triggerTransitAutoBriefs,
} from "./ui_kanban.js";
import {
  openBriefForKeyword,
  openRepoAndSocialAuditModal,
  runOracleMiningModal,
} from "./ui_modals.js";
import { downloadTextFile, escapeHtml, showToast } from "./utils.js";

document.addEventListener("DOMContentLoaded", async () => {
  applyThemeAttributes();
  bindEvents();
  await loadProfiles();
});

async function loadProfiles(selectId = null) {
  const data = await apiFetch("/api/profiles");
  state.profiles = data.profiles || [];
  const sel = document.getElementById("profileSelect");
  sel.innerHTML = state.profiles
    .map(
      (p) =>
        `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)} (${escapeHtml(p.language.toUpperCase())})</option>`
    )
    .join("");

  const targetId =
    selectId ||
    (state.activeProfile && state.activeProfile.id) ||
    (state.profiles[0] && state.profiles[0].id);
  const chosen = state.profiles.find((p) => p.id === targetId) || state.profiles[0];
  if (chosen) {
    sel.value = chosen.id;
    await activateProfile(chosen);
  }
}

async function activateProfile(profile) {
  state.activeProfile = profile;
  applyThemeAttributes();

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
    t.astro_radar_enabled ? refreshAstroRadar(runSeedFromChip) : Promise.resolve(),
  ]);

  if (state.clusters.length > 0) {
    renderRecommendationsPanel(runSeedFromChip);
    renderClustersTable();
  }
}

function applyVisibilityFromToggles() {
  const t = (state.activeProfile && state.activeProfile.toggles) || {};
  document.getElementById("astroRadarSection").classList.toggle("hidden", !t.astro_radar_enabled);
  document.getElementById("kanbanSection").classList.toggle("hidden", !t.kanban_enabled);
}

function runSeedFromChip(seed) {
  document.getElementById("seedInput").value = seed;
  runKeywordResearch();
}

async function refreshRepoScan() {
  if (!state.activeProfile) return;
  const dot = document.getElementById("repoStatusDot");
  const txt = document.getElementById("repoSummaryText");
  try {
    const scan = await apiFetch(
      `/api/repo-scan?profile_id=${encodeURIComponent(state.activeProfile.id)}`
    );
    state.repoScan = scan;
    if (scan.accessible) {
      dot.className = "dot dot-green";
      txt.textContent = `${scan.page_count} Pages · Social ${scan.avg_social_score ?? 0}%`;
    } else if (!scan.repo_path) {
      dot.className = "dot dot-amber";
      txt.textContent = "No Local Repo Configured";
    } else {
      dot.className = "dot dot-amber";
      txt.textContent = `Repo Unavailable (${scan.mode})`;
    }
  } catch (_) {
    dot.className = "dot dot-amber";
    txt.textContent = "Repo Scan Error";
  }
}

async function refreshHistory() {
  if (!state.activeProfile) return;
  const data = await apiFetch(
    `/api/history?profile_id=${encodeURIComponent(state.activeProfile.id)}`
  );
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
        `<button class="seed-chip history-chip" data-id="${r.id}">↺ ${escapeHtml(r.seed_query)} <span class="chip-meta">(${r.cluster_count})</span></button>`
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
      renderRecommendationsPanel(runSeedFromChip);
      document.getElementById("resultsSection").classList.remove("hidden");
      renderClustersTable();
      showToast(`Loaded saved run: ${rec.seed_query}`);
    });
  });
}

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
    const res = await generateBrief(seedRaw, {
      profile_id: state.activeProfile.id,
      seed: seedRaw,
      deep_mode: document.getElementById("deepModeCheck").checked,
      trends_enabled: document.getElementById("toggleTrends").checked,
      serp_enabled: document.getElementById("toggleSerp").checked,
    });

    state.clusters = res.clusters || [];
    state.recommendations =
      res.recommendations || buildFallbackRecommendationsFromClusters(state.clusters);
    state.lastTelemetry = res;
    populateAngleFilterOptions();
    renderRecommendationsPanel(runSeedFromChip);
    renderKeywords(res);
    document.getElementById("resultsSection").classList.remove("hidden");
    renderClustersTable();
    await refreshHistory();
    showToast(`Evaluated ${res.raw_keyword_count} queries into ${res.cluster_count} article angles!`);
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
    const data = await apiFetch(
      `/api/smart-discovery?profile_id=${encodeURIComponent(state.activeProfile.id)}`
    );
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
          `<button class="seed-chip smart-chip" data-seed="${escapeHtml(s.seed)}" title="${escapeHtml(s.reason)}">✨ ${escapeHtml(s.seed)} <span class="chip-meta">· ${escapeHtml(s.category)}</span></button>`
      )
      .join("");
    list.querySelectorAll(".smart-chip").forEach((chip) => {
      chip.addEventListener("click", () => runSeedFromChip(chip.getAttribute("data-seed")));
    });
    showToast(`Generated ${seeds.length} unwritten topic seeds.`);
  } catch (err) {
    showToast(`Discovery error: ${err.message}`);
  } finally {
    btn.disabled = false;
  }
}

function bindEvents() {
  document.getElementById("themeToggleBtn").addEventListener("click", () => {
    const mode = toggleColorMode();
    showToast(`Switched to ${mode} theme`);
  });

  document.getElementById("profileSelect").addEventListener("change", async (e) => {
    const chosen = state.profiles.find((p) => p.id === e.target.value);
    if (chosen) {
      state.clusters = [];
      state.recommendations = null;
      document.getElementById("recommendationsSection").classList.add("hidden");
      document.getElementById("extractedKeywordsSection").classList.add("hidden");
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
        await refreshAstroRadar(runSeedFromChip);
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
  document.getElementById("autoTransitBriefsBtn").addEventListener("click", triggerTransitAutoBriefs);

  document.getElementById("tableFilterInput").addEventListener("input", renderClustersTable);
  document.getElementById("intentFilterSelect").addEventListener("change", renderClustersTable);
  document.getElementById("angleFilterSelect").addEventListener("change", renderClustersTable);

  document.getElementById("repoInspectBtn").addEventListener("click", openRepoAndSocialAuditModal);

  // Manual Repo Refresh
  document.getElementById("repoRefreshBtn").addEventListener("click", async () => {
    const btn = document.getElementById("repoRefreshBtn");
    const txt = document.getElementById("repoSummaryText");
    btn.disabled = true;
    txt.textContent = "Scanning...";

    try {
      await refreshRepoScan();
      showToast("Local repository scan updated!");
    } finally {
      btn.disabled = false;
    }
  });

  // Oracle Miner Modal
  document.getElementById("oracleMinerBtn").addEventListener("click", () => {
    document.getElementById("oracleModal").classList.remove("hidden");
  });
  document.getElementById("runOracleBtn").addEventListener("click", runOracleMiningModal);

  // Edge D1 SQL Export
  document.getElementById("exportD1Btn").addEventListener("click", async () => {
    const resp = await fetch("/api/db/export?target=d1");
    const sqlText = await resp.text();
    downloadTextFile("seo-compass-d1-export.sql", sqlText, "application/sql;charset=utf-8");
    showToast("Downloaded Cloudflare D1 SQL migration & data dump!");
  });

  // Profile Modal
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
    document.getElementById("profTheme").value = p.theme || "mystic";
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
    document.getElementById("profTheme").value = "ocean";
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
      theme: document.getElementById("profTheme").value || "mystic",
    };
    const res = await apiFetch("/api/profiles", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    document.getElementById("profileModal").classList.add("hidden");
    await loadProfiles(res.profile.id);
    showToast(`Saved profile: ${res.profile.name}`);
  });

  // Brief Modal buttons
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
    downloadTextFile(
      `brief-${state.activeBriefData.primary_keyword.replace(/\s+/g, "-")}.md`,
      state.activeBriefData.brief_markdown,
      "text/markdown;charset=utf-8"
    );
  });

  document.getElementById("briefAddToKanbanBtn").addEventListener("click", async () => {
    if (!state.activeBriefCluster || !state.activeBriefData) return;
    await addClusterToKanban(
      state.activeBriefCluster.primary_keyword,
      "planned",
      state.activeBriefData.brief_markdown,
      () => {
        renderRecommendationsPanel(runSeedFromChip);
        renderClustersTable();
      }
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
      role_label:
        role === "h2" ? "Subtopic <h2> Heading" : role === "faq" ? "FAQ Question" : "In-Topic Entity",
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

  // CSV Modal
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
    showToast(`Imported metrics for ${res.imported_count} keywords!`);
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
