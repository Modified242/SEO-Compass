# 🧭 SEO Compass

**SEO Compass** is a **100% free, zero-dependency local SEO Keyword Research & Content Angle Intelligence Web App** built in pure Python 3.10+.

Clone the repository and run a single command—no paid API keys, no credit cards, and no `pip install` headaches required.

---

## ✨ Key Capabilities

1. **Chrome-Weighted Google Autocomplete Harvester (`client=chrome`)**
   - Expands seed keywords across question prefixes (`how`, `what`, `why`, `when`, `should`), comparison/tool modifiers, seasonal years, and alphabet completions.
   - Captures Google's internal `google:suggestrelevance` numeric weights to rank real user demand without paid volume databases.

2. **Anchor-Normalized Google Trends Scaling (`0–100` Across Unlimited Batches)**
   - Overcomes Google Trends' 5-keyword comparison limit by pairing every batch of 4 candidates with a shared **Anchor Keyword**, putting 15–20+ clusters onto one unified `0–100` demand scale with 12-month SVG sparklines and **Breakout / Rising** momentum badges.
   - Cached in local SQLite (`data/seo_compass.db`) to prevent `HTTP 429` rate limits.

3. **Pillar-Safe Local HTML Repo Scanner & Angle-Fingerprint Shield**
   - Scans your project's local HTML repository and computes a 3-part **Angle Fingerprint** (`[Entities] :: [Editorial Angle] :: [Timeframe]`).
   - **Editorial Rule:** Existing finished pillar pages are treated as untouchable hubs (never endlessly rewritten). Topics already covered by your HTML files—or already planned on your Kanban board—are automatically shielded so you **never write the same article twice**, while genuine **Fresh Spin-Off Angles** are boosted with automatic upward internal-link maps.

4. **Toggleable Power Modules (Per Project Profile)**
   - 📈 **Anchor Trends Scaling** (toggle live Trends enrichment on/off)
   - 🔍 **Live Top-10 SERP Peek** (inspects organic Top 10 domains, detects **Forum/UGC Weak Spots** like Reddit/Quora/Medium, and extracts competitor `<title>` and `<h2>` outlines)
   - 📋 **Editorial Kanban Tracker** (`Idea → Planned → Drafting → Published`, integrated directly into the Duplicate Shield)
   - 🌙 **Astro Celestial Event Radar** (pure-math Jean Meeus ephemeris calculating exact upcoming New Moons, Full Moons, and Zodiac Season Ingresses 75 days ahead—zero external libraries)
   - 🛡️ **Hide Covered Duplicates** (one-click filter to show only unwritten spin-off opportunities)

5. **Data-Backed In-Search Keyword Recommender & Sub-Topic Modifier Radar**
   - Highlights the **#1 Best Overall Keyword**, **Best Quick-Win Long-Tail**, and **Top Momentum Pick** right at the top of every search—complete with Chrome Relevance percentiles, Autocomplete slot ranks, Anchor Trends scores, and Repo Synergy proof.
   - Includes a per-topic **📊 Keyword Data Breakdown** modal ranking every variant by `Selection Score` (`0–100`), assigning on-page roles (`<title>/<h1>`, `<h2>`, `FAQ`, `Semantic`), and supporting 1-click promotion to Primary Keyword, plus a clickable **Sub-Topic Modifier Radar** for instant drill-down searches.

6. **1-Click SEO Content Brief & Antigravity Build Prompt**
   - Generates a complete Markdown Content Brief (`<title>`, `<meta description>`, primary & supporting keywords, PAA FAQ targets, H2 structure, Pillar-Safe internal link blueprint, and a copy-paste prompt for AI coding agents).
   - Optional **CSV Import** modal to merge exports from Google Keyword Planner, Ahrefs, or Semrush whenever available.

---

## 🚀 Quickstart (macOS / Linux / Windows)

Requires **Python 3.10+** (standard library only):

```bash
git clone https://github.com/Modified242/SEO-Compass.git SEO-Compass
cd SEO-Compass
python3 run.py
```

The dashboard opens automatically at **`http://127.0.0.1:8765`**.

### CLI Options

```bash
python3 run.py --port 8765 --host 127.0.0.1 --no-browser
```

---

## ⚙️ Configuring a Project Profile for Your Own Website

Click **⚙ Profile** in the top bar (or add a JSON file inside `profiles/`) to connect any local web project:

- **Project Name & Canonical Domain:** Used for `<title>` branding and canonical URL generation.
- **Local HTML Repo Path:** Absolute path to your website repository on disk (e.g. `/Users/you/my-site`) so SEO Compass can protect existing articles and suggest upward internal links.
- **Language (`hl`) & Country (`gl`):** Controls regional Google Autocomplete and Trends targeting.
- **Google Trends Anchor Keyword:** Reference baseline term used to normalize multi-batch Trends scores.

---

## 🧪 Running Automated Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## 📄 License

MIT License — free for internal team and open-source use.
