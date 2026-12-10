# Downwinders Research Skill (for Grok Bot)

Use this toolkit to discover, scrape, index, search, and link historical records (1945–1962) into residence timelines and push cited leads into GoHighLevel.

All commands share one local SQLite database (`data/downwinders.db`), so every change you make appears live in the browser dashboard (`uv run downwinders serve`). Always pass `--json` when you want structured output to parse.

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

### 5. Scrape & cross-match obituaries (cancer + 1950s archive matches)
```bash
# List built-in regional obituary sources (St. George News, Spilsbury Mortuary, Idaho State Journal)
uv run downwinders obits sources --json

# Scrape a regional obituary source, funeral home sitemap.xml, RSS feed, or listing page
uv run downwinders obits scrape spilsbury-stgeorge-sitemap --max 25 --json
uv run downwinders obits scrape "https://example.com/obituaries" --crawl --max 25 --json

# Ingest any obituary HTML/text you found via web search or browser (auto-extracts cancer, survivors, and archive matches!)
uv run downwinders obits ingest /path/to/obit.txt --name "Mary (Smith) Jones" --url "https://..." --state UT --json
echo "Obituary text..." | uv run downwinders obits ingest - --name "Fred Nackard" --state AZ --json

# Filter scraped obituaries for direct cancer mentions or matches to 1950s archive people/yearbooks
uv run downwinders obits list --cancer --json
uv run downwinders obits list --matched --json
uv run downwinders obits list --priority high --json
uv run downwinders obits show <obit_id> --json

# Generate obituary search queries for strong 1950s directory residents already in the database
uv run downwinders obits match-targets --strength strong --limit 30 --json

# Re-run cross-matching across all stored obituaries after scraping more 1950s directories
uv run downwinders obits rematch --json
```

### 6. Create leads & push to GoHighLevel
```bash
# Turn a person timeline into a lead with all listing citations automatically attached
uv run downwinders leads from-person AZ:nackard:fred --stage Ready --json

# Turn an obituary (+ its matched 1950s directory timeline, cancer quote, and survivors) into a lead & push to GHL
uv run downwinders leads from-obituary <obit_id> --push --json

# Or create and immediately push to GoHighLevel in one step
uv run downwinders leads from-person AZ:nackard:fred --push --json

# Create a custom lead (e.g. from a yearbook, newspaper, or obituary survivor link)
uv run downwinders leads create \
  --contact "Doyle Hancock" \
  --place-period "St. George, UT · 1953–1954" \
  --source "The Dixie Yearbook 1954" \
  --strength "Weak — 1 yearbook listing; corroborate with 1955 edition or directory" \
  --stage Ready --json

# Attach additional source passages to an existing lead
uv run downwinders leads attach <lead_id> \
  --doc-key utah-tech-dixie-1954:20 \
  --excerpt "DOYLE HANCOCK, St. George, Utah" \
  --note "Listed as Senior in 1954 Dixie Junior College yearbook"

# Verify GHL credentials (.env) and push leads
uv run downwinders ghl test --json
uv run downwinders ghl push <lead_id> --json
uv run downwinders ghl push-ready --json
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
