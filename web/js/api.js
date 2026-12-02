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
