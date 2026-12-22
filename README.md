# India FDI / ODI Deal Tracker

A self-hosted dashboard that scans Indian business and government news every day for
**FDI** (foreign money coming into India) and **ODI** (Indian money going abroad) deals.

For every deal it shows:

- **Entities from India** and **entities from abroad** (investor, investee, acquirer, target, partner, with country)
- **Amount involved**: as reported, plus converted to USD and INR crore
- A **two-line summary** of the news
- A **snapshot**: the article's preview image, or optionally a screenshot of the page
- FDI / ODI / Domestic / Unclear label, deal type, source and date, with a link to the original article

The dashboard **refreshes automatically every day** at a set time (07:00 IST by default) and has a
**Refresh now** button. You can **add any website URL** as a source from the *Sources* tab.

## Sources

Built in (each can be turned off):

| Source | URL |
|---|---|
| VCCircle | https://www.vccircle.com/ |
| Inc42 | https://inc42.com/feed/ |
| Entrackr | https://entrackr.com/ |
| PIB (Press Information Bureau) | https://www.pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3 |
| RBI press releases | https://www.rbi.org.in/pressreleases_rss.xml |

To add a site, paste a site's home page, a section page or an RSS feed URL. The scanner first looks for
the site's RSS/Atom feed (`<link rel="alternate">` or common paths such as `/feed/`); if there is none,
it reads the headline links on the page. Only public `http(s)` addresses are accepted.

## Host it on GitHub (free)

The dashboard can run entirely on GitHub, with no server of your own:

- **GitHub Actions** runs the scan every day at 06:53 IST (`.github/workflows/scan.yml`) and saves the results in `data/`.
- **GitHub Pages** publishes the dashboard at `https://<your-user>.github.io/<repo>/`.

One-time setup:

1. In the repository, open **Settings → Pages**. Under **Build and deployment → Source**, choose **GitHub Actions**.
2. Open the **Actions** tab. If GitHub asks, click **I understand my workflows, go ahead and enable them**.
3. Click **Scan news and publish dashboard → Run workflow**. After a few minutes the dashboard is live; the link is shown on the run's page and under **Settings → Pages**.

Using it:

- **Refresh now:** the dashboard's **Refresh on GitHub** button opens the workflow; click **Run workflow** (you need to be signed in to GitHub with write access).
- **Add a website:** edit [`sources.json`](sources.json) on GitHub (the dashboard's *Sources* tab has a button for it), add a block with a `name` and `url`, and commit. Saving the file starts a scan.
- **Claude extraction (optional):** under **Settings → Secrets and variables → Actions**, add the secret `ANTHROPIC_API_KEY` and the variable `EXTRACTOR` = `claude`.

Notes: the dashboard is public, like the repository. GitHub may start scheduled runs some minutes late, and can pause
scheduled workflows in a public repository that has had no activity for 60 days; if the daily updates stop, re-enable the
workflow from the Actions tab. Results older than 365 days are dropped (`KEEP_DAYS`).

## Run it on your own computer

Needs Python 3.10+.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # optional, adjust settings
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000. On first start, the app scans all sources straight away. After that it
scans every day at `DAILY_REFRESH_TIME`. If the server was off at that time, it scans when it next starts.
Keep the server running (e.g. as a service, in Docker or on a small cloud VM) for the daily refresh to happen.

## How extraction works

Two extractors are available (`EXTRACTOR` in `.env`):

- **`rules`** (default): works offline with no API key. It reads headline patterns
  ("X raises $25 Mn led by Y", "X acquires UK-based Y", "Y invests in X"), "-based" descriptors,
  nationality words and a list of well-known Indian and foreign investors to work out who is
  Indian and who is foreign. It is fast and free, but misses unusual headlines and investors it doesn't know.
- **`claude`**: sends each candidate article to the Claude API, which returns structured JSON
  (entities with origin and country, direction, deal type, amount, two-line summary). This is much more
  accurate on free-form articles and government press releases. Set it up with:

  ```bash
  ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
  ```

  The default model is `claude-opus-5-6` at `low` effort (`CLAUDE_MODEL`, `CLAUDE_EFFORT`).
  Requests use server-side fallbacks, so a declined request is retried on a fallback model.
  If a Claude call fails, that article falls back to the rule-based extractor.
  Only articles that pass a keyword pre-check (funding, investment, acquisition, stake, FDI, ODI …)
  are sent, and each article is only processed once.

Amounts are converted with the fixed rates in `.env` (`USD_INR_RATE`, `EUR_INR_RATE`, `GBP_INR_RATE`).

## Location and Relationship Managers (RMs)

Every deal is geo-tagged to the Indian state or union territory of its Indian side:
the Indian company's base ("Bengaluru-based Zeta") or where the money goes ("a plant in Gujarat").
Phrases like "*X*-based" or "headquartered in *X*" win; otherwise the first Indian city or state in the
headline, standfirst, then article is used. About 150 cities and the usual alternative spellings
(Bangalore, Gurgaon, Bombay, Orissa…) are recognised. With `EXTRACTOR=claude`, Claude picks the state.

Each state's RM comes from **`rm_mapping.json`**:

```json
"Karnataka": ["Kamal"],
"Maharashtra": ["Sumit", "Raghwendra"],
"Goa": []
```

A state with several RMs shows the deal to each of them; an empty list shows as *Unassigned*.
Editing the file (on GitHub: open it, click the pencil, **Commit changes**) re-assigns all deals at the
next build; no rescan is needed.

On the dashboard:
- each deal shows its location and RM;
- the **RM** and **State** filters on the Deals tab narrow the list (and the CSV export) to one RM or state,
  including *Unassigned states* and *No location found*;
- the **RM mapping** tab shows each RM's deal count (click one to see their deals) and the state → RM table.

Deals saved before this feature are geo-tagged once, by reading their articles again, on the next GitHub run.

## Snapshots

`SNAPSHOT_MODE=image` (default) shows the article's own preview image (`og:image`).
`SNAPSHOT_MODE=screenshot` also saves a screenshot of the top of each new article page. This needs Playwright:

```bash
pip install playwright
playwright install chromium
```

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/deals?direction=FDI,ODI&q=&source_id=&days=30&rm=Kamal&state=Karnataka` | List deals (`rm` and `state` also take `Unassigned` / `No location`) |
| GET | `/api/deals.csv?…` | Same, as CSV |
| GET | `/api/stats?days=30` | Counts and disclosed value by direction |
| GET | `/api/rm-mapping?days=30` | State → RM mapping, RM list, deal counts per RM |
| POST | `/api/refresh` `{ "source_id": optional }` | Start a scan now |
| GET | `/api/status` | Running state, last scan, next scheduled scan |
| GET / POST | `/api/sources` `{ "url", "name" }` | List or add sources |
| PATCH / DELETE | `/api/sources/{id}` | Turn a source on or off, rename, or remove it |

## Project layout

```
app/
  main.py           FastAPI app and API routes
  pipeline.py       one scan: list items -> pre-filter -> fetch article -> extract -> store
  fetcher.py        RSS/Atom parsing, feed discovery, page-link fallback, article parsing
  extractor.py      rule-based extraction (amounts, entities, origin, FDI/ODI)
  geo.py            geo-tagging to an Indian state / UT and city
  rm.py             state -> RM mapping from rm_mapping.json
  llm_extractor.py  optional Claude extraction with a JSON schema
  scheduler.py      daily refresh and startup catch-up
  snapshot.py       optional page screenshots
  db.py             SQLite storage (data/tracker.db)
  sources.py        built-in sources and URL validation
  github_build.py   scan + build the static site for GitHub Pages
  static/           the dashboard (HTML, CSS, JS); works with the server or as a static site
sources.json        sources scanned by the GitHub Action
rm_mapping.json     which RM covers each state / union territory
data/               saved results of the GitHub Action (deals, seen articles, status)
.github/workflows/  scan.yml (daily scan + Pages deploy), tests.yml
tests/              tests that run offline against fixture pages
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
```

## Notes and limits

- Some VCCircle articles are behind a paywall; the headline and feed text are still used.
- Sites change their layout and feeds. The *Sources* tab shows each source's last result, so you can spot a source that stopped working.
- Respect each website's terms of use and robots rules. The scanner makes one request per article, once a day.
