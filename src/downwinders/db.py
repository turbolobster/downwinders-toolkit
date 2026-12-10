"""SQLite storage, FTS5 search, and CRUD helpers for Downwinders Toolkit."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "data" / "downwinders.db"
DEFAULT_SOURCES_JSON = ROOT / "sources.json"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def get_db_path(path: str | Path | None = None) -> Path:
    if path:
        return Path(path)
    env_path = os.environ.get("DOWNWINDERS_DB")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    db_path = get_db_path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    init_schema(conn)
    return conn


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sources (
    key TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    publisher TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'manual',
    place TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT '',
    county TEXT NOT NULL DEFAULT '',
    years TEXT NOT NULL DEFAULT '',
    coverage TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    access TEXT NOT NULL DEFAULT '',
    is_directory INTEGER NOT NULL DEFAULT 0,
    directory_style TEXT NOT NULL DEFAULT 'space',
    first_page INTEGER NOT NULL DEFAULT 1,
    edition_json TEXT,
    local_pdf TEXT,
    page_count INTEGER NOT NULL DEFAULT 0,
    listing_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'catalog',
    imported_at TEXT,
    spec_json TEXT
);

CREATE TABLE IF NOT EXISTS documents (
    key TEXT PRIMARY KEY,
    source_key TEXT NOT NULL REFERENCES sources(key) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    checksum TEXT NOT NULL DEFAULT '',
    ocr_method TEXT NOT NULL DEFAULT 'embedded',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_documents_source ON documents(source_key, page);

CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    doc_key UNINDEXED,
    source_key UNINDEXED,
    title,
    text,
    tokenize='porter unicode61'
);

CREATE TABLE IF NOT EXISTS listings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_key TEXT NOT NULL REFERENCES sources(key) ON DELETE CASCADE,
    document_key TEXT NOT NULL,
    person_key TEXT NOT NULL,
    surname TEXT NOT NULL,
    given TEXT NOT NULL,
    address TEXT NOT NULL DEFAULT '',
    household TEXT NOT NULL DEFAULT '',
    line TEXT NOT NULL,
    page INTEGER NOT NULL,
    edition TEXT NOT NULL,
    edition_date TEXT NOT NULL,
    place TEXT NOT NULL,
    state TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_listings_person ON listings(person_key);
CREATE INDEX IF NOT EXISTS idx_listings_source ON listings(source_key);

CREATE TABLE IF NOT EXISTS people (
    person_key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    surname TEXT NOT NULL,
    places_json TEXT NOT NULL,
    state TEXT NOT NULL,
    first_date TEXT NOT NULL,
    last_date TEXT NOT NULL,
    editions INTEGER NOT NULL,
    covered_editions INTEGER NOT NULL,
    covered_span_months INTEGER NOT NULL,
    strength TEXT NOT NULL,
    basis TEXT NOT NULL,
    addresses_json TEXT NOT NULL,
    sources_json TEXT NOT NULL DEFAULT '[]',
    listing_count INTEGER NOT NULL DEFAULT 0,
    search_text TEXT NOT NULL,
    birth_year INTEGER,
    death_year INTEGER,
    death_date TEXT NOT NULL DEFAULT '',
    obituary_id TEXT,
    obituary_url TEXT NOT NULL DEFAULT '',
    conditions_json TEXT NOT NULL DEFAULT '[]',
    survivors_json TEXT NOT NULL DEFAULT '[]',
    clues_json TEXT NOT NULL DEFAULT '[]',
    has_cancer INTEGER NOT NULL DEFAULT 0,
    has_obituary INTEGER NOT NULL DEFAULT 0,
    has_timeline INTEGER NOT NULL DEFAULT 1,
    clue_score INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS person_conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_key TEXT NOT NULL,
    term TEXT NOT NULL,
    quote TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    direct INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_person_conditions_key ON person_conditions(person_key);

CREATE INDEX IF NOT EXISTS idx_people_strength ON people(strength, covered_span_months DESC, covered_editions DESC);
CREATE INDEX IF NOT EXISTS idx_people_state ON people(state);

CREATE VIRTUAL TABLE IF NOT EXISTS people_fts USING fts5(
    person_key UNINDEXED,
    name,
    places,
    search_text,
    tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS leads (
    id TEXT PRIMARY KEY,
    person_key TEXT,
    contact TEXT NOT NULL,
    place_period TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    strength_basis TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT 'Unreviewed',
    notes TEXT NOT NULL DEFAULT '',
    ghl_contact_id TEXT,
    ghl_note_id TEXT,
    ghl_pushed_at TEXT,
    ghl_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_leads_stage ON leads(stage);
CREATE INDEX IF NOT EXISTS idx_leads_person ON leads(person_key);

CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id TEXT NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    document_key TEXT NOT NULL DEFAULT '',
    source_title TEXT NOT NULL DEFAULT '',
    page INTEGER,
    url TEXT NOT NULL DEFAULT '',
    excerpt TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(lead_id, document_key, excerpt)
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    target TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    stats_json TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS obituaries (
    id TEXT PRIMARY KEY,
    url TEXT UNIQUE,
    source_name TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    surname TEXT NOT NULL DEFAULT '',
    first_name TEXT NOT NULL DEFAULT '',
    birth_year INTEGER,
    death_year INTEGER,
    death_date TEXT NOT NULL DEFAULT '',
    age INTEGER,
    locations_json TEXT NOT NULL DEFAULT '[]',
    states_json TEXT NOT NULL DEFAULT '[]',
    cancer_direct INTEGER NOT NULL DEFAULT 0,
    cancer_mentions_json TEXT NOT NULL DEFAULT '[]',
    survivors_json TEXT NOT NULL DEFAULT '[]',
    matched_people_json TEXT NOT NULL DEFAULT '[]',
    matched_docs_json TEXT NOT NULL DEFAULT '[]',
    match_count INTEGER NOT NULL DEFAULT 0,
    priority TEXT NOT NULL DEFAULT 'low',
    full_text TEXT NOT NULL,
    scraped_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_obits_priority ON obituaries(priority, cancer_direct DESC, match_count DESC);
CREATE INDEX IF NOT EXISTS idx_obits_surname ON obituaries(surname, first_name);

CREATE VIRTUAL TABLE IF NOT EXISTS obituaries_fts USING fts5(
    obit_id UNINDEXED,
    name,
    locations,
    cancer_text,
    full_text,
    tokenize='porter unicode61'
);
"""


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(people)").fetchall()}
    migrations = [
        ("birth_year", "INTEGER"),
        ("death_year", "INTEGER"),
        ("death_date", "TEXT NOT NULL DEFAULT ''"),
        ("obituary_id", "TEXT"),
        ("obituary_url", "TEXT NOT NULL DEFAULT ''"),
        ("conditions_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("survivors_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("clues_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("has_cancer", "INTEGER NOT NULL DEFAULT 0"),
        ("has_obituary", "INTEGER NOT NULL DEFAULT 0"),
        ("has_timeline", "INTEGER NOT NULL DEFAULT 1"),
        ("clue_score", "INTEGER NOT NULL DEFAULT 0"),
    ]
    for col, col_def in migrations:
        if col not in existing_cols:
            conn.execute(f"ALTER TABLE people ADD COLUMN {col} {col_def}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_people_clues ON people(clue_score DESC, has_cancer DESC, has_obituary DESC)")


def sync_catalog(conn: sqlite3.Connection, catalog_path: Path = DEFAULT_SOURCES_JSON) -> int:
    """Upsert catalog entries from sources.json without overwriting imported state."""
    if not catalog_path.exists():
        return 0
    data = json.loads(catalog_path.read_text(encoding="utf-8"))
    count = 0
    for spec in data.get("sources", []):
        key = spec["key"]
        existing = conn.execute("SELECT key, status, page_count, listing_count, imported_at, local_pdf FROM sources WHERE key = ?", (key,)).fetchone()
        url = spec.get("url") or ""
        if not url and spec.get("kind") == "loc_telephone" and spec.get("item_id"):
            iid = spec["item_id"]
            url = f"https://tile.loc.gov/storage-services/public/gdcmassbookdig/{iid}/{iid}.pdf"
        elif not url and spec.get("kind") == "internet_archive":
            iid = spec.get("item_id") or (spec.get("item_ids") or [""])[0]
            if iid:
                url = f"https://archive.org/details/{iid}"
        elif not url and spec.get("collection_url"):
            url = spec["collection_url"]

        if existing:
            conn.execute(
                """
                UPDATE sources SET
                    title = ?, publisher = ?, url = CASE WHEN url = '' THEN ? ELSE url END,
                    kind = ?, place = ?, state = ?, county = ?, years = ?, coverage = ?,
                    description = ?, access = ?, is_directory = ?, directory_style = ?,
                    first_page = ?, edition_json = ?, spec_json = ?
                WHERE key = ?
                """,
                (
                    spec.get("title", key),
                    spec.get("publisher", ""),
                    url,
                    spec.get("kind", "manual"),
                    spec.get("place", ""),
                    spec.get("state", ""),
                    spec.get("county", ""),
                    spec.get("years", ""),
                    spec.get("coverage", ""),
                    spec.get("description", ""),
                    spec.get("access", ""),
                    1 if spec.get("is_directory") else 0,
                    spec.get("directory_style", "space"),
                    int(spec.get("first_page", 1)),
                    json.dumps(spec["edition"]) if spec.get("edition") else None,
                    json.dumps(spec),
                    key,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO sources (
                    key, title, publisher, url, kind, place, state, county, years,
                    coverage, description, access, is_directory, directory_style,
                    first_page, edition_json, status, spec_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'catalog', ?)
                """,
                (
                    key,
                    spec.get("title", key),
                    spec.get("publisher", ""),
                    url,
                    spec.get("kind", "manual"),
                    spec.get("place", ""),
                    spec.get("state", ""),
                    spec.get("county", ""),
                    spec.get("years", ""),
                    spec.get("coverage", ""),
                    spec.get("description", ""),
                    spec.get("access", ""),
                    1 if spec.get("is_directory") else 0,
                    spec.get("directory_style", "space"),
                    int(spec.get("first_page", 1)),
                    json.dumps(spec["edition"]) if spec.get("edition") else None,
                    json.dumps(spec),
                ),
            )
        count += 1
    conn.commit()
    return count


def upsert_source(conn: sqlite3.Connection, source: dict) -> None:
    key = source["key"]
    existing = conn.execute("SELECT key FROM sources WHERE key = ?", (key,)).fetchone()
    if existing:
        conn.execute(
            """
            UPDATE sources SET
                title = COALESCE(NULLIF(?, ''), title),
                publisher = COALESCE(NULLIF(?, ''), publisher),
                url = COALESCE(NULLIF(?, ''), url),
                kind = COALESCE(NULLIF(?, ''), kind),
                place = COALESCE(NULLIF(?, ''), place),
                state = COALESCE(NULLIF(?, ''), state),
                county = COALESCE(NULLIF(?, ''), county),
                years = COALESCE(NULLIF(?, ''), years),
                coverage = COALESCE(NULLIF(?, ''), coverage),
                description = COALESCE(NULLIF(?, ''), description),
                access = COALESCE(NULLIF(?, ''), access),
                is_directory = COALESCE(?, is_directory),
                directory_style = COALESCE(NULLIF(?, ''), directory_style),
                first_page = COALESCE(?, first_page),
                edition_json = COALESCE(?, edition_json),
                local_pdf = COALESCE(?, local_pdf),
                status = COALESCE(?, status),
                imported_at = COALESCE(?, imported_at),
                spec_json = COALESCE(?, spec_json)
            WHERE key = ?
            """,
            (
                source.get("title"),
                source.get("publisher"),
                source.get("url"),
                source.get("kind"),
                source.get("place"),
                source.get("state"),
                source.get("county"),
                source.get("years"),
                source.get("coverage"),
                source.get("description"),
                source.get("access"),
                1 if source.get("is_directory") else (0 if "is_directory" in source else None),
                source.get("directory_style"),
                source.get("first_page"),
                json.dumps(source["edition"]) if source.get("edition") else None,
                source.get("local_pdf"),
                source.get("status"),
                source.get("imported_at"),
                json.dumps(source["spec"]) if source.get("spec") else None,
                key,
            ),
        )
    else:
        conn.execute(
            """
            INSERT INTO sources (
                key, title, publisher, url, kind, place, state, county, years, coverage,
                description, access, is_directory, directory_style, first_page,
                edition_json, local_pdf, status, imported_at, spec_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                key,
                source.get("title", key),
                source.get("publisher", ""),
                source.get("url", ""),
                source.get("kind", "manual"),
                source.get("place", ""),
                source.get("state", ""),
                source.get("county", ""),
                source.get("years", ""),
                source.get("coverage", ""),
                source.get("description", ""),
                source.get("access", ""),
                1 if source.get("is_directory") else 0,
                source.get("directory_style", "space"),
                int(source.get("first_page", 1)),
                json.dumps(source["edition"]) if source.get("edition") else None,
                source.get("local_pdf"),
                source.get("status", "imported"),
                source.get("imported_at") or utc_now(),
                json.dumps(source["spec"]) if source.get("spec") else None,
            ),
        )


def upsert_pages(conn: sqlite3.Connection, source_key: str, pages: list[dict]) -> dict:
    """Insert or update pages for a source and refresh documents_fts."""
    inserted = 0
    updated = 0
    skipped = 0
    now = utc_now()
    for p in pages:
        text = (p.get("text") or "").strip()
        if not text:
            continue
        key = p.get("key") or f"{source_key}:{p['page']}"
        checksum = p.get("checksum") or hashlib.sha256(text.encode("utf-8")).hexdigest()
        existing = conn.execute("SELECT checksum FROM documents WHERE key = ?", (key,)).fetchone()
        if existing and existing["checksum"] == checksum:
            skipped += 1
            continue
        title = p.get("title") or source_key
        url = p.get("url") or ""
        ocr_method = p.get("ocr_method") or "embedded"
        if existing:
            conn.execute(
                "UPDATE documents SET title = ?, url = ?, text = ?, checksum = ?, ocr_method = ? WHERE key = ?",
                (title, url, text, checksum, ocr_method, key),
            )
            conn.execute("DELETE FROM documents_fts WHERE doc_key = ?", (key,))
            updated += 1
        else:
            conn.execute(
                """
                INSERT INTO documents (key, source_key, page, title, url, text, checksum, ocr_method, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (key, source_key, int(p["page"]), title, url, text, checksum, ocr_method, now),
            )
            inserted += 1
        conn.execute(
            "INSERT INTO documents_fts (doc_key, source_key, title, text) VALUES (?, ?, ?, ?)",
            (key, source_key, title, text),
        )

    total_pages = conn.execute("SELECT COUNT(*) FROM documents WHERE source_key = ?", (source_key,)).fetchone()[0]
    conn.execute(
        "UPDATE sources SET page_count = ?, status = 'imported', imported_at = ? WHERE key = ?",
        (total_pages, now, source_key),
    )
    conn.commit()
    return {"inserted": inserted, "updated": updated, "skipped": skipped, "total_pages": total_pages}


def _fts_query(raw: str) -> str:
    tokens = [re.sub(r'["\'*():^]', "", t).strip() for t in raw.strip().split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        return ""
    return " AND ".join(f'"{t}"*' if len(t) >= 3 else f'"{t}"' for t in tokens)


def search_documents(
    conn: sqlite3.Connection,
    query: str,
    source_key: str | None = None,
    limit: int = 20,
) -> list[dict]:
    fts = _fts_query(query)
    if not fts:
        return []
    params: list = [fts]
    where = "WHERE documents_fts MATCH ?"
    if source_key:
        where += " AND d.source_key = ?"
        params.append(source_key)
    params.append(limit)
    rows = conn.execute(
        f"""
        SELECT
            d.key, d.source_key, d.page, d.title, d.url,
            s.title AS source_title, s.place, s.state, s.years,
            snippet(documents_fts, 3, '[[', ']]', ' … ', 28) AS snippet
        FROM documents_fts
        JOIN documents d ON d.key = documents_fts.doc_key
        JOIN sources s ON s.key = d.source_key
        {where}
        ORDER BY bm25(documents_fts)
        LIMIT ?
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_document(conn: sqlite3.Connection, doc_key: str) -> dict | None:
    row = conn.execute(
        """
        SELECT d.*, s.title AS source_title, s.publisher, s.place, s.state, s.years, s.coverage
        FROM documents d
        JOIN sources s ON s.key = d.source_key
        WHERE d.key = ?
        """,
        (doc_key,),
    ).fetchone()
    return dict(row) if row else None


def _deserialize_person(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["places"] = json.loads(item.pop("places_json"))
    item["addresses"] = json.loads(item.pop("addresses_json"))
    item["sources"] = json.loads(item.pop("sources_json"))
    item["conditions"] = json.loads(item.pop("conditions_json") or "[]")
    item["survivors"] = json.loads(item.pop("survivors_json") or "[]")
    item["clues"] = json.loads(item.pop("clues_json") or "[]")
    item["has_cancer"] = bool(item.get("has_cancer"))
    item["has_obituary"] = bool(item.get("has_obituary"))
    item["has_timeline"] = bool(item.get("has_timeline"))
    return item


def _build_person_clues(
    strength: str,
    covered_editions: int,
    covered_span_months: int,
    has_timeline: bool,
    has_obituary: bool,
    conditions: list[dict],
    survivors: list[str],
    birth_year: int | None,
    death_year: int | None,
) -> tuple[list[dict], bool, int]:
    clues: list[dict] = []
    direct_conds = [c for c in conditions if c.get("direct", True)]
    has_cancer = bool(direct_conds)
    score = 0

    for c in direct_conds[:3]:
        src = c.get("source") or "obituary"
        clues.append({"kind": "cancer", "label": f"{c['term']} ({src})"})
    if not direct_conds and conditions:
        clues.append({"kind": "note", "label": f"{conditions[0]['term']} (mention)"})

    if has_timeline and has_obituary:
        clues.append({"kind": "match", "label": "Directory + Obituary match"})
        score += 45

    if has_cancer:
        score += 60
        if birth_year is None or birth_year <= 1962:
            score += 15

    if has_timeline:
        if strength == "strong":
            clues.append({"kind": "timeline", "label": f"1951–62 ({covered_editions} ed · {covered_span_months}m)"})
            score += 40 + min(20, covered_editions * 2)
        elif strength == "moderate":
            clues.append({"kind": "timeline", "label": f"Moderate ({covered_editions} cov ed)"})
            score += 20
        elif strength == "weak":
            clues.append({"kind": "timeline", "label": "1 listing in 1951–62"})
            score += 10

    if has_obituary:
        span = f" ({birth_year or '?'}–{death_year or '?'})" if (birth_year or death_year) else ""
        clues.append({"kind": "death", "label": f"Obituary{span}"})
        score += 12
    if survivors:
        clues.append({"kind": "survivors", "label": "Survivors listed"})
        score += 8

    return clues, has_cancer, score


def sync_people_enrichments(conn: sqlite3.Connection) -> dict:
    """Project all obituaries and manual conditions onto unified `people` rows and refresh FTS."""
    # Remove old obituary-only people rows before re-projecting
    conn.execute("DELETE FROM people WHERE has_timeline = 0")
    # Reset enrichment columns on directory-backed people
    conn.execute(
        """
        UPDATE people SET
            birth_year = NULL, death_year = NULL, death_date = '',
            obituary_id = NULL, obituary_url = '',
            conditions_json = '[]', survivors_json = '[]', clues_json = '[]',
            has_cancer = 0, has_obituary = 0, clue_score = 0
        WHERE has_timeline = 1
        """
    )

    # Load manual conditions by person_key
    manual_conds: dict[str, list[dict]] = {}
    for r in conn.execute("SELECT * FROM person_conditions ORDER BY id ASC").fetchall():
        manual_conds.setdefault(r["person_key"], []).append(
            {"term": r["term"], "direct": bool(r["direct"]), "quote": r["quote"], "source": r["source"] or "manual"}
        )

    # Map obituaries -> matched directory person or new OBIT:<id> person
    attached_obits: dict[str, dict] = {}
    standalone_obits: list[dict] = []
    for r in conn.execute("SELECT * FROM obituaries ORDER BY scraped_at DESC").fetchall():
        ob = dict(r)
        mp = json.loads(ob["matched_people_json"] or "[]")
        if mp:
            attached_obits.setdefault(mp[0]["person_key"], ob)
        else:
            standalone_obits.append(ob)

    # Enrich all directory-backed people
    dir_rows = conn.execute("SELECT * FROM people WHERE has_timeline = 1").fetchall()
    for r in dir_rows:
        pk = r["person_key"]
        sources = [s for s in json.loads(r["sources_json"] or "[]") if s.get("kind") != "obituary"]
        conditions = list(manual_conds.get(pk, []))
        survivors: list[str] = []
        birth_year = None
        death_year = None
        death_date = ""
        obit_id = None
        obit_url = ""
        has_obit = False

        ob = attached_obits.get(pk)
        if ob:
            has_obit = True
            birth_year = ob["birth_year"]
            death_year = ob["death_year"]
            death_date = ob["death_date"] or ""
            obit_id = ob["id"]
            obit_url = ob["url"] or ""
            survivors = json.loads(ob["survivors_json"] or "[]")
            for cm in json.loads(ob["cancer_mentions_json"] or "[]"):
                for term in cm.get("terms", []):
                    conditions.append(
                        {"term": term.title(), "direct": bool(cm.get("direct", True)), "quote": cm.get("sentence", ""), "source": "obituary"}
                    )
            sources.append(
                {
                    "key": f"obit:{ob['id']}",
                    "kind": "obituary",
                    "title": ob["source_name"] or "Obituary",
                    "publisher": ob["source_name"] or "Obituary",
                    "url": ob["url"] or "",
                    "count": 1,
                }
            )

        clues, has_cancer, score = _build_person_clues(
            r["strength"], r["covered_editions"], r["covered_span_months"],
            True, has_obit, conditions, survivors, birth_year, death_year,
        )
        search_extra = " ".join(
            [*(c["term"] for c in conditions), *survivors, *(c["label"] for c in clues)]
        )
        base_search = r["search_text"]
        full_search = (base_search + " " + search_extra).strip()[:2400]
        conn.execute(
            """
            UPDATE people SET
                sources_json = ?, birth_year = ?, death_year = ?, death_date = ?,
                obituary_id = ?, obituary_url = ?, conditions_json = ?, survivors_json = ?,
                clues_json = ?, has_cancer = ?, has_obituary = ?, clue_score = ?, search_text = ?
            WHERE person_key = ?
            """,
            (
                json.dumps(sources), birth_year, death_year, death_date,
                obit_id, obit_url, json.dumps(conditions), json.dumps(survivors),
                json.dumps(clues), 1 if has_cancer else 0, 1 if has_obit else 0,
                score, full_search, pk,
            ),
        )

    # Insert standalone obituary-discovered people
    for ob in standalone_obits:
        pk = f"OBIT:{ob['id']}"
        locations = json.loads(ob["locations_json"] or "[]")
        states = json.loads(ob["states_json"] or "[]")
        # Prefer the state of the first/primary location rather than alphabetical order
        m_st = re.search(r",\s*([A-Z]{2})$", locations[0]) if locations else None
        state = m_st.group(1) if m_st else (states[0] if states else "")
        places = [re.sub(r",\s*[A-Z]{2}$", "", loc).strip() for loc in locations[:4]] or ([state] if state else ["Unknown"])
        conditions = list(manual_conds.get(pk, []))
        for cm in json.loads(ob["cancer_mentions_json"] or "[]"):
            for term in cm.get("terms", []):
                conditions.append(
                    {"term": term.title(), "direct": bool(cm.get("direct", True)), "quote": cm.get("sentence", ""), "source": "obituary"}
                )
        survivors = json.loads(ob["survivors_json"] or "[]")
        clues, has_cancer, score = _build_person_clues(
            "obituary", 0, 0, False, True, conditions, survivors, ob["birth_year"], ob["death_year"]
        )
        sources = [
            {
                "key": f"obit:{ob['id']}",
                "kind": "obituary",
                "title": ob["source_name"] or "Obituary",
                "publisher": ob["source_name"] or "Obituary",
                "url": ob["url"] or "",
                "count": 1,
            }
        ]
        # Include any matched non-directory docs (e.g. Dixie Yearbook)
        for md in json.loads(ob["matched_docs_json"] or "[]"):
            sources.append(
                {
                    "key": md["document_key"],
                    "kind": "archive",
                    "title": f"{md['source_title']} p.{md['page']}",
                    "publisher": md["source_title"],
                    "url": md.get("url") or "",
                    "count": 1,
                }
            )
            clues.insert(0, {"kind": "match", "label": f"Archive match ({md['source_title']})"})
            score += 35

        first_date = f"{ob['birth_year']}-01" if ob["birth_year"] else ""
        last_date = f"{ob['death_year']}-01" if ob["death_year"] else (ob["death_date"][:7] if ob["death_date"] else "")
        basis = ", ".join(c["label"] for c in clues) or "Discovered from obituary"
        search_text = " ".join(
            [ob["name"], *locations, *(c["term"] for c in conditions), *survivors, ob["source_name"]]
        )[:2400]

        conn.execute(
            """
            INSERT OR REPLACE INTO people (
                person_key, name, surname, places_json, state, first_date, last_date,
                editions, covered_editions, covered_span_months, strength, basis,
                addresses_json, sources_json, listing_count, search_text,
                birth_year, death_year, death_date, obituary_id, obituary_url,
                conditions_json, survivors_json, clues_json, has_cancer, has_obituary,
                has_timeline, clue_score
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, 0, ?, ?, '[]', ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?)
            """,
            (
                pk, ob["name"], ob["surname"] or ob["name"], json.dumps(places), state,
                first_date, last_date, "obituary", basis, json.dumps(sources), search_text,
                ob["birth_year"], ob["death_year"], ob["death_date"] or "",
                ob["id"], ob["url"] or "", json.dumps(conditions), json.dumps(survivors),
                json.dumps(clues), 1 if has_cancer else 0, score,
            ),
        )

    # Refresh people_fts cleanly
    conn.execute("DELETE FROM people_fts")
    conn.execute(
        """
        INSERT INTO people_fts (person_key, name, places, search_text)
        SELECT person_key, name, places_json, search_text FROM people
        """
    )
    conn.commit()
    total = conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]
    cancer = conn.execute("SELECT COUNT(*) FROM people WHERE has_cancer = 1").fetchone()[0]
    obits = conn.execute("SELECT COUNT(*) FROM people WHERE has_obituary = 1").fetchone()[0]
    return {"total_people": total, "with_cancer": cancer, "with_obituary": obits}


def add_person_condition(
    conn: sqlite3.Connection,
    person_key: str,
    term: str,
    quote: str = "",
    source: str = "manual",
    direct: bool = True,
) -> dict:
    row = conn.execute("SELECT person_key FROM people WHERE person_key = ?", (person_key,)).fetchone()
    if not row:
        raise ValueError(f"Person not found: {person_key}")
    conn.execute(
        "INSERT INTO person_conditions (person_key, term, quote, source, direct, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (person_key, term.strip(), quote.strip(), source.strip() or "manual", 1 if direct else 0, utc_now()),
    )
    conn.commit()
    sync_people_enrichments(conn)
    return get_person(conn, person_key)  # type: ignore[return-value]


def query_people(
    conn: sqlite3.Connection,
    query: str | None = None,
    strength: str | None = None,
    clue: str | None = None,
    state: str | None = None,
    place: str | None = None,
    sort: str = "clues",
    order: str = "desc",
    limit: int = 100,
    offset: int = 0,
) -> dict:
    conditions = []
    params: list = []
    use_fts = bool(query and query.strip())

    # Unified clue/status filter
    if clue == "cancer":
        conditions.append("p.has_cancer = 1")
    elif clue == "obituary":
        conditions.append("p.has_obituary = 1")
    elif clue == "matched":
        conditions.append("p.has_timeline = 1 AND p.has_obituary = 1")
    elif clue == "strong":
        conditions.append("p.strength = 'strong'")
    elif strength and strength != "all":
        conditions.append("p.strength = ?")
        params.append(strength)

    if state and state != "all":
        conditions.append("p.state = ?")
        params.append(state)
    if place and place != "all":
        conditions.append("p.places_json LIKE ?")
        params.append(f'%"{place}"%')

    strength_rank = "CASE p.strength WHEN 'strong' THEN 4 WHEN 'moderate' THEN 3 WHEN 'weak' THEN 2 WHEN 'obituary' THEN 2 ELSE 1 END"
    direction = "ASC" if order.lower() == "asc" else "DESC"
    sort_map = {
        "clues": f"p.clue_score {direction}, p.has_cancer DESC, p.covered_span_months DESC, p.name ASC",
        "name": f"p.name {direction}",
        "place": f"p.places_json {direction}, p.name ASC",
        "years": f"COALESCE(NULLIF(p.first_date,''), CAST(p.birth_year AS TEXT), '9999') {direction}, p.last_date {direction}",
        "sources": f"(p.listing_count + p.has_obituary) {direction}, p.editions {direction}",
        "editions": f"p.covered_editions {direction}, p.editions {direction}",
        "span": f"p.covered_span_months {direction}, p.covered_editions DESC",
        "strength": f"{strength_rank} {direction}, p.covered_span_months DESC, p.covered_editions DESC, p.name ASC",
        "status": f"COALESCE((SELECT stage FROM leads l WHERE l.person_key = p.person_key LIMIT 1), '') {direction}, p.clue_score DESC",
    }
    order_sql = sort_map.get(sort, sort_map["clues"])

    if use_fts:
        fts = _fts_query(query or "")
        if not fts:
            return {"items": [], "total": 0}
        conditions.insert(0, "people_fts MATCH ?")
        params.insert(0, fts)
        where_sql = "WHERE " + " AND ".join(conditions)
        total = conn.execute(
            f"SELECT COUNT(*) FROM people_fts JOIN people p ON p.person_key = people_fts.person_key {where_sql}",
            params,
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT p.*,
                (SELECT id FROM leads l WHERE l.person_key = p.person_key LIMIT 1) AS lead_id,
                (SELECT stage FROM leads l WHERE l.person_key = p.person_key LIMIT 1) AS lead_stage
            FROM people_fts
            JOIN people p ON p.person_key = people_fts.person_key
            {where_sql}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()
    else:
        where_sql = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        total = conn.execute(f"SELECT COUNT(*) FROM people p {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT p.*,
                (SELECT id FROM leads l WHERE l.person_key = p.person_key LIMIT 1) AS lead_id,
                (SELECT stage FROM leads l WHERE l.person_key = p.person_key LIMIT 1) AS lead_stage
            FROM people p
            {where_sql}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

    return {"items": [_deserialize_person(r) for r in rows], "total": total}


def get_person(conn: sqlite3.Connection, person_key: str) -> dict | None:
    row = conn.execute(
        """
        SELECT p.*,
            (SELECT id FROM leads l WHERE l.person_key = p.person_key LIMIT 1) AS lead_id,
            (SELECT stage FROM leads l WHERE l.person_key = p.person_key LIMIT 1) AS lead_stage
        FROM people p
        WHERE p.person_key = ?
        """,
        (person_key,),
    ).fetchone()
    if not row:
        return None
    person = _deserialize_person(row)
    listings = conn.execute(
        """
        SELECT l.*, d.url AS page_url, s.title AS source_title, s.publisher AS source_publisher, s.url AS source_url
        FROM listings l
        LEFT JOIN documents d ON d.key = l.document_key
        LEFT JOIN sources s ON s.key = l.source_key
        WHERE l.person_key = ?
        ORDER BY l.edition_date ASC, l.page ASC
        """,
        (person_key,),
    ).fetchall()
    person["listings"] = [dict(x) for x in listings]
    if person.get("obituary_id"):
        ob_row = conn.execute("SELECT * FROM obituaries WHERE id = ?", (person["obituary_id"],)).fetchone()
        if ob_row:
            ob = dict(ob_row)
            ob["cancer_mentions"] = json.loads(ob.pop("cancer_mentions_json") or "[]")
            ob["survivors"] = json.loads(ob.pop("survivors_json") or "[]")
            ob["locations"] = json.loads(ob.pop("locations_json") or "[]")
            person["obituary"] = ob
    return person


def create_lead_from_person(conn: sqlite3.Connection, person_key: str, stage: str = "Ready", notes: str = "") -> dict:
    person = get_person(conn, person_key)
    if not person:
        raise ValueError(f"Person not found: {person_key}")
    existing = conn.execute("SELECT id FROM leads WHERE person_key = ?", (person_key,)).fetchone()
    if existing:
        return get_lead(conn, existing["id"])  # type: ignore[return-value]

    lead_id = str(uuid.uuid4())[:12]
    now = utc_now()
    name = person["name"]
    if "," in name:
        surname, given = [x.strip() for x in name.split(",", 1)]
        display_name = f"{given} {surname}".strip()
    else:
        display_name = name
    places = ", ".join(person["places"])
    y1 = person["first_date"][:4] if person["first_date"] else (str(person["birth_year"]) if person.get("birth_year") else "?")
    y2 = person["last_date"][:4] if person["last_date"] else (str(person["death_year"]) if person.get("death_year") else "?")
    place_period = f"{places}{', ' + person['state'] if person['state'] else ''} · {y1}–{y2}"
    source_names = ", ".join(s["title"] for s in person["sources"]) if person["sources"] else "Historical records"
    clue_labels = [c["label"] for c in person.get("clues", [])]
    strength_basis = " | ".join(clue_labels) if clue_labels else f"{person['strength'].title()} — {person['basis']}"

    note_parts = [n for n in [notes.strip()] if n]
    if person.get("survivors"):
        note_parts.append("Survivors:\n" + "\n".join(person["survivors"]))
    if person.get("conditions"):
        note_parts.append("Conditions:\n" + "\n".join(f"- {c['term']}: {c.get('quote', '')}" for c in person["conditions"]))

    conn.execute(
        """
        INSERT INTO leads (
            id, person_key, contact, place_period, source, strength_basis,
            stage, notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (lead_id, person_key, display_name, place_period, source_names, strength_basis, stage, "\n\n".join(note_parts), now, now),
    )
    for item in person["listings"]:
        note = f"{item['edition']} ({item['place']}, {item['state']})"
        if item.get("address"):
            note += f" · {item['address']}"
        if item.get("household"):
            note += f" · Household: {item['household']}"
        conn.execute(
            """
            INSERT OR IGNORE INTO evidence (lead_id, document_key, source_title, page, url, excerpt, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lead_id,
                item["document_key"],
                item.get("source_title") or item["source_key"],
                item["page"],
                item.get("page_url") or item.get("source_url") or "",
                item["line"],
                note,
                now,
            ),
        )
    if person.get("obituary"):
        ob = person["obituary"]
        excerpt = (
            person["conditions"][0]["quote"]
            if person.get("conditions") and person["conditions"][0].get("quote")
            else (person["survivors"][0] if person.get("survivors") else ob["full_text"][:300])
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO evidence (lead_id, document_key, source_title, page, url, excerpt, note, created_at)
            VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
            """,
            (lead_id, f"obit:{ob['id']}", f"Obituary ({ob['source_name']})", ob.get("url") or "", excerpt, "Obituary record", now),
        )
    conn.commit()
    return get_lead(conn, lead_id)  # type: ignore[return-value]


def create_lead(
    conn: sqlite3.Connection,
    contact: str,
    place_period: str = "",
    email: str = "",
    phone: str = "",
    source: str = "",
    strength_basis: str = "",
    stage: str = "Unreviewed",
    notes: str = "",
    person_key: str | None = None,
) -> dict:
    lead_id = str(uuid.uuid4())[:12]
    now = utc_now()
    conn.execute(
        """
        INSERT INTO leads (
            id, person_key, contact, place_period, email, phone, source,
            strength_basis, stage, notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (lead_id, person_key, contact.strip(), place_period, email, phone, source, strength_basis, stage, notes, now, now),
    )
    conn.commit()
    return get_lead(conn, lead_id)  # type: ignore[return-value]


def attach_evidence(
    conn: sqlite3.Connection,
    lead_id: str,
    excerpt: str,
    note: str = "",
    document_key: str = "",
    source_title: str = "",
    page: int | None = None,
    url: str = "",
) -> dict:
    if document_key and not (source_title and url and page):
        doc = get_document(conn, document_key)
        if doc:
            source_title = source_title or doc["source_title"]
            page = page or doc["page"]
            url = url or doc["url"]
    conn.execute(
        """
        INSERT OR IGNORE INTO evidence (lead_id, document_key, source_title, page, url, excerpt, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (lead_id, document_key, source_title, page, url, excerpt.strip(), note.strip(), utc_now()),
    )
    conn.execute("UPDATE leads SET updated_at = ? WHERE id = ?", (utc_now(), lead_id))
    conn.commit()
    return get_lead(conn, lead_id)  # type: ignore[return-value]


def update_lead(conn: sqlite3.Connection, lead_id: str, fields: dict) -> dict | None:
    allowed = {"contact", "place_period", "email", "phone", "source", "strength_basis", "stage", "notes",
               "ghl_contact_id", "ghl_note_id", "ghl_pushed_at", "ghl_error"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_lead(conn, lead_id)
    updates["updated_at"] = utc_now()
    set_sql = ", ".join(f"{k} = ?" for k in updates)
    conn.execute(f"UPDATE leads SET {set_sql} WHERE id = ?", [*updates.values(), lead_id])
    conn.commit()
    return get_lead(conn, lead_id)


def get_lead(conn: sqlite3.Connection, lead_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if not row:
        return None
    lead = dict(row)
    ev = conn.execute("SELECT * FROM evidence WHERE lead_id = ? ORDER BY id ASC", (lead_id,)).fetchall()
    lead["evidence"] = [dict(x) for x in ev]
    return lead


def list_leads(conn: sqlite3.Connection, stage: str | None = None, query: str | None = None) -> list[dict]:
    conditions = []
    params: list = []
    if stage and stage != "all":
        conditions.append("stage = ?")
        params.append(stage)
    if query and query.strip():
        q = f"%{query.strip()}%"
        conditions.append("(contact LIKE ? OR place_period LIKE ? OR source LIKE ? OR notes LIKE ?)")
        params.extend([q, q, q, q])
    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    rows = conn.execute(f"SELECT * FROM leads {where} ORDER BY updated_at DESC", params).fetchall()
    leads = []
    for r in rows:
        lead = dict(r)
        ev = conn.execute("SELECT * FROM evidence WHERE lead_id = ? ORDER BY id ASC", (lead["id"],)).fetchall()
        lead["evidence"] = [dict(x) for x in ev]
        leads.append(lead)
    return leads


def start_job(conn: sqlite3.Connection, kind: str, target: str, message: str = "") -> str:
    job_id = str(uuid.uuid4())[:10]
    conn.execute(
        "INSERT INTO jobs (id, kind, target, status, message, started_at) VALUES (?, ?, ?, 'running', ?, ?)",
        (job_id, kind, target, message, utc_now()),
    )
    conn.commit()
    return job_id


def finish_job(conn: sqlite3.Connection, job_id: str, status: str, message: str = "", stats: dict | None = None) -> None:
    conn.execute(
        "UPDATE jobs SET status = ?, message = ?, stats_json = ?, finished_at = ? WHERE id = ?",
        (status, message, json.dumps(stats) if stats else None, utc_now(), job_id),
    )
    conn.commit()


def list_jobs(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    rows = conn.execute("SELECT * FROM jobs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
    items = []
    for r in rows:
        item = dict(r)
        item["stats"] = json.loads(item.pop("stats_json")) if item.get("stats_json") else None
        items.append(item)
    return items


def get_stats(conn: sqlite3.Connection) -> dict:
    sources_imported = conn.execute("SELECT COUNT(*) FROM sources WHERE status = 'imported'").fetchone()[0]
    sources_catalog = conn.execute("SELECT COUNT(*) FROM sources WHERE status != 'imported'").fetchone()[0]
    pages = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    listings = conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0]
    people_total = conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]
    strength_rows = conn.execute("SELECT strength, COUNT(*) AS c FROM people GROUP BY strength").fetchall()
    strengths = {r["strength"]: r["c"] for r in strength_rows}
    lead_rows = conn.execute("SELECT stage, COUNT(*) AS c FROM leads GROUP BY stage").fetchall()
    lead_stages = {r["stage"]: r["c"] for r in lead_rows}
    leads_total = sum(lead_stages.values())
    by_state = [
        dict(r)
        for r in conn.execute(
            """
            SELECT
                state,
                COUNT(*) AS sources,
                SUM(CASE WHEN status = 'imported' THEN 1 ELSE 0 END) AS imported_sources,
                SUM(page_count) AS pages,
                SUM(listing_count) AS listings
            FROM sources
            WHERE state != ''
            GROUP BY state
            ORDER BY pages DESC, sources DESC
            """
        ).fetchall()
    ]
    people_by_state = {
        r["state"]: r["c"]
        for r in conn.execute("SELECT state, COUNT(*) AS c FROM people GROUP BY state").fetchall()
    }
    strong_by_state = {
        r["state"]: r["c"]
        for r in conn.execute("SELECT state, COUNT(*) AS c FROM people WHERE strength = 'strong' GROUP BY state").fetchall()
    }
    for row in by_state:
        row["people"] = people_by_state.get(row["state"], 0)
        row["strong_people"] = strong_by_state.get(row["state"], 0)

    place_set: set[str] = set()
    for r in conn.execute("SELECT DISTINCT places_json FROM people").fetchall():
        for pl in json.loads(r["places_json"] or "[]"):
            if pl and pl != "Unknown":
                place_set.add(pl)
    places = sorted(place_set)
    obits_total = conn.execute("SELECT COUNT(*) FROM obituaries").fetchone()[0]
    obits_cancer = conn.execute("SELECT COUNT(*) FROM people WHERE has_cancer = 1").fetchone()[0]
    obits_matched = conn.execute("SELECT COUNT(*) FROM people WHERE has_timeline = 1 AND has_obituary = 1").fetchone()[0]
    obits_high = conn.execute("SELECT COUNT(*) FROM obituaries WHERE priority = 'high'").fetchone()[0]
    return {
        "sources_imported": sources_imported,
        "sources_catalog": sources_catalog,
        "pages": pages,
        "listings": listings,
        "people": people_total,
        "strengths": {
            "strong": strengths.get("strong", 0),
            "moderate": strengths.get("moderate", 0),
            "weak": strengths.get("weak", 0),
            "context": strengths.get("context", 0),
        },
        "leads": leads_total,
        "lead_stages": lead_stages,
        "obituaries": {
            "total": obits_total,
            "cancer": obits_cancer,
            "matched": obits_matched,
            "high": obits_high,
        },
        "by_state": by_state,
        "places": places,
    }


def list_sources(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """
        SELECT * FROM sources
        ORDER BY CASE status WHEN 'imported' THEN 0 ELSE 1 END, page_count DESC, title ASC
        """
    ).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["is_directory"] = bool(d["is_directory"])
        d["edition"] = json.loads(d.pop("edition_json")) if d.get("edition_json") else None
        d["spec"] = json.loads(d.pop("spec_json")) if d.get("spec_json") else None
        items.append(d)
    return items
