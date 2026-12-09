/* REST API Client Wrapper (ES6 Module) */

export function getExtractionMode() {
  const modeSelector = document.getElementById("extraction-mode");
  return modeSelector ? modeSelector.value : "consensus";
}

export async function apiFetch(url, options = {}) {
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

export async function generateBrief(keyword, extraPayload = {}) {
  const extractionMode = getExtractionMode();
  const seeds = Array.isArray(keyword)
    ? keyword
    : String(keyword || "")
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);

  return apiFetch("/api/research", {
    method: "POST",
    body: JSON.stringify({
      ...extraPayload,
      seeds,
      extraction_mode: extractionMode,
    }),
  });
}

export async function exportRowsToCsv(kind, rows, filename) {
  const resp = await fetch("/api/export/csv", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind, rows, delimiter: ";" }),
  });
  if (!resp.ok) {
    throw new Error(`CSV export failed (${resp.status})`);
  }
  const csvText = await resp.text();
  const blob = new Blob([csvText], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename || `seo_compass_${kind}.csv`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
