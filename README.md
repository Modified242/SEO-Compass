# 🧭 SEO Compass 2.0

**SEO Compass** is an async local **SEO Keyword Research, Multi-Provider LLM Brief Cascade & Mystical Content Intelligence Platform** built in modular Python 3.10+ with a zero-build-step ES6 vanilla frontend.

---

## ✨ Architecture & Feature Highlights

### 1. Async Python Backend & Edge-Ready Persistence
- **Non-Blocking Network & File I/O (`async_http.py`, `autocomplete.py`, `serp_peek.py`, `repo_scanner.py`):** Concurrent `asyncio` + `aiohttp` transport bounded by `asyncio.Semaphore` (with automatic stdlib `asyncio.to_thread` fallback so `python3 run.py` also works with zero installed packages).
- **Multi-Provider LLM Brief Cascade (`llm_cascade.py`):** Resilient **Groq → OpenRouter → Gemini → Local Deterministic** fallback cascade handling HTTP `429` rate limits, `5xx` outages, and missing keys without interrupting workflows.
- **Aggressive Multi-Tier Caching & Edge DB Abstraction (`db.py`, `trends.py`):** In-memory LRU hot cache + WAL-mode SQLite + `allow_stale=True` recovery, abstracted behind `StorageBackend` with one-click **Cloudflare D1 SQL** (`/api/db/export?target=d1`) and **Workers KV JSON** (`/api/db/export?target=kv`) exporters.
- **Strict Profile JSON Schema Validation (`profiles.py`):** Validates `scoring_weights` and `thresholds` across all `profiles/*.json` files before the HTTP server binds its socket.

### 2. Data-Backed In-Article Keyword Discovery
- **Anti-Echo SERP & Domain Corpus Mining (`article_keywords.py`):** When generating a Content Brief, mines `<h2>`/`<h3>` subheadings, bolded concepts, and body n-grams across top-ranking competitor articles + domain knowledge graphs, validates demand via Google Chrome Suggest (`client=chrome`), and filters out repetitive search-string echoes.
- **Interactive In-Brief Picker:** Toggle subtopic `<h2>` keywords, semantic entities, and `FAQPage` questions on/off inside the Brief Modal to update the Markdown Brief and Antigravity Build Prompt in real time.

### 3. Mystical & Astrology Domain Suite
- **JSON-LD Schema Validator (`schema_validator.py`):** Generates and validates `@graph` structured data for `Article`, `FAQPage`, Daily Horoscopes, and `Event` lunations—explicitly separating Schema.org validity from Google Rich-Result eligibility.
- **AI Oracle Q&A Miner (`autocomplete.py`):** Extracts conversational divination, tarot, synastry, and numerology queries and formats an AI Oracle System Prompt grounding pack.
- **Transit-Triggered Auto-Briefs (`astro_radar.py`):** Integrates external Ephemeris APIs (with built-in Jean Meeus solar/lunar/Mercury retrograde fallback) and auto-drafts Content Briefs into Kanban days ahead of major transits.
- **Visual Platform Social Auditing (`repo_scanner.py`):** Audits OpenGraph, Twitter/X Cards, and local image pixel aspect ratios for **X (`1.91:1`)**, **Instagram (`1:1` / `4:5`)**, and **Pinterest Vertical Tarot/Chart Pins (`2:3`)**.

### 4. Modular Vanilla ES6 Frontend & Asset Minifier
- **Zero-Framework ES6 Modules (`web/js/`):** Clean separation across `state.js`, `api.js`, `utils.js`, `ui_clusters.js`, `ui_kanban.js`, `ui_modals.js`, and `app.js`.
- **Variable-Driven CSS Themes (`web/css/app.css`):** Strictly `:root` custom-property driven with live **Dark / Light Mode** (`🌓 Theme`) and per-profile accent palettes (`mystic`, `ocean`).
- **Native Asset Minifier (`scripts/minify_assets.py`):** Minifies HTML, CSS, and ES6 JS modules into `dist/web/` without Node/Webpack.

---

## 🚀 Two Ways to Use SEO Compass

### Option A — 100% Serverless Website (Zero Terminal / Zero Python Required!)
- **Live Hosted Web App (GitHub Pages):** Automatically deployed via `.github/workflows/pages.yml` (enable under *Settings → Pages → Source: GitHub Actions* or *Deploy from branch: `main` / `(root)`* for **`https://modified242.github.io/SEO-Compass/`**).
- **Double-Click Locally (`file://`):** Simply double-click **`index.html`** in Finder/Explorer! It runs 100% in your browser using live Google Chrome Suggest JSONP, CORS-native Wikipedia/Wikimedia 12-month pageview trends, pure-JS Jean Meeus ephemeris, `localStorage` Kanban, and a `📂 Scan Local Folder` HTML/image auditor.

### Option B — Full Async Python Local Server (`run.py`)

```bash
git clone https://github.com/Modified242/SEO-Compass.git SEO-Compass
cd SEO-Compass
cp .env.example .env   # Optional: add Groq / OpenRouter / Gemini / Serper keys
pip install -r requirements.txt  # Optional: enables aiohttp & Pillow (stdlib fallback built-in)
python3 run.py
```

Open **`http://127.0.0.1:8765`**.

---

## 🧪 Testing & Asset Minification

```bash
# Run all modular unit & integration test suites
python3 -m unittest discover -s tests -v

# Minify frontend HTML/CSS/ES6 assets into dist/web/
python3 scripts/minify_assets.py
```

---

## 📄 License

MIT License.
