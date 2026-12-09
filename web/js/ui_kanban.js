/* Kanban Editorial Tracker & Celestial Event Radar UI (ES6 Module) */

import { apiFetch } from "./api.js";
import { state } from "./state.js";
import { escapeHtml, showToast } from "./utils.js";

export async function refreshAstroRadar(onSelectSeed) {
  try {
    const data = await apiFetch("/api/astro-radar?days=75");
    const grid = document.getElementById("astroRadarGrid");
    const events = (data.events || []).slice(0, 8);
    grid.innerHTML = events
      .map((ev) => {
        const badgeCls =
          ev.urgency === "high"
            ? "badge-green"
            : ev.urgency === "medium"
            ? "badge-amber"
            : "badge-muted";
        return `<div class="radar-card">
          <div>
            <div class="radar-card-top">
              <span>${escapeHtml(ev.date)} (${ev.days_away}d away)</span>
              <span class="badge ${badgeCls}">${escapeHtml(ev.window_badge)}</span>
            </div>
            <div class="radar-event-title">${escapeHtml(ev.title)}</div>
          </div>
          <div class="radar-card-bottom">
            <code class="mono-dim">${escapeHtml(ev.recommended_seed)}</code>
            <button class="btn btn-ghost btn-xs radar-seed-btn" data-seed="${escapeHtml(ev.recommended_seed)}">Research →</button>
          </div>
        </div>`;
      })
      .join("");

    grid.querySelectorAll(".radar-seed-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const seed = btn.getAttribute("data-seed");
        if (onSelectSeed) onSelectSeed(seed);
      });
    });
  } catch (err) {
    console.error("Astro radar error:", err);
  }
}

export async function triggerTransitAutoBriefs() {
  if (!state.activeProfile) return;
  const btn = document.getElementById("autoTransitBriefsBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await apiFetch("/api/astro-radar/auto-briefs", {
      method: "POST",
      body: JSON.stringify({ profile_id: state.activeProfile.id }),
    });
    await refreshKanban();
    showToast(
      res.drafted_count > 0
        ? `Auto-drafted ${res.drafted_count} upcoming transit brief(s) into Kanban!`
        : `All ${res.events_checked} upcoming transits are already covered or planned.`
    );
  } catch (err) {
    showToast(`Auto-brief error: ${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

export async function refreshKanban() {
  if (!state.activeProfile) return;
  const data = await apiFetch(`/api/kanban?profile_id=${encodeURIComponent(state.activeProfile.id)}`);
  state.kanbanItems = data.items || [];
  renderKanban();
}

export async function addClusterToKanban(primaryKw, status = "planned", briefMd = "", onUpdated = null) {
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
  if (onUpdated) onUpdated();
  showToast(`Saved "${primaryKw}" to Kanban (${status}).`);
}

export function renderKanban() {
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
        const noteHtml = item.notes
          ? `<div class="kanban-card-note">${escapeHtml(item.notes)}</div>`
          : "";
        const liveHtml = item.live_url
          ? `<div class="mt-xs"><a href="${escapeHtml(item.live_url)}" target="_blank" rel="noopener" class="badge badge-green">✅ Live URL ↗</a></div>`
          : "";
        const srcHtml =
          item.source && item.source !== "Manual"
            ? `<span class="badge badge-purple">${escapeHtml(item.source)}</span>`
            : "";
        return `<div class="kanban-card">
          <div class="flex-between">
            <div class="kanban-card-title">${escapeHtml(item.primary_keyword)}</div>
            <span class="badge badge-green">${Math.round(item.opportunity_score || 0)}</span>
          </div>
          <div class="kanban-card-slug">${escapeHtml(item.suggested_slug || item.angle_key)}</div>
          ${srcHtml ? `<div class="mt-xs">${srcHtml}</div>` : ""}
          ${liveHtml}
          ${noteHtml}
          <div class="kanban-card-actions">
            <div class="flex-gap-xs">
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
