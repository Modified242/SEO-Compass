/* Centralized Application State, i18n & Theme Store (ES6 Module) */

export const state = {
  profiles: [],
  activeProfile: null,
  repoScan: null,
  siteIndex: null,
  clusters: [],
  titleFixes: [],
  trendTopics: [],
  competitorSitemaps: [],
  competitorItems: [],
  hubClusters: [],
  auditReport: null,
  recommendations: null,
  lastTelemetry: null,
  kanbanItems: [],
  serpCache: {},
  articleKeywordsCache: {},
  activeBriefCluster: null,
  activeBriefData: null,
  hideBrandNoise: true,
  activeTab: "clusters", // 'clusters' | 'trends' | 'competitors' | 'hubs' | 'kanban' | 'audit'
  uiLang: localStorage.getItem("seo_compass_lang") || "en",
  translations: {},
  colorMode: localStorage.getItem("seo_compass_theme") || "dark",
};

export function tr(key, fallback = "") {
  if (state.translations && Object.prototype.hasOwnProperty.call(state.translations, key)) {
    return state.translations[key];
  }
  return fallback || key;
}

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
