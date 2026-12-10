# Downwinders Research Skill (for Grok Bot)

Use this toolkit to discover, scrape, index, search, and link historical records (1945–1962) into residence timelines and push cited leads into GoHighLevel.

All commands share one local SQLite database (`data/downwinders.db`, created from `data/seed.db` on first run; never edit or commit `seed.db`), so every change you make appears live in the browser dashboard (`uv run downwinders serve`). Always pass `--json` when you want structured output to parse.

## Who does what

- **You (Grok Bot)** do all the work: scrape and ingest sources, scrape obituaries, attach conditions, and propose leads. Every change goes through the CLI below.
- **Jaxon** reviews in the dashboard. It is read-only except for **Approve / Reject** on leads. He doesn't scrape or edit records there.
- **GoHighLevel** only receives leads Jaxon approved. Proposed leads start as `Unreviewed`. Jaxon's **Approve** sets them to `Ready`. `ghl push-ready` sends every `Ready` lead. The CLI refuses to push a lead that hasn't been approved.

Rules:
- Push to GHL **only** with `uv run downwinders ghl push-ready` (or `ghl push <lead_id>` to re-sync a lead already sent). Never call the GoHighLevel API directly, even though the token is in `.env`.
- Don't set a lead to `Ready` yourself. Only do it when Jaxon explicitly tells you to approve that specific lead in chat.
- Check each cancer clue before proposing a lead. The extractor labels a family member's illness as `Relative: <cancer>` ("his wife's battle with leukemia") and doesn't count it as cancer, but it uses simple rules and can miss. Read the quote, and say in `--notes` when a clue is about someone else.
- A lead's **contact** is who Jaxon reaches out to, and its **subject** is who the claim is about. For someone who has died, `from-person` sets the contact to "Family of <name>". Once you can identify a specific survivor from the obituary, name them so Jaxon has someone to reach:
  `uv run downwinders leads update <lead_id> --contact "Jared Wright" --relationship Son --json`

## Weekly routine

Run this when Jaxon asks for an update, or once a week:

```bash
uv run downwinders obits scrape spilsbury-stgeorge-sitemap --max 50 --json
uv run downwinders obits scrape stgeorge-news-obits --max 50 --json
uv run downwinders people --clue cancer --json        # review new clues
uv run downwinders leads from-person <person_key> --notes "<why this person>" --json   # propose good ones
uv run downwinders ghl push-ready --json              # send anything Jaxon approved
```

Then tell Jaxon how many leads are waiting under **Leads → To review**, and what was sent to GHL.

## Core Workflow

### 1. Check current coverage & available sources
```bash
uv run downwinders stats --json
uv run downwinders sources list --json
```
- `status: "imported"` sources are already indexed and searchable.
- `status: "catalog"` sources (including 7 large Library of Congress Arizona phone directories) are ready to download with `scrape`.

### 2. Scrape catalog sources or add new ones
```bash
# Scrape a pre-configured catalog source and auto-extract directory listings into people timelines
uv run downwinders scrape loc-flagstaff-1954-1960 --extract

# Register a new PDF URL, Library of Congress item ID, or Internet Archive item ID
uv run downwinders sources add \
  --key ia-provo-1955 \
  --title "Provo Directory 1955" \
  --kind internet_archive \
  --item-id <ia-item-id> \
  --place "Provo" --state UT --years 1955 \
  --directory
uv run downwinders scrape ia-provo-1955 --extract
```

### 3. Ingest files downloaded via browser
If a website blocks plain HTTP fetches (e.g. Cloudflare, JS viewers, or portals), download the PDF or save the page HTML/text with your browser and feed it straight into SQLite:
```bash
uv run downwinders ingest /path/to/downloaded.pdf \
  --key nm-albuquerque-1952 \
  --title "Albuquerque Directory 1952" \
  --place "Albuquerque" --state NM --years 1952 \
  --url "https://original-archive-url" \
  --directory --extract
```
Supported local formats: `.pdf` (embedded text + optional `tesseract` OCR), `.txt`, `.md`, `.html`, `.json`.

### 4. Search pages & browse unified People records (timelines + obituaries + conditions)
```bash
# Browse top people ranked by clues (cancer mentions, obituary matches, strong 1951–62 timelines)
uv run downwinders people --limit 25 --json
uv run downwinders people --clue cancer --json
uv run downwinders people --clue strong --limit 25 --json
uv run downwinders people --clue obituary --json
uv run downwinders people --clue matched --json

# Search people by surname, street, town, condition (e.g. lymphoma), or survivor
uv run downwinders people --query "Garcia" --state AZ --json

# Inspect full unified dossier (1950s timeline, obituary, conditions, survivors)
uv run downwinders person AZ:nackard:fred --json

# Attach a medical condition or cancer clue directly to any person
uv run downwinders person AZ:nackard:fred --add-condition "Thyroid cancer" --quote "Mentioned in family obituary" --condition-source obituary --json

# Full-text search across ALL indexed pages (including yearbooks, newspapers, commencements)
uv run downwinders search "St. George" --limit 20 --json
uv run downwinders page utah-tech-dixie-1954:20 --json
```

### 5. Scrape & cross-match obituaries (auto-merges into People)
```bash
# List built-in regional obituary sources (St. George News, Spilsbury Mortuary, Idaho State Journal)
uv run downwinders obits sources --json

# Scrape a regional obituary source, funeral home sitemap.xml, RSS feed, or listing page
uv run downwinders obits scrape spilsbury-stgeorge-sitemap --max 25 --json
uv run downwinders obits scrape "https://example.com/obituaries" --crawl --max 25 --json

# Ingest any obituary HTML/text you found via web search or browser (auto-extracts cancer, survivors & links into People)
uv run downwinders obits ingest /path/to/obit.txt --name "Mary (Smith) Jones" --url "https://..." --state UT --json
echo "Obituary text..." | uv run downwinders obits ingest - --name "Fred Nackard" --state AZ --json

# Generate obituary search queries for strong 1950s directory residents already in People
uv run downwinders obits match-targets --strength strong --limit 30 --json

# Re-run cross-matching across all stored obituaries after scraping more 1950s directories
uv run downwinders obits rematch --json
```

### 6. Propose leads for Jaxon's review, then push approved ones
```bash
# Propose a person (1950s timeline, obituary, or both) as a lead with all citations attached. It starts as Unreviewed.
uv run downwinders leads from-person AZ:nackard:fred --notes "Strong 1951–62 Flagstaff timeline" --json
uv run downwinders leads from-person OBIT:844e5aae4387c612 --json

# See what is waiting on Jaxon, and what he approved
uv run downwinders leads list --stage Unreviewed --json
uv run downwinders leads list --stage Ready --json

# Create a custom lead (e.g. from a yearbook, newspaper, or obituary survivor link)
uv run downwinders leads create \
  --contact "Doyle Hancock" \
  --place-period "St. George, UT · 1953–1954" \
  --source "The Dixie Yearbook 1954" \
  --strength "Weak — 1 yearbook listing; corroborate with 1955 edition or directory" --json

# Attach additional source passages to an existing lead
uv run downwinders leads attach <lead_id> \
  --doc-key utah-tech-dixie-1954:20 \
  --excerpt "DOYLE HANCOCK, St. George, Utah" \
  --note "Listed as Senior in 1954 Dixie Junior College yearbook"

# Verify GHL credentials (.env), then push every lead Jaxon approved
uv run downwinders ghl test --json
uv run downwinders ghl push-ready --json
# Re-sync one lead that is already in GHL (unapproved leads are refused)
uv run downwinders ghl push <lead_id> --json
```

## Strength Ratings
- **strong**: 2+ directory editions inside `1951-01` to `1962-11` spanning at least 12 months.
- **moderate**: 1+ covered edition plus adjacent listing(s) outside the window.
- **weak**: 1 listing inside the covered period.
- **context**: Listings only outside the covered period.

## Good Research Habits
- Always preserve original PDF `#page=N` URLs and exact excerpts when creating leads so records are verifiable.
- Directory timelines group by `(state, surname, first given name)` — two listings with the same name may be different people, so check addresses when reviewing.
- When re-pushing a lead to GHL, the CLI updates the existing `ghl_contact_id` and `ghl_note_id` instead of creating duplicates.
