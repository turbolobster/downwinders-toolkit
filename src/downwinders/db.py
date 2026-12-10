"""SQLite storage, FTS5 search, unified people projection, and CRUD helpers."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import uuid

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "data" / "downwinders.db"
# Committed, read-only starting corpus. The working database (DEFAULT_DB) is gitignored and
# created from it on first run, so `git pull` never conflicts with local research.
SEED_DB = ROOT / "data" / "seed.db"
DEFAULT_SOURCES_JSON = ROOT / "sources.json"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_env(env_path: Path | None = None) -> dict[str, str]:
    path = env_path or (ROOT / ".env")
    values: dict[str, str] = {}
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip('"').strip("'")
    values.update(os.environ)
    return values


def get_db_path(path: str | Path | None = None) -> Path:
    if path:
        return Path(path)
    return Path(os.environ["DOWNWINDERS_DB"]) if os.environ.get("DOWNWINDERS_DB") else DEFAULT_DB


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    db_path = get_db_path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path == DEFAULT_DB and not db_path.exists() and SEED_DB.exists():
        shutil.copyfile(SEED_DB, db_path)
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
CREATE INDEX IF NOT EXISTS idx_people_strength ON people(strength, covered_span_months DESC, covered_editions DESC);
CREATE INDEX IF NOT EXISTS idx_people_state ON people(state);
CREATE INDEX IF NOT EXISTS idx_people_clues ON people(clue_score DESC, has_cancer DESC, has_obituary DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS people_fts USING fts5(
    person_key UNINDEXED,
    name,
    places,
    search_text,
    tokenize='unicode61'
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
CREATE INDEX IF NOT EXISTS idx_obits_surname ON obituaries(surname, first_name);

CREATE TABLE IF NOT EXISTS leads (
    id TEXT PRIMARY KEY,
    person_key TEXT,
    contact TEXT NOT NULL,
    subject TEXT NOT NULL DEFAULT '',
    relationship TEXT NOT NULL DEFAULT '',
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
"""


# Columns added after the first release. CREATE TABLE IF NOT EXISTS doesn't add them to
# an existing database, so add any that are missing.
_ADDED_COLUMNS = {
    "leads": [("subject", "TEXT NOT NULL DEFAULT ''"), ("relationship", "TEXT NOT NULL DEFAULT ''")],
}


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    for table, columns in _ADDED_COLUMNS.items():
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, decl in columns:
            if col not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    conn.execute("DROP TABLE IF EXISTS obituaries_fts")


# ---------------------------------------------------------------- Sources & Pages


def _default_source_url(spec: dict) -> str:
    if spec.get("url"):
        return spec["url"]
    kind = spec.get("kind")
    if kind == "loc_telephone" and spec.get("item_id"):
        iid = spec["item_id"]
        return f"https://tile.loc.gov/storage-services/public/gdcmassbookdig/{iid}/{iid}.pdf"
    if kind == "internet_archive":
        iid = spec.get("item_id") or (spec.get("item_ids") or [""])[0]
        return f"https://archive.org/details/{iid}" if iid else ""
    return spec.get("collection_url") or ""


def upsert_source(conn: sqlite3.Connection, source: dict, preserve_status: bool = False) -> None:
    key = source["key"]
    url = _default_source_url(source)
    edition_json = json.dumps(source["edition"]) if source.get("edition") else None
    spec_json = json.dumps(source["spec"]) if source.get("spec") else None
    status = source.get("status") or "catalog"
    conn.execute(
        f"""
        INSERT INTO sources (
            key, title, publisher, url, kind, place, state, county, years, coverage,
            description, access, is_directory, directory_style, first_page,
            edition_json, local_pdf, status, imported_at, spec_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET
            title = COALESCE(NULLIF(excluded.title, ''), sources.title),
            publisher = COALESCE(NULLIF(excluded.publisher, ''), sources.publisher),
            url = CASE WHEN sources.url = '' OR ? = 0 THEN COALESCE(NULLIF(excluded.url, ''), sources.url) ELSE sources.url END,
            kind = COALESCE(NULLIF(excluded.kind, ''), sources.kind),
            place = COALESCE(NULLIF(excluded.place, ''), sources.place),
            state = COALESCE(NULLIF(excluded.state, ''), sources.state),
            county = COALESCE(NULLIF(excluded.county, ''), sources.county),
            years = COALESCE(NULLIF(excluded.years, ''), sources.years),
            coverage = COALESCE(NULLIF(excluded.coverage, ''), sources.coverage),
            description = COALESCE(NULLIF(excluded.description, ''), sources.description),
            access = COALESCE(NULLIF(excluded.access, ''), sources.access),
            is_directory = CASE WHEN ? IS NOT NULL THEN excluded.is_directory ELSE sources.is_directory END,
            directory_style = COALESCE(NULLIF(excluded.directory_style, ''), sources.directory_style),
            first_page = COALESCE(excluded.first_page, sources.first_page),
            edition_json = COALESCE(excluded.edition_json, sources.edition_json),
            local_pdf = COALESCE(excluded.local_pdf, sources.local_pdf),
            status = {'sources.status' if preserve_status else 'COALESCE(excluded.status, sources.status)'},
            imported_at = COALESCE(excluded.imported_at, sources.imported_at),
            spec_json = COALESCE(excluded.spec_json, sources.spec_json)
        """,
        (
            key,
            source.get("title", key),
            source.get("publisher", ""),
            url,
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
            edition_json,
            source.get("local_pdf"),
            status,
            source.get("imported_at"),
            spec_json,
            1 if preserve_status else 0,
            1 if "is_directory" in source else None,
        ),
    )


def sync_catalog(conn: sqlite3.Connection, catalog_path: Path = DEFAULT_SOURCES_JSON) -> int:
    if not catalog_path.exists():
        return 0
    specs = json.loads(catalog_path.read_text(encoding="utf-8")).get("sources", [])
    for spec in specs:
        upsert_source(conn, {**spec, "spec": spec}, preserve_status=True)
    conn.commit()
    return len(specs)


def list_sources(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM sources ORDER BY CASE status WHEN 'imported' THEN 0 ELSE 1 END, page_count DESC, title ASC"
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["is_directory"] = bool(d["is_directory"])
        d["edition"] = json.loads(d.pop("edition_json")) if d.get("edition_json") else None
        d["spec"] = json.loads(d.pop("spec_json")) if d.get("spec_json") else None
        out.append(d)
    return out


def upsert_pages(conn: sqlite3.Connection, source_key: str, pages: list[dict]) -> dict:
    inserted = updated = skipped = 0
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
                "INSERT INTO documents (key, source_key, page, title, url, text, checksum, ocr_method, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key, source_key, int(p["page"]), title, url, text, checksum, ocr_method, now),
            )
            inserted += 1
        conn.execute(
            "INSERT INTO documents_fts (doc_key, source_key, title, text) VALUES (?, ?, ?, ?)",
            (key, source_key, title, text),
        )
    total = conn.execute("SELECT COUNT(*) FROM documents WHERE source_key = ?", (source_key,)).fetchone()[0]
    conn.execute("UPDATE sources SET page_count = ?, status = 'imported', imported_at = ? WHERE key = ?", (total, now, source_key))
    conn.commit()
    return {"inserted": inserted, "updated": updated, "skipped": skipped, "total_pages": total}


def fts_query(raw: str) -> str:
    tokens = [re.sub(r'["\'*():^]', "", t).strip() for t in raw.strip().split()]
    tokens = [t for t in tokens if t]
    return " AND ".join(f'"{t}"*' if len(t) >= 3 else f'"{t}"' for t in tokens)


def search_documents(conn: sqlite3.Connection, query: str, source_key: str | None = None, limit: int = 20) -> list[dict]:
    fts = fts_query(query)
    if not fts:
        return []
    params: list = [fts]
    where = "WHERE documents_fts MATCH ?"
    if source_key:
        where += " AND d.source_key = ?"
        params.append(source_key)
    rows = conn.execute(
        f"""
        SELECT d.key, d.source_key, d.page, d.title, d.url,
               s.title AS source_title, s.place, s.state, s.years,
               snippet(documents_fts, 3, '[[', ']]', ' … ', 28) AS snippet
        FROM documents_fts
        JOIN documents d ON d.key = documents_fts.doc_key
        JOIN sources s ON s.key = d.source_key
        {where}
        ORDER BY bm25(documents_fts)
        LIMIT ?
        """,
        [*params, limit],
    ).fetchall()
    return [dict(r) for r in rows]


def get_document(conn: sqlite3.Connection, doc_key: str) -> dict | None:
    row = conn.execute(
        """
        SELECT d.*, s.title AS source_title, s.publisher, s.place, s.state, s.years, s.coverage
        FROM documents d JOIN sources s ON s.key = d.source_key WHERE d.key = ?
        """,
        (doc_key,),
    ).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------- Unified People


def _deserialize_person(row: sqlite3.Row) -> dict:
    item = dict(row)
    for col, out_key in (
        ("places_json", "places"),
        ("addresses_json", "addresses"),
        ("sources_json", "sources"),
        ("conditions_json", "conditions"),
        ("survivors_json", "survivors"),
        ("clues_json", "clues"),
    ):
        item[out_key] = json.loads(item.pop(col) or "[]")
    for flag in ("has_cancer", "has_obituary", "has_timeline"):
        item[flag] = bool(item.get(flag))
    return item


def _obit_conditions(ob: dict) -> list[dict]:
    conds = []
    for cm in json.loads(ob["cancer_mentions_json"] or "[]"):
        for term in cm.get("terms", []):
            conds.append({
                "term": term.title(), "direct": bool(cm.get("direct", True)), "about": cm.get("about", "self"),
                "quote": cm.get("sentence", ""), "source": "obituary",
            })
    return conds


def _obit_source_entry(ob: dict) -> dict:
    return {
        "key": f"obit:{ob['id']}",
        "kind": "obituary",
        "title": ob["source_name"] or "Obituary",
        "publisher": ob["source_name"] or "Obituary",
        "url": ob["url"] or "",
        "count": 1,
    }


def _build_clues(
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
    direct = [c for c in conditions if c.get("direct", True)]
    has_cancer = bool(direct)
    score = 0

    for c in direct[:3]:
        clues.append({"kind": "cancer", "label": f"{c['term']} ({c.get('source') or 'obituary'})"})
    if not direct and conditions:
        relative = next((c for c in conditions if c.get("about") == "relative"), None)
        if relative:
            clues.append({"kind": "relative", "label": f"Relative: {relative['term'].lower()}"})
        else:
            clues.append({"kind": "note", "label": f"{conditions[0]['term']} (mention)"})
    if has_timeline and has_obituary:
        clues.append({"kind": "match", "label": "Directory + Obituary match"})
        score += 45
    if has_cancer:
        score += 75 if (birth_year is None or birth_year <= 1962) else 60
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
    conn.execute("DELETE FROM people WHERE has_timeline = 0")
    conn.execute(
        """
        UPDATE people SET
            birth_year = NULL, death_year = NULL, death_date = '', obituary_id = NULL, obituary_url = '',
            conditions_json = '[]', survivors_json = '[]', clues_json = '[]',
            has_cancer = 0, has_obituary = 0, clue_score = 0
        WHERE has_timeline = 1
        """
    )

    manual_conds: dict[str, list[dict]] = defaultdict(list)
    for r in conn.execute("SELECT * FROM person_conditions ORDER BY id ASC").fetchall():
        manual_conds[r["person_key"]].append(
            {"term": r["term"], "direct": bool(r["direct"]), "quote": r["quote"], "source": r["source"] or "manual"}
        )

    attached_obits: dict[str, dict] = {}
    standalone_obits: list[dict] = []
    for r in conn.execute("SELECT * FROM obituaries ORDER BY scraped_at DESC").fetchall():
        ob = dict(r)
        mp = json.loads(ob["matched_people_json"] or "[]")
        if mp:
            attached_obits.setdefault(mp[0]["person_key"], ob)
        else:
            standalone_obits.append(ob)

    for r in conn.execute("SELECT * FROM people WHERE has_timeline = 1").fetchall():
        pk = r["person_key"]
        sources = [s for s in json.loads(r["sources_json"] or "[]") if s.get("kind") != "obituary"]
        conditions = list(manual_conds.get(pk, []))
        survivors: list[str] = []
        birth_year = death_year = obit_id = None
        death_date = obit_url = ""
        ob = attached_obits.get(pk)
        if ob:
            birth_year, death_year, death_date = ob["birth_year"], ob["death_year"], ob["death_date"] or ""
            obit_id, obit_url = ob["id"], ob["url"] or ""
            survivors = json.loads(ob["survivors_json"] or "[]")
            conditions.extend(_obit_conditions(ob))
            sources.append(_obit_source_entry(ob))

        clues, has_cancer, score = _build_clues(
            r["strength"], r["covered_editions"], r["covered_span_months"],
            True, bool(ob), conditions, survivors, birth_year, death_year,
        )
        extra = " ".join([*(c["term"] for c in conditions), *survivors, *(c["label"] for c in clues)])
        conn.execute(
            """
            UPDATE people SET
                sources_json = ?, birth_year = ?, death_year = ?, death_date = ?,
                obituary_id = ?, obituary_url = ?, conditions_json = ?, survivors_json = ?,
                clues_json = ?, has_cancer = ?, has_obituary = ?, clue_score = ?, search_text = ?
            WHERE person_key = ?
            """,
            (
                json.dumps(sources), birth_year, death_year, death_date, obit_id, obit_url,
                json.dumps(conditions), json.dumps(survivors), json.dumps(clues),
                int(has_cancer), int(bool(ob)), score, (r["search_text"] + " " + extra).strip()[:2400], pk,
            ),
        )

    for ob in standalone_obits:
        pk = f"OBIT:{ob['id']}"
        locations = json.loads(ob["locations_json"] or "[]")
        states = json.loads(ob["states_json"] or "[]")
        m_st = re.search(r",\s*([A-Z]{2})$", locations[0]) if locations else None
        state = m_st.group(1) if m_st else (states[0] if states else "")
        places = [re.sub(r",\s*[A-Z]{2}$", "", loc).strip() for loc in locations[:4]] or ([state] if state else ["Unknown"])
        conditions = [*manual_conds.get(pk, []), *_obit_conditions(ob)]
        survivors = json.loads(ob["survivors_json"] or "[]")
        clues, has_cancer, score = _build_clues("obituary", 0, 0, False, True, conditions, survivors, ob["birth_year"], ob["death_year"])
        sources = [_obit_source_entry(ob)]
        for md in json.loads(ob["matched_docs_json"] or "[]"):
            sources.append({"key": md["document_key"], "kind": "archive", "title": f"{md['source_title']} p.{md['page']}", "publisher": md["source_title"], "url": md.get("url") or "", "count": 1})
            clues.insert(0, {"kind": "match", "label": f"Archive match ({md['source_title']})"})
            score += 35

        first_date = f"{ob['birth_year']}-01" if ob["birth_year"] else ""
        last_date = f"{ob['death_year']}-01" if ob["death_year"] else (ob["death_date"][:7] if ob["death_date"] else "")
        search_text = " ".join([ob["name"], *locations, *(c["term"] for c in conditions), *survivors, ob["source_name"]])[:2400]
        conn.execute(
            """
            INSERT OR REPLACE INTO people (
                person_key, name, surname, places_json, state, first_date, last_date,
                editions, covered_editions, covered_span_months, strength, basis,
                addresses_json, sources_json, listing_count, search_text,
                birth_year, death_year, death_date, obituary_id, obituary_url,
                conditions_json, survivors_json, clues_json, has_cancer, has_obituary,
                has_timeline, clue_score
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 'obituary', ?, '[]', ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?)
            """,
            (
                pk, ob["name"], ob["surname"] or ob["name"], json.dumps(places), state, first_date, last_date,
                ", ".join(c["label"] for c in clues) or "Discovered from obituary", json.dumps(sources), search_text,
                ob["birth_year"], ob["death_year"], ob["death_date"] or "", ob["id"], ob["url"] or "",
                json.dumps(conditions), json.dumps(survivors), json.dumps(clues), int(has_cancer), score,
            ),
        )

    conn.execute("DELETE FROM people_fts")
    conn.execute("INSERT INTO people_fts (person_key, name, places, search_text) SELECT person_key, name, places_json, search_text FROM people")
    conn.commit()
    return {
        "total_people": conn.execute("SELECT COUNT(*) FROM people").fetchone()[0],
        "with_cancer": conn.execute("SELECT COUNT(*) FROM people WHERE has_cancer = 1").fetchone()[0],
        "with_obituary": conn.execute("SELECT COUNT(*) FROM people WHERE has_obituary = 1").fetchone()[0],
    }


def add_person_condition(conn: sqlite3.Connection, person_key: str, term: str, quote: str = "", source: str = "manual", direct: bool = True) -> dict:
    if not conn.execute("SELECT 1 FROM people WHERE person_key = ?", (person_key,)).fetchone():
        raise ValueError(f"Person not found: {person_key}")
    conn.execute(
        "INSERT INTO person_conditions (person_key, term, quote, source, direct, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (person_key, term.strip(), quote.strip(), source.strip() or "manual", int(direct), utc_now()),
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
    conds: list[str] = []
    params: list = []
    from_sql = "FROM people p"

    if query and query.strip():
        fts = fts_query(query)
        if not fts:
            return {"items": [], "total": 0}
        from_sql = "FROM people_fts JOIN people p ON p.person_key = people_fts.person_key"
        conds.append("people_fts MATCH ?")
        params.append(fts)

    clue_filters = {
        "cancer": "p.has_cancer = 1",
        "obituary": "p.has_obituary = 1",
        "matched": "p.has_timeline = 1 AND p.has_obituary = 1",
        "strong": "p.strength = 'strong'",
    }
    if clue in clue_filters:
        conds.append(clue_filters[clue])
    elif strength and strength != "all":
        conds.append("p.strength = ?")
        params.append(strength)

    if state and state != "all":
        conds.append("p.state = ?")
        params.append(state)
    if place and place != "all":
        conds.append("p.places_json LIKE ?")
        params.append(f'%"{place}"%')

    direction = "ASC" if order.lower() == "asc" else "DESC"
    strength_rank = "CASE p.strength WHEN 'strong' THEN 4 WHEN 'moderate' THEN 3 WHEN 'weak' THEN 2 WHEN 'obituary' THEN 2 ELSE 1 END"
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
    where_sql = ("WHERE " + " AND ".join(conds)) if conds else ""
    total = conn.execute(f"SELECT COUNT(*) {from_sql} {where_sql}", params).fetchone()[0]
    rows = conn.execute(
        f"""
        SELECT p.*,
            (SELECT id FROM leads l WHERE l.person_key = p.person_key LIMIT 1) AS lead_id,
            (SELECT stage FROM leads l WHERE l.person_key = p.person_key LIMIT 1) AS lead_stage
        {from_sql} {where_sql}
        ORDER BY {sort_map.get(sort, sort_map['clues'])}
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
        FROM people p WHERE p.person_key = ?
        """,
        (person_key,),
    ).fetchone()
    if not row:
        return None
    person = _deserialize_person(row)
    person["listings"] = [
        dict(x)
        for x in conn.execute(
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
    ]
    if person.get("obituary_id"):
        ob = conn.execute("SELECT * FROM obituaries WHERE id = ?", (person["obituary_id"],)).fetchone()
        if ob:
            d = dict(ob)
            d["cancer_mentions"] = json.loads(d.pop("cancer_mentions_json") or "[]")
            d["survivors"] = json.loads(d.pop("survivors_json") or "[]")
            d["locations"] = json.loads(d.pop("locations_json") or "[]")
            person["obituary"] = d
    return person


# ---------------------------------------------------------------- Leads & Evidence


def create_lead_from_person(conn: sqlite3.Connection, person_key: str, stage: str = "Unreviewed", notes: str = "") -> dict:
    person = get_person(conn, person_key)
    if not person:
        raise ValueError(f"Person not found: {person_key}")
    existing = conn.execute("SELECT id FROM leads WHERE person_key = ?", (person_key,)).fetchone()
    if existing:
        return get_lead(conn, existing["id"])  # type: ignore[return-value]

    name = person["name"]
    display_name = " ".join(x.strip() for x in reversed(name.split(",", 1))) if "," in name else name
    y1 = person["first_date"][:4] if person["first_date"] else str(person.get("birth_year") or "?")
    y2 = person["last_date"][:4] if person["last_date"] else str(person.get("death_year") or "?")
    place_period = f"{', '.join(person['places'])}{', ' + person['state'] if person['state'] else ''} · {y1}–{y2}"
    sources = ", ".join(s["title"] for s in person["sources"]) or "Historical records"
    basis = " | ".join(c["label"] for c in person["clues"]) or f"{person['strength'].title()} — {person['basis']}"

    note_parts = [n for n in [notes.strip()] if n]
    if person["survivors"]:
        note_parts.append("Survivors:\n" + "\n".join(person["survivors"]))
    if person["conditions"]:
        prefix = {"relative": "Relative's ", "donation": "Memorial gift only: "}
        note_parts.append("Conditions:\n" + "\n".join(
            f"- {prefix.get(c.get('about', 'self'), '')}{c['term']}: {c.get('quote', '')}" for c in person["conditions"]
        ))

    # The lead is about `display_name`, but a deceased person can't be contacted. Until a
    # specific survivor is identified (`leads update --contact`), address the family.
    deceased = bool(person.get("obituary") or person.get("death_year"))
    lead = create_lead(
        conn, contact=f"Family of {display_name}" if deceased else display_name,
        subject=display_name, relationship="Family" if deceased else "Self",
        place_period=place_period, source=sources,
        strength_basis=basis, stage=stage, notes="\n\n".join(note_parts), person_key=person_key,
    )
    now = utc_now()
    for item in person["listings"]:
        note = f"{item['edition']} ({item['place']}, {item['state']})"
        if item.get("address"):
            note += f" · {item['address']}"
        if item.get("household"):
            note += f" · Household: {item['household']}"
        conn.execute(
            "INSERT OR IGNORE INTO evidence (lead_id, document_key, source_title, page, url, excerpt, note, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (lead["id"], item["document_key"], item.get("source_title") or item["source_key"], item["page"],
             item.get("page_url") or item.get("source_url") or "", item["line"], note, now),
        )
    if person.get("obituary"):
        ob = person["obituary"]
        own = next((c for c in person["conditions"] if c.get("direct", True) and c.get("quote")), None)
        excerpt = own["quote"] if own else (person["survivors"][0] if person["survivors"] else ob["full_text"][:300])
        conn.execute(
            "INSERT OR IGNORE INTO evidence (lead_id, document_key, source_title, page, url, excerpt, note, created_at) "
            "VALUES (?, ?, ?, NULL, ?, ?, 'Obituary record', ?)",
            (lead["id"], f"obit:{ob['id']}", f"Obituary ({ob['source_name']})", ob.get("url") or "", excerpt, now),
        )
    conn.commit()
    return get_lead(conn, lead["id"])  # type: ignore[return-value]


def create_lead(
    conn: sqlite3.Connection,
    contact: str,
    subject: str = "",
    relationship: str = "",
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
        "INSERT INTO leads (id, person_key, contact, subject, relationship, place_period, email, phone, source, "
        "strength_basis, stage, notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (lead_id, person_key, contact.strip(), (subject or contact).strip(), relationship.strip() or "Self",
         place_period, email, phone, source, strength_basis, stage, notes, now, now),
    )
    conn.commit()
    return get_lead(conn, lead_id)  # type: ignore[return-value]


def attach_evidence(
    conn: sqlite3.Connection, lead_id: str, excerpt: str, note: str = "",
    document_key: str = "", source_title: str = "", page: int | None = None, url: str = "",
) -> dict:
    if document_key and not (source_title and url and page):
        doc = get_document(conn, document_key)
        if doc:
            source_title = source_title or doc["source_title"]
            page = page or doc["page"]
            url = url or doc["url"]
    conn.execute(
        "INSERT OR IGNORE INTO evidence (lead_id, document_key, source_title, page, url, excerpt, note, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (lead_id, document_key, source_title, page, url, excerpt.strip(), note.strip(), utc_now()),
    )
    conn.execute("UPDATE leads SET updated_at = ? WHERE id = ?", (utc_now(), lead_id))
    conn.commit()
    return get_lead(conn, lead_id)  # type: ignore[return-value]


def update_lead(conn: sqlite3.Connection, lead_id: str, fields: dict) -> dict | None:
    allowed = {"contact", "subject", "relationship", "place_period", "email", "phone", "source", "strength_basis", "stage", "notes",
               "ghl_contact_id", "ghl_note_id", "ghl_pushed_at", "ghl_error"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_lead(conn, lead_id)
    updates["updated_at"] = utc_now()
    conn.execute(f"UPDATE leads SET {', '.join(f'{k} = ?' for k in updates)} WHERE id = ?", [*updates.values(), lead_id])
    conn.commit()
    return get_lead(conn, lead_id)


def get_lead(conn: sqlite3.Connection, lead_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if not row:
        return None
    lead = dict(row)
    lead["evidence"] = [dict(x) for x in conn.execute("SELECT * FROM evidence WHERE lead_id = ? ORDER BY id ASC", (lead_id,)).fetchall()]
    return lead


def list_leads(conn: sqlite3.Connection, stage: str | None = None, query: str | None = None) -> list[dict]:
    conds, params = [], []
    if stage and stage != "all":
        conds.append("stage = ?")
        params.append(stage)
    if query and query.strip():
        q = f"%{query.strip()}%"
        conds.append("(contact LIKE ? OR subject LIKE ? OR place_period LIKE ? OR source LIKE ? OR notes LIKE ?)")
        params.extend([q, q, q, q, q])
    where = ("WHERE " + " AND ".join(conds)) if conds else ""
    leads = [dict(r) for r in conn.execute(f"SELECT * FROM leads {where} ORDER BY updated_at DESC", params).fetchall()]
    if not leads:
        return []
    ev_by_lead: dict[str, list[dict]] = defaultdict(list)
    placeholders = ",".join("?" for _ in leads)
    for ev in conn.execute(f"SELECT * FROM evidence WHERE lead_id IN ({placeholders}) ORDER BY id ASC", [l["id"] for l in leads]).fetchall():
        ev_by_lead[ev["lead_id"]].append(dict(ev))
    for lead in leads:
        lead["evidence"] = ev_by_lead[lead["id"]]
    return leads


# ---------------------------------------------------------------- Jobs & Stats


def start_job(conn: sqlite3.Connection, kind: str, target: str, message: str = "") -> str:
    job_id = str(uuid.uuid4())[:10]
    conn.execute("INSERT INTO jobs (id, kind, target, status, message, started_at) VALUES (?, ?, ?, 'running', ?, ?)",
                 (job_id, kind, target, message, utc_now()))
    conn.commit()
    return job_id


def finish_job(conn: sqlite3.Connection, job_id: str, status: str, message: str = "", stats: dict | None = None) -> None:
    conn.execute("UPDATE jobs SET status = ?, message = ?, stats_json = ?, finished_at = ? WHERE id = ?",
                 (status, message, json.dumps(stats) if stats else None, utc_now(), job_id))
    conn.commit()


def list_jobs(conn: sqlite3.Connection, limit: int = 20) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM jobs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall():
        d = dict(r)
        d["stats"] = json.loads(d.pop("stats_json")) if d.get("stats_json") else None
        out.append(d)
    return out


def get_stats(conn: sqlite3.Connection) -> dict:
    q1 = lambda sql: conn.execute(sql).fetchone()[0]
    strengths = {r["strength"]: r["c"] for r in conn.execute("SELECT strength, COUNT(*) AS c FROM people GROUP BY strength").fetchall()}
    lead_stages = {r["stage"]: r["c"] for r in conn.execute("SELECT stage, COUNT(*) AS c FROM leads GROUP BY stage").fetchall()}
    people_by_state = {r["state"]: r["c"] for r in conn.execute("SELECT state, COUNT(*) AS c FROM people GROUP BY state").fetchall()}
    strong_by_state = {r["state"]: r["c"] for r in conn.execute("SELECT state, COUNT(*) AS c FROM people WHERE strength = 'strong' GROUP BY state").fetchall()}
    by_state = [
        {**dict(r), "people": people_by_state.get(r["state"], 0), "strong_people": strong_by_state.get(r["state"], 0)}
        for r in conn.execute(
            """
            SELECT state, COUNT(*) AS sources,
                   SUM(CASE WHEN status = 'imported' THEN 1 ELSE 0 END) AS imported_sources,
                   SUM(page_count) AS pages, SUM(listing_count) AS listings
            FROM sources WHERE state != '' GROUP BY state ORDER BY pages DESC, sources DESC
            """
        ).fetchall()
    ]
    places = sorted({pl for r in conn.execute("SELECT DISTINCT places_json FROM people").fetchall() for pl in json.loads(r["places_json"] or "[]") if pl and pl != "Unknown"})
    return {
        "sources_imported": q1("SELECT COUNT(*) FROM sources WHERE status = 'imported'"),
        "sources_catalog": q1("SELECT COUNT(*) FROM sources WHERE status != 'imported'"),
        "pages": q1("SELECT COUNT(*) FROM documents"),
        "listings": q1("SELECT COUNT(*) FROM listings"),
        "people": q1("SELECT COUNT(*) FROM people"),
        "strengths": {k: strengths.get(k, 0) for k in ("strong", "moderate", "weak", "context")},
        "leads": sum(lead_stages.values()),
        "lead_stages": lead_stages,
        "obituaries": {
            "total": q1("SELECT COUNT(*) FROM obituaries"),
            "cancer": q1("SELECT COUNT(*) FROM people WHERE has_cancer = 1"),
            "matched": q1("SELECT COUNT(*) FROM people WHERE has_timeline = 1 AND has_obituary = 1"),
        },
        "by_state": by_state,
        "places": places,
    }
