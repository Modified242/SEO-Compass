/* Centralized Application State & Theme Store (ES6 Module) */

export const state = {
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
  colorMode: localStorage.getItem("seo_compass_theme") || "dark",
};

export function applyThemeAttributes() {
  const root = document.documentElement;
  root.setAttribute("data-theme", state.colorMode);
  const profileTheme = (state.activeProfile && state.activeProfile.theme) || "mystic";
  root.setAttribute("data-profile-theme", profileTheme);
}

export function toggleColorMode() {
  state.colorMode = state.colorMode === "dark" ? "light" : "dark";
  try {
    localStorage.setItem("seo_compass_theme", state.colorMode);
  } catch (_) {}
  applyThemeAttributes();
  return state.colorMode;
}
