# 🧭 SEO Compass 3.0 — Unified SEO Intelligence, Multi-Channel Radar & Site Health Suite

**SEO Compass 3.0** merges **SEO Compass 2.0** (Async Keyword Research, Anchor Trends, Top-20 SERP Peek, Dual-Mode TF-IDF, Anti-Echo In-Article Discovery, Multi-Provider LLM Brief Cascade, JSON-LD Validator, Social Image Audit, Kanban & Edge D1/KV Exports) with **Astro Insight Radar** (Multi-Channel Google/Pinterest/Reddit Harvesting, Competitor XML Sitemap Gap Spy, Live Site Monitor & Fuzzy Duplicate Detection, Live Technical Site Health SEO Auditor, Hub & Spokes Coverage Matrix, Eclipse/Venus Retrograde Seasonality Scoring, Excel CSV Exports, UA/HU/EN Localization, and CustomTkinter Desktop GUI) into one unified platform.

Both the **ES6 Web Dashboard** and the **CustomTkinter Desktop GUI** run on the exact same modular Python backend (`seo_compass/`) and share a single SQLite database (`data/seo_compass.db`).

---

## ✨ Unified Feature Highlights

### 1. Multi-Channel Demand Harvesting (`autocomplete.py`, `social_trends.py`, `trends.py`)
- **Google US Chrome Suggest:** Relevance-weighted expansion (`google:suggestrelevance`, hit counts, rank slots, Deep A–Z, astrology house/synastry/tarot modifiers, and automatic outdated-year upgrader).
- **Pinterest US Trends:** Queries Pinterest Typeahead with visual/ritual modifiers (`tarot spread`, `compatibility chart`, `ritual`, `journal prompts`, `shadow work`, `aesthetic`) + Google fallback.
- **Reddit US Viral Discussions:** Scrapes `hot` & `rising` feeds across configurable subreddits (default: `r/astrology`, `r/AskAstrologers`, `r/tarot`, `r/Advancedastrology`, `r/Zodiac`) scored by upvotes, comments, and ratio.
- **Cross-Channel Convergence Boost:** Automatically merges identical topics surfaced across Google, Pinterest, and Reddit with a cross-channel demand bonus.
- **Anchor-Normalized Google Trends & Velocity:** Normalizes multi-batch keywords against a profile anchor keyword with 12-month sparklines and breakout momentum.

### 2. Competitor Sitemap Spy & Hub-and-Spokes Coverage (`competitor_gap.py`, `hub_clusters.py`)
- **Recursive XML Sitemap Crawler:** Parses competitor `sitemapindex` and `urlset` feeds (defaults for Astro Insight: `labyrinthos.co`, `foreverconscious.com`, `astrostyle.com`, plus add/remove any custom domain).
- **Freshness & Gap Scoring:** Scores `<lastmod>` freshness, long-tail specificity, and transit seasonality while cross-checking every competitor article against your live site, local repo, and Kanban queue.
- **Hub & Spokes Topical Matrix:** Groups Google + Pinterest + Reddit + Competitor topics under semantic SEO hubs to visualize **Site Coverage %**, **New Gaps**, **Recommended Pillar Pages**, and generate complete **Hub & Spokes Architecture Plans**.

### 3. Live Site Content Monitor & Technical Site Health SEO Auditor (`site_monitor.py`, `site_audit.py`, `repo_scanner.py`)
- **Live + Local Dual Indexing:** Crawls live `{domain}/sitemap.xml`, catalog hubs, and homepage concurrently AND merges local HTML repository scans and `.html`/`.md` draft folders.
- **Weighted Fuzzy Duplicate Shield:** Combines Angle Fingerprints (`entity::angle::timeframe`) with weighted token/Jaccard/SequenceMatcher similarity (`🟢 New`, `🟡 In Kanban`, `🟠 Similar 55–79%`, `🔴 Exists 80%+`).
- **Kanban Auto-Release Sync:** Automatically detects when a planned/drafting Kanban article goes live on your site and promotes it with its verified live URL.
- **Live Technical SEO Health Audit:** Flags HTTP errors, pages missing in `sitemap.xml` or catalog hubs, **orphan / weak inbound internal link pages**, **duplicate `<title>` tags**, short meta descriptions, missing JSON-LD / `og:image`, and **broken internal links** — alongside local Visual Platform Social Aspect-Ratio auditing (X `1.91:1`, Instagram `1:1`/`4:5`, Pinterest `2:3`).

### 4. Data-Backed In-Article Keywords, Dual-Mode TF-IDF, LLM Cascade & Validated Schema (`article_keywords.py`, `serp_peek.py`, `llm_cascade.py`, `brief_generator.py`, `schema_validator.py`)
- **Top-20 SERP Peek & Anti-Echo In-Article Picker:** Mines competitor `<h2>`/`<h3>` headings, bolded concepts, and body n-grams, runs **Dual-Mode TF-IDF** (`Consensus Top 20` vs `Edge #1`), and lets you toggle in-article keywords live in the Brief Modal.
- **Multi-Provider LLM Cascade:** Resilient **Groq → OpenRouter → Gemini → Local Deterministic** synthesis with caching.
- **Validated JSON-LD `@graph`:** Generates & validates `Article`, `FAQPage`, `Event`, and Daily Horoscope structured data while clearly separating Schema.org validity from Google rich-result eligibility.
- **AI Oracle Q&A Miner:** Extracts conversational divination queries into a ready-to-paste AI Oracle System Prompt grounding pack.

### 5. Expanded Celestial & Eclipse Radar (`astro_radar.py`)
- Combines **Jean Meeus orbital calculations** (New Moons, Full Moons, Zodiac Season Ingresses, Mercury Retrograde/Direct stations) with optional external Ephemeris APIs and curated **2026–2027 Solar/Lunar Eclipses & Venus Retrograde** windows.
- Scores **Seasonality Timing Badges** (`🔥 SEO Peak`, `⚡ Happening Now`, `📈 Early Wave`, `✨ Active Sign`, `📅 Transit Demand`, `🌲 Evergreen`) and supports **1-Click Transit Auto-Briefs** into Kanban.

### 6. Multilingual UI (`EN` / `UA` / `HU`), Excel CSV Exports & Edge DB (`i18n.py`, `db.py`)
- Live **English / Ukrainian / Hungarian** switcher persisted in SQLite across Web & Desktop.
- **Excel-Ready UTF-8-BOM CSV Export** for every tab (Smart Clusters, Trends, Competitor Gaps, Hub Clusters, Kanban, Site Audit).
- WAL-mode SQLite + LRU hot cache + one-click **Cloudflare D1 SQL** (`/api/db/export?target=d1`) and **Workers KV JSON** (`/api/db/export?target=kv`) exports.

---

## 🚀 Three Ways to Run SEO Compass 3.0

### Option A — Full Async Web Dashboard (Zero External Dependencies Required!)
```bash
cp .env.example .env             # Optional: Groq / OpenRouter / Gemini / Serper keys
pip install -r requirements.txt  # Optional: aiohttp, Pillow, scikit-learn, customtkinter
python3 run.py
```
Open **`http://127.0.0.1:8765`**.

### Option B — Synced CustomTkinter Desktop GUI (Same DB & Engines!)
```bash
pip install customtkinter
python3 run.py --desktop
# or directly:
python3 desktop.py
```
Click **`🌐 OPEN WEB DASHBOARD`** inside the desktop sidebar at any time to open the live Web UI connected to the exact same backend & SQLite database.

### Option C — 100% Serverless Browser Edition (`index.html`)
Double-click **`index.html`** locally (works over `file://`) or deploy via GitHub Pages.

---

## 🧪 Testing & Asset Minification

```bash
# Run full unit & integration test suite (including all v3 unified engines & APIs)
python3 -m unittest discover -s tests -v

# Minify modular ES6 frontend assets into dist/web/
python3 scripts/minify_assets.py
```

---

## 📄 License

MIT License.
