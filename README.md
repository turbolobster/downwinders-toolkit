# Downwinders Research Toolkit

Self-contained local toolkit for researching historical RECA downwinder records, building cited residence timelines, reviewing leads in a local web dashboard, and pushing approved leads into GoHighLevel.

Built for **Grok Bot** (or any terminal agent) + a lightweight **browser dashboard** sharing a single local SQLite database (`data/downwinders.db`), created on first run from the bundled `data/seed.db`. There's no cloud database, no hosting bills, no logins required.

## Your data and updates

`data/seed.db` is the starting corpus and is committed to the repo. On first run it's copied to `data/downwinders.db`, which holds all your own work (new scrapes, reviewed leads). That file is gitignored, so `git pull` brings in code updates without touching your research. Back it up if the machine might be wiped. Delete it to start over from the seed.

## What's in the seed database

- **10 historical sources imported** (9 more ready to scrape in `sources.json`)
- **998 indexed pages** across Arizona and Utah (Flagstaff, Ash Fork, Winkelman, Heber City, St. George / Dixie Junior College 1954–1955, BYU Provo, NAU)
- **14,366 residential directory listings** linked into **4,357 people timelines** (**1,454 strong** multi-year timelines in 1951–1962)

## Quick Start (2 commands)

Requires [`uv`](https://docs.astral.sh/uv/getting-started/installation/) (Python 3.11+ managed automatically).

```bash
git clone <this-repo-url>
cd downwinders-toolkit
uv run downwinders serve
```

Open **http://127.0.0.1:8787** in your browser.
*(Inside a remote VM or Grok Bot sandbox, bind all interfaces with `uv run downwinders serve --host 0.0.0.0 --port 8787`. If you expose the dashboard via a tunnel like `cloudflared tunnel --url http://127.0.0.1:8787`, set `DASHBOARD_PASSWORD` in `.env` or pass `--password` to require HTTP Basic Auth.)*

## Connect GoHighLevel (optional, 2 minutes)

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
2. In GoHighLevel, open **Settings → Private Integrations → Create** and grant `contacts.write` and `locations.readonly`.
3. Paste your Private Integration token (`GHL_API_KEY`) and sub-account Location ID (`GHL_LOCATION_ID`) into `.env`.
4. Verify:
   ```bash
   uv run downwinders ghl test
   ```

## CLI Reference (for Grok Bot or terminal)

Add `--json` to any command for structured JSON output.

```bash
# Progress & corpus stats
uv run downwinders stats
uv run downwinders sources list

# Scrape one of the 7 ready Arizona LoC directories & extract people timelines
uv run downwinders scrape loc-flagstaff-1954-1960 --extract
uv run downwinders scrape loc-williams-1943-1956 --extract

# Ingest any local PDF, TXT, MD, HTML, or JSON file (e.g. downloaded via browser)
uv run downwinders ingest ./my-directory.pdf \
  --key ut-cedar-city-1955 \
  --title "Cedar City Directory 1955" \
  --place "Cedar City" --state UT --years 1955 \
  --url "https://example.org/cedar-1955.pdf" \
  --directory --extract

# Search full text across all indexed pages (SQLite FTS5)
uv run downwinders search "St. George" --limit 20
uv run downwinders page utah-tech-dixie-1954:20

# Browse or search grouped residence timelines
uv run downwinders people --strength strong --limit 25
uv run downwinders people --query "Leroux" --strength all
uv run downwinders person AZ:nackard:fred

# Scrape & cross-match obituaries (auto-attaches cancer clues, deaths & survivors to People)
uv run downwinders obits sources
uv run downwinders obits scrape spilsbury-stgeorge-sitemap --max 25
uv run downwinders people --clue cancer
uv run downwinders people --clue matched
uv run downwinders obits match-targets --strength strong --limit 25

# Propose leads with all attached citations (they start Unreviewed), then push the ones approved in the dashboard
uv run downwinders leads from-person AZ:nackard:fred
uv run downwinders leads from-person OBIT:844e5aae4387c612
uv run downwinders ghl push-ready
```

## Using with Grok Bot

Point Grok Bot at [`SKILL.md`](SKILL.md) in this repo. It contains the exact commands, workflow, and data conventions so Grok Bot can scrape new sources, link people, and propose cited leads.

The dashboard is read-only except for one step: **Leads → To review**, where you approve or reject each proposed lead. Grok Bot sends approved leads to GoHighLevel with `ghl push-ready`. Leads that haven't been approved can't be pushed. Anything else, such as scraping a source, adding an obituary or noting a condition, you ask Grok Bot to do.

See [`SOURCES.md`](SOURCES.md) for the full list of ready-to-scrape directories and next-step archive targets across AZ, UT, ID, NM, and NV.
