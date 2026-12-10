# Historical Sources Roadmap

## Already Imported in `data/downwinders.db` (10 sources · 998 pages)

### Residential Directories (parsed into 4,357 people timelines)
| Key | Source | Place | Years | Pages | Listings |
|---|---|---|---|---:|---:|
| `loc-flagstaff-1931-1953` | Flagstaff telephone directories | Flagstaff, AZ | 1931–1953 | 706 | 13,178 |
| `loc-ash-fork-1951-1956` | Ash Fork telephone directories | Ash Fork, AZ | 1951–1956 | 46 | 190 |
| `loc-winkelman-1953-1957` | Winkelman telephone directories | Winkelman, AZ | 1953–1957 | 43 | 116 |
| `ia-heber-utah-1954` | Official Wasatch County Directory | Heber City, UT | 1954 | 24 | 882 |

### Searchable Full-Text Sources (yearbooks, newspapers, catalogs)
| Key | Source | Place | Years | Pages |
|---|---|---|---|---:|
| `utah-tech-dixie-1954` | The Dixie Yearbook · 1954 | St. George, UT | 1953–1954 | 71 |
| `utah-tech-dixie-1955` | The Dixie Yearbook · 1955 | St. George, UT | 1954–1955 | 83 |
| `ia-byu-daily-universe-1958-1962` | The Daily Universe (3 issues) | Provo, UT | 1958–1962 | 12 |
| `ia-byu-commencement-1953` | BYU Commencement Program | Provo, UT | 1953 | 8 |
| `lumberjack-1952-11-19` | The Lumberjack student paper | Flagstaff, AZ | 1952 | 4 |
| `nau-catalog-1952-1953` | Arizona State College Catalog excerpt | Flagstaff, AZ | 1952–1953 | 1 |

---

## Ready to Scrape Immediately (`sources.json`)

Run `uv run downwinders scrape <key> --extract` (or click **Scrape & Index** in the dashboard):

| Key | Place | Years | PDF Size | Notes |
|---|---|---|---:|---|
| `loc-flagstaff-1954-1960` | Flagstaff & Sedona, AZ | 1954–1960 | 191 MB | Direct sequel to Flagstaff 1931–1953 |
| `loc-williams-1943-1956` | Williams, AZ | 1943–1956 | 52 MB | Fast download, Coconino County |
| `loc-hayden-1959-1963` | Hayden, AZ | 1959–1963 | 81 MB | Covers standalone Jun–Jul 1962 window |
| `loc-jerome-1930-1957` | Jerome, AZ | 1930–1957 | 117 MB | Yavapai County |
| `loc-globe-1951-1958` | Globe, AZ | 1951–1958 | 183 MB | Gila County |
| `loc-winslow-1943-1959` | Winslow, AZ | 1943–1959 | 186 MB | Navajo County |
| `loc-prescott-1930-1957` | Prescott, AZ | 1930–1957 | 314 MB | Largest Yavapai County volume |

---

## High-Value Next Sources for Grok Bot (Browser + Local Ingest)

Because Grok Bot has a built-in browser, it can gather files from portals that block plain HTTP scripts and load them via `uv run downwinders ingest`:

1. **1950 U.S. Census (NARA — `1950census.archives.gov`)**
   - Public domain, covers **every covered county in UT, NV, AZ, ID, NM**.
   - Great candidate for county-by-county enumeration district extraction.
2. **Utah Digital Newspapers & University of Utah Digital Collections (`digitalnewspapers.org`, `collections.lib.utah.edu`)**
   - Large collections of Utah city directories and local newspapers (St. George, Cedar City, Provo, Salt Lake, Vernal).
3. **Utah Tech Digital Collections (`digital.library.utahtech.edu`)**
   - Additional Dixie College yearbooks (1951–1962) beyond the 1954 & 1955 editions already loaded.
4. **University of New Mexico Digital Repository (`digitalrepository.unm.edu`)**
   - *New Mexico Lobo* (1945–1962) and Albuquerque historical collections (`unm-lobo-1945` is in `sources.json`).
5. **Arizona Memory Project (`azmemory.azlibrary.gov`)**
   - County histories, yearbooks, and directories across northern Arizona.
6. **University of Idaho Digital Initiatives (`digital.lib.uidaho.edu`) & Idaho Newspapers**
   - *The Argonaut* and southern Idaho local papers.
7. **Nevada Historical Newspapers & Directories**
   - Lincoln, Nye, White Pine, Lander, Eureka, and Clark county records (1951–1962).
8. **Obituaries & Survivor Discovery**
   - Cross-referencing strong 1950s directory residents against online obituaries to identify surviving spouses/children for outreach.
