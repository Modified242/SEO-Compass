/* Modals: Content Brief + In-Article Picker, SERP Peek, Repo Social Audit & Oracle Q&A Miner (ES6 Module) */

import { apiFetch, getExtractionMode } from "./api.js";
import { state } from "./state.js";
import { escapeHtml, showToast } from "./utils.js";

export async function openBriefForTopicObj(rec, opts = {}) {
  if (!rec || !state.activeProfile) return;
  const pk = String(rec.primary_keyword || rec.topic || "").trim().toLowerCase();
  if (!pk) return;
  let existing = state.clusters.find((c) => c.primary_keyword === pk);
  if (!existing) {
    existing = {
      primary_keyword: pk,
      cluster_title: pk.replace(/\b\w/g, (ch) => ch.toUpperCase()),
      opportunity_score: Number(rec.score || rec.opportunity_score || 75),
      intent: rec.intent || "Informational",
      funnel: "Multi-Channel Discovery",
      angle: "general",
      repo_badge: rec.site_status || "New Topic",
      trend_tag: rec.trend_tag || "",
      source_label: rec.source || "Multi-Channel",
      competitor_url: rec.competitor_url || "",
      live_status_code: rec.status_code || "unique",
      live_similarity: rec.similarity || 0,
      live_matched_title: rec.matched_article || "",
      live_matched_url: rec.matched_url || "",
      title_fix: rec.title_fix || null,
      action_type: rec.action_type || (rec.title_fix ? "title_fix" : "new_page"),
      supporting_keywords: [],
      question_keywords: [],
      pillar_links: [],
      matched_widgets: [],
    };
    state.clusters = [existing, ...state.clusters];
  } else if (rec.title_fix && !existing.title_fix) {
    existing.title_fix = rec.title_fix;
  }
  await openBriefForKeyword(pk, opts);
}

export async function openBriefForKeyword(primaryKw, opts = {}) {
  const cluster = state.clusters.find((c) => c.primary_keyword === primaryKw);
  if (!cluster || !state.activeProfile) return;

  state.activeBriefCluster = cluster;
  const serpData = state.serpCache[primaryKw] || null;
  const modal = document.getElementById("briefModal");
  const loadingBanner = document.getElementById("briefLoadingBanner");
  const contentWrap = document.getElementById("briefContentWrap");

  document.getElementById("briefModalTitle").textContent = `📝 Content Brief & In-Topic Keywords: "${cluster.primary_keyword}"`;
  modal.classList.remove("hidden");

  const extractionMode = getExtractionMode();
  const akCacheKey = `${primaryKw}::${extractionMode}`;
  const cachedAk = opts.forceRefresh
    ? null
    : opts.articleKeywords || state.articleKeywordsCache[akCacheKey] || null;
  const isLiveFetch = !cachedAk || !!opts.runTrends;

  if (isLiveFetch) {
    loadingBanner.classList.remove("hidden");
    if (!state.activeBriefData || state.activeBriefData.primary_keyword !== primaryKw) {
      contentWrap.classList.add("dim-loading");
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
        extraction_mode: extractionMode,
        brief_mode: opts.briefMode || null,
      }),
    });
    state.activeBriefData = brief;
    if (brief.article_keywords) {
      state.articleKeywordsCache[akCacheKey] = brief.article_keywords;
      state.articleKeywordsCache[primaryKw] = brief.article_keywords;
    }

    const xrayBanner = document.getElementById("briefXrayBanner");
    if (xrayBanner) {
      const blocks = [];
      const tf = brief.title_fix;
      if (tf && tf.rel_path) {
        const missingHtml = (tf.missing_title_words || [])
          .map((w) => `<span class="missing-word-chip">+${escapeHtml(w)}</span>`)
          .join("");
        const isFixMode = brief.action_type === "title_fix";
        const toggleLabel = isFixMode ? "Switch to New Article Prompt" : "Use Surgical Title-Fix Prompt";
        const nextMode = isFixMode ? "new_page" : "title_fix";
        blocks.push(`
          <div class="title-fix-callout">
            <div>
              <strong>Title-Fix Quick Win:</strong> Existing page <code>${escapeHtml(tf.rel_path)}</code> is missing ${missingHtml} in <code>&lt;title&gt;</code>
              <div class="proof-note">Current: "${escapeHtml(tf.existing_title || "")}" → Suggested: "${escapeHtml(tf.suggested_title || "")}"</div>
            </div>
            <div class="flex-gap-sm">
              <button class="btn btn-secondary btn-xs" id="briefToggleFixModeBtn" data-mode="${nextMode}">${toggleLabel}</button>
            </div>
          </div>
        `);
      }
      const x = brief.serp_xray;
      if (x && x.analyzed_count > 0) {
        const xCls =
          x.beatable_score >= 75
            ? "badge-green"
            : x.beatable_score >= 55
            ? "badge-cyan"
            : x.beatable_score >= 35
            ? "badge-amber"
            : "badge-red";
        blocks.push(`
          <div class="xray-card">
            <div class="xray-header">
              <span class="badge ${xCls}">SERP Beatable Score: ${x.beatable_score}/100 · ${escapeHtml(x.beatable_label)}</span>
              <div class="xray-metrics">
                <span class="badge badge-green">UGC/Forums: ${x.ugc_count}</span>
                <span class="badge badge-cyan">Weak Titles: ${x.weak_title_count}/${x.analyzed_count}</span>
                <span class="badge badge-amber">Stale Years: ${x.stale_year_count}</span>
                <span class="badge badge-muted">Giants: ${x.mega_authority_count}</span>
              </div>
            </div>
          </div>
        `);
      }
      if (blocks.length) {
        xrayBanner.innerHTML = blocks.join("");
        xrayBanner.classList.remove("hidden");
        const modeBtn = document.getElementById("briefToggleFixModeBtn");
        if (modeBtn) {
          modeBtn.addEventListener("click", () => {
            openBriefForKeyword(primaryKw, {
              articleKeywords: brief.article_keywords,
              briefMode: modeBtn.getAttribute("data-mode"),
            });
          });
        }
      } else {
        xrayBanner.innerHTML = "";
        xrayBanner.classList.add("hidden");
      }
    }

    const llmProv =
      brief.llm_strategy && brief.llm_strategy.provider_used
        ? `${brief.llm_strategy.provider_used} (${brief.llm_strategy.model_used})`
        : "local_deterministic";
    const schemaBadge =
      brief.schema_validation && brief.schema_validation.schema_org_valid
        ? `<span class="badge badge-green">JSON-LD Valid (${escapeHtml((brief.schema_validation.detected_types || []).join(", "))})</span>`
        : `<span class="badge badge-amber">Schema Warning</span>`;

    document.getElementById("briefMetaCards").innerHTML = `
      <div class="meta-preview-box">
        <div class="flex-between">
          <span class="field-label">&lt;title&gt; (${brief.seo_title.length} chars)</span>
          <span class="badge badge-cyan">Strategy: ${escapeHtml(llmProv)}</span>
        </div>
        <div class="meta-preview-title">${escapeHtml(brief.seo_title)}</div>
      </div>
      <div class="meta-preview-box">
        <div class="flex-between">
          <span class="field-label">&lt;meta description&gt; (${brief.meta_description.length} chars)</span>
          ${schemaBadge}
        </div>
        <div class="meta-preview-desc">${escapeHtml(brief.meta_description)}</div>
      </div>
    `;

    renderInBriefKeywordPicker(primaryKw, brief.article_keywords);
    document.getElementById("briefPromptBox").value = brief.antigravity_prompt || "";
    document.getElementById("briefMarkdownBox").value = brief.brief_markdown || "";
  } catch (err) {
    showToast(`Brief error: ${err.message}`);
  } finally {
    loadingBanner.classList.add("hidden");
    contentWrap.classList.remove("dim-loading");
  }
}

function renderInBriefKeywordPicker(primaryKw, ak) {
  const bucketsEl = document.getElementById("briefKwBuckets");
  const telemetryEl = document.getElementById("briefKwTelemetry");
  const countBadge = document.getElementById("briefKwCountBadge");

  if (!ak || !ak.groups) {
    bucketsEl.innerHTML = `<p class="muted-note">No in-article topic keywords available.</p>`;
    countBadge.textContent = "0 Selected";
    return;
  }

  const groups = ak.groups;
  const allRows = [...(groups.h2 || []), ...(groups.semantic || []), ...(groups.faq || [])];
  const selectedCount = allRows.filter((k) => k.selected !== false).length;
  countBadge.textContent = `${selectedCount} / ${allRows.length} Included in Brief`;

  telemetryEl.innerHTML = `Mined from <strong>${ak.serp_docs_analyzed || 0}</strong> ranking SERP articles (<strong>${ak.serp_concepts_mined || 0}</strong> competitor sub-concepts) + <strong>${ak.domain_concepts_seeded || 0}</strong> domain entities · Validated via <strong>${ak.suggest_prompts_run || 0}</strong> Chrome Suggest prompts (<code>${escapeHtml(ak.autocomplete_status || "n/a")}</code>).`;

  const bucketDefs = [
    { key: "h2", title: "📑 Subtopic &lt;h2&gt; Keywords", subtitle: "Dedicate a section" },
    { key: "semantic", title: "🧠 In-Topic Concepts &amp; Entities", subtitle: "Weave into body copy" },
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
                <div class="flex-1">
                  <div class="flex-between">
                    <span class="brief-kw-name">${escapeHtml(item.keyword)}</span>
                    <span class="badge ${scoreCls}" title="In-Article Topic Score">${score}</span>
                  </div>
                  <div class="brief-kw-proof">${escapeHtml(item.evidence || "Custom keyword")}</div>
                </div>
              </label>`;
            })
            .join("")
        : `<div class="muted-note">No items in this bucket yet.</div>`;

      return `<div class="brief-bucket-col">
        <div class="brief-bucket-heading">
          <span>${b.title}</span>
          <span class="bucket-sub">${b.subtitle}</span>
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

export async function openSerpPeekForKeyword(primaryKw, onUpdated = null) {
  const modal = document.getElementById("serpModal");
  const body = document.getElementById("serpModalBody");
  document.getElementById("serpModalTitle").textContent = `🔍 Live Top-20 SERP: "${primaryKw}"`;
  body.innerHTML = `<p class="muted-note">Fetching live organic top 20 &amp; extracting competitor headings...</p>`;
  modal.classList.remove("hidden");

  try {
    const serp = await apiFetch("/api/serp-peek", {
      method: "POST",
      body: JSON.stringify({ keyword: primaryKw, fetch_headings: true }),
    });
    state.serpCache[primaryKw] = serp;
    if (onUpdated) onUpdated();

    const badgeCls =
      serp.openness_level === "high"
        ? "badge-green"
        : serp.openness_level === "low"
        ? "badge-red"
        : "badge-amber";

    const x = serp.serp_xray || null;
    let xrayHtml = "";
    if (x && x.analyzed_count > 0) {
      const xCls =
        x.beatable_score >= 75
          ? "badge-green"
          : x.beatable_score >= 55
          ? "badge-cyan"
          : x.beatable_score >= 35
          ? "badge-amber"
          : "badge-red";
      const sigHtml = (x.signals || [])
        .map((s) => `<li>${escapeHtml(s)}</li>`)
        .join("");
      xrayHtml = `
        <div class="xray-card">
          <div class="xray-header">
            <span class="badge ${xCls}">SERP Beatable Score: ${x.beatable_score}/100 · ${escapeHtml(x.beatable_label)}</span>
            <div class="xray-metrics">
              <span class="badge badge-green">UGC/Forums: ${x.ugc_count}</span>
              <span class="badge badge-cyan">Weak Titles: ${x.weak_title_count}/${x.analyzed_count}</span>
              <span class="badge badge-amber">Stale Years: ${x.stale_year_count}</span>
              <span class="badge badge-muted">Giants: ${x.mega_authority_count}</span>
            </div>
          </div>
          ${sigHtml ? `<ul class="xray-signals">${sigHtml}</ul>` : ""}
        </div>
      `;
    }

    const rowsHtml = (serp.results || [])
      .map((r) => {
        const tierBadge =
          r.tier === "weak_spot_ugc"
            ? `<span class="badge badge-green">🟢 Weak Spot (Forum/UGC)</span>`
            : r.tier === "authority_giant"
            ? `<span class="badge badge-red">🏛️ Authority Giant</span>`
            : `<span class="badge badge-cyan">📘 Indie / Niche Site</span>`;
        const extraFlags = [
          r.weak_title ? `<span class="badge badge-amber">Weak Title</span>` : "",
          r.stale_year ? `<span class="badge badge-muted">Stale ${escapeHtml(r.stale_year)}</span>` : "",
        ]
          .filter(Boolean)
          .join(" ");
        const h2List =
          r.headings && r.headings.length
            ? `<div class="serp-headings-line"><strong>H2/H3 Outline:</strong> ${r.headings.map((h) => escapeHtml(h)).join(" · ")}</div>`
            : "";
        return `<div class="serp-row">
          <div class="flex-between">
            <div><strong>#${r.position}</strong> · <span class="text-cyan">${escapeHtml(r.domain)}</span></div>
            <div class="flex-gap-sm">${extraFlags}${tierBadge}</div>
          </div>
          <div class="serp-title-wrap">
            <a href="${escapeHtml(r.url)}" target="_blank" rel="noopener" class="serp-link">${escapeHtml(r.title)} ↗</a>
          </div>
          ${r.snippet ? `<div class="serp-snippet">${escapeHtml(r.snippet)}</div>` : ""}
          ${h2List}
        </div>`;
      })
      .join("");

    body.innerHTML = `
      <div class="flex-between mb-sm">
        <span class="badge ${badgeCls}">${escapeHtml(serp.openness_label)}</span>
        <button class="btn btn-primary btn-sm" id="serpToBriefBtn">📝 Open Content Brief (with SERP X-Ray)</button>
      </div>
      ${xrayHtml}
      ${rowsHtml || `<p class="muted-note">No organic rows returned (${escapeHtml(serp.source_status)}).</p>`}
    `;

    const briefBtn = document.getElementById("serpToBriefBtn");
    if (briefBtn) {
      briefBtn.addEventListener("click", () => {
        modal.classList.add("hidden");
        openBriefForKeyword(primaryKw);
      });
    }
  } catch (err) {
    body.innerHTML = `<p class="error-note">SERP Peek failed: ${escapeHtml(err.message)}</p>`;
  }
}

export function openRepoAndSocialAuditModal() {
  const scan = state.repoScan;
  const body = document.getElementById("repoModalBody");
  if (!scan || !scan.pages || !scan.pages.length) {
    body.innerHTML = `<p class="muted-note">No local HTML pages scanned yet. Configure a valid <code>Local HTML Repo Path</code> in ⚙ Profile.</p>`;
  } else {
    body.innerHTML = `
      <p class="panel-desc mb-sm">
        Path: <code>${escapeHtml(scan.repo_path)}</code> · Mode: <code>${escapeHtml(scan.mode)}</code> ·
        <strong>${scan.page_count}</strong> protected pages · Avg Social Shareability Score: <strong>${scan.avg_social_score ?? 0}/100</strong>
      </p>
      <div class="table-wrap">
        <table class="clusters-table">
          <thead>
            <tr>
              <th>File Path</th>
              <th>Protected Angle Fingerprint</th>
              <th>Social Audit (OG / X / IG / Pinterest)</th>
              <th>JSON-LD</th>
            </tr>
          </thead>
          <tbody>
            ${scan.pages
              .map((p) => {
                const soc = p.social_audit || {};
                const sScore = soc.social_score ?? 0;
                const sCls = sScore >= 80 ? "badge-green" : sScore >= 50 ? "badge-amber" : "badge-red";
                const pf = soc.platform_fit || {};
                const issuesTxt =
                  soc.issues && soc.issues.length
                    ? `<div class="proof-note">${escapeHtml(soc.issues.slice(0, 2).join(" · "))}</div>`
                    : "";
                return `<tr>
                  <td>
                    <code>${escapeHtml(p.rel_path)}</code>
                    <div class="proof-note">${escapeHtml(p.title)}</div>
                  </td>
                  <td><span class="badge badge-muted">${escapeHtml(p.fingerprint)}</span></td>
                  <td>
                    <span class="badge ${sCls}">Social ${sScore}/100</span>
                    <span class="badge badge-muted">${escapeHtml(soc.aspect_ratio_label || "n/a")}</span>
                    <div class="proof-note">X/OG: ${escapeHtml(pf.x_opengraph_191_1 || "?")} · IG: ${escapeHtml(pf.instagram_4_5_or_1_1 || "?")} · Pin: ${escapeHtml(pf.pinterest_2_3_vertical || "?")}</div>
                    ${issuesTxt}
                  </td>
                  <td><span class="badge ${p.json_ld_count > 0 ? "badge-green" : "badge-muted"}">${p.json_ld_count || 0} block(s)</span></td>
                </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`;
  }
  document.getElementById("repoModal").classList.remove("hidden");
}

export async function runOracleMiningModal() {
  const topicInput = document.getElementById("oracleTopicInput");
  const topic = (topicInput && topicInput.value.trim()) || "tarot";
  const outEl = document.getElementById("oracleResultsWrap");
  outEl.innerHTML = `<p class="muted-note">🔮 Mining conversational seeker queries for "${escapeHtml(topic)}"...</p>`;

  try {
    const res = await apiFetch("/api/oracle-mining", {
      method: "POST",
      body: JSON.stringify({
        profile_id: (state.activeProfile && state.activeProfile.id) || "astro-insight",
        topic,
      }),
    });
    const qsHtml = (res.questions || [])
      .slice(0, 14)
      .map(
        (q) => `<tr>
          <td><strong>${escapeHtml(q.question)}</strong></td>
          <td><span class="badge badge-purple">${escapeHtml(q.category)}</span></td>
          <td>${q.chrome_relevance}</td>
        </tr>`
      )
      .join("");

    outEl.innerHTML = `
      <label class="field-label">Generated AI Oracle System Prompt Grounding Pack</label>
      <textarea id="oraclePromptTextarea" class="code-box" rows="6" readonly>${escapeHtml(res.oracle_system_prompt_snippet || "")}</textarea>
      <div class="mt-xs mb-sm">
        <button class="btn btn-primary btn-xs" id="copyOraclePromptBtn">📋 Copy System Prompt Pack</button>
      </div>
      <div class="table-wrap">
        <table class="clusters-table">
          <thead><tr><th>Mined Conversational Query</th><th>Oracle Domain</th><th>Chrome Rel</th></tr></thead>
          <tbody>${qsHtml}</tbody>
        </table>
      </div>
    `;
    const copyBtn = document.getElementById("copyOraclePromptBtn");
    if (copyBtn) {
      copyBtn.addEventListener("click", () => {
        navigator.clipboard.writeText(res.oracle_system_prompt_snippet || "");
        showToast("Copied AI Oracle System Prompt Pack!");
      });
    }
  } catch (err) {
    outEl.innerHTML = `<p class="error-note">Oracle mining error: ${escapeHtml(err.message)}</p>`;
  }
}

export function openKeywordRecommenderModal(primaryKw) {
  const cluster = state.clusters.find((c) => c.primary_keyword === primaryKw);
  if (!cluster) return;

  const modal = document.getElementById("kwRecommenderModal");
  const body = document.getElementById("kwRecModalBody");
  document.getElementById("kwRecModalTitle").textContent = `📊 Cluster Phrasing Variants: "${cluster.primary_keyword}"`;

  const recs = cluster.recommended_keywords || [];
  const rowsHtml = recs
    .map(
      (rk) => `<tr>
        <td><strong>${escapeHtml(rk.keyword)}</strong><div class="proof-note">${escapeHtml(rk.evidence_summary || "")}</div></td>
        <td><span class="badge badge-cyan">${escapeHtml(rk.role)}</span></td>
        <td><strong>${rk.selection_score}</strong></td>
        <td>${rk.chrome_relevance}</td>
        <td>#${rk.best_rank}</td>
      </tr>`
    )
    .join("");

  body.innerHTML = `
    <div class="meta-preview-box mb-sm">
      <div class="flex-between">
        <div>
          <div class="field-label text-green">Primary Phrasing Selection Proof</div>
          <div class="metric-text-sm">${escapeHtml(cluster.primary_recommendation_proof || "")}</div>
        </div>
        <button class="btn btn-primary btn-sm" id="kwModalToBriefBtn">📝 Open In-Article Brief Recommender</button>
      </div>
    </div>
    <div class="table-wrap">
      <table class="clusters-table">
        <thead><tr><th>Cluster Variant</th><th>Role</th><th>Score</th><th>Chrome Rel</th><th>Slot</th></tr></thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>
  `;

  document.getElementById("kwModalToBriefBtn").addEventListener("click", () => {
    modal.classList.add("hidden");
    openBriefForKeyword(cluster.primary_keyword);
  });

  modal.classList.remove("hidden");
}
