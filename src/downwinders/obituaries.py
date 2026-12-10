"""Obituary scraping, RECA cancer extraction, survivor extraction, and archive cross-matching."""

from __future__ import annotations

import gzip
import hashlib
import html as html_lib
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET

from . import db

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
OBIT_SOURCES_JSON = db.ROOT / "obituary_sources.json"

# RECA downwinder compensable cancers + general oncology terms
CANCER_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("leukemia", re.compile(r"\bleukemia\b", re.I)),
    ("multiple myeloma", re.compile(r"\bmultiple\s+myeloma\b|\bmyeloma\b", re.I)),
    ("lymphoma", re.compile(r"\b(?:non-?hodgkin'?s?\s+)?lymphoma\b|\bhodgkin'?s?\b", re.I)),
    ("thyroid cancer", re.compile(r"\bthyroid\s+(?:cancer|carcinoma|tumor)\b", re.I)),
    ("breast cancer", re.compile(r"\bbreast\s+cancer\b", re.I)),
    ("esophageal cancer", re.compile(r"\besophageal\s+cancer\b|\bcancer\s+of\s+the\s+esophagus\b", re.I)),
    ("stomach cancer", re.compile(r"\bstomach\s+cancer\b|\bgastric\s+cancer\b", re.I)),
    ("pharynx cancer", re.compile(r"\bpharynx\s+cancer\b|\bthroat\s+cancer\b|\bpharyngeal\s+cancer\b", re.I)),
    ("small intestine cancer", re.compile(r"\bsmall\s+intestine\s+cancer\b", re.I)),
    ("pancreatic cancer", re.compile(r"\bpancreatic\s+cancer\b|\bcancer\s+of\s+the\s+pancreas\b", re.I)),
    ("bile duct cancer", re.compile(r"\bbile\s+duct\s+cancer\b|\bcholangiocarcinoma\b", re.I)),
    ("gallbladder cancer", re.compile(r"\bgall\s*bladder\s+cancer\b", re.I)),
    ("salivary gland cancer", re.compile(r"\bsalivary\s+gland\s+cancer\b", re.I)),
    ("bladder cancer", re.compile(r"\b(?:urinary\s+)?bladder\s+cancer\b", re.I)),
    ("brain cancer", re.compile(r"\bbrain\s+(?:cancer|tumor)\b|\bglioblastoma\b", re.I)),
    ("colon cancer", re.compile(r"\b(?:colon|colorectal|rectal)\s+cancer\b", re.I)),
    ("ovarian cancer", re.compile(r"\bovarian\s+cancer\b", re.I)),
    ("lung cancer", re.compile(r"\blung\s+cancer\b", re.I)),
    ("liver cancer", re.compile(r"\bliver\s+cancer\b|\bhepatocellular\b", re.I)),
    ("prostate cancer", re.compile(r"\bprostate\s+cancer\b", re.I)),
    ("kidney cancer", re.compile(r"\bkidney\s+cancer\b|\brenal\s+(?:cell\s+)?(?:cancer|carcinoma)\b", re.I)),
    ("melanoma", re.compile(r"\bmelanoma\b", re.I)),
    ("carcinoma/sarcoma", re.compile(r"\b(?:carcinoma|sarcoma|mesothelioma|myelodysplastic)\b", re.I)),
    ("cancer", re.compile(r"\bcancer\b", re.I)),
]

DONATION_ONLY = re.compile(
    r"\b(?:in\s+lieu\s+of\s+flowers|donations?\s+(?:may|can)\s+be\s+made|memorial\s+contributions?|"
    r"american\s+cancer\s+society|cancer\s+research\s+institute|st\.?\s*jude)\b",
    re.I,
)
DIRECT_ILLNESS = re.compile(
    r"\b(?:battle|battled|battling|fought|fighting|died|passed\s+away|succumbed|diagnosed|"
    r"courageous|valiant|complications|journey\s+with|after\s+a|following\s+a|from\s+\w*\s*cancer|"
    r"living\s+with|chemo|chemotherapy|radiation|oncology|huntsman\s+cancer\s+(?:institute|hospital))\b",
    re.I,
)

# Covered RECA states and high-signal towns/counties
COVERED_PLACES: list[tuple[str, str, re.Pattern]] = [
    # Utah (entire state covered)
    ("St. George", "UT", re.compile(r"\bSt\.?\s*George\b|\bSaint\s+George\b", re.I)),
    ("Washington County", "UT", re.compile(r"\bWashington\s+County\b", re.I)),
    ("Hurricane", "UT", re.compile(r"\bHurricane,?\s*(?:UT|Utah)\b", re.I)),
    ("Santa Clara", "UT", re.compile(r"\bSanta\s+Clara,?\s*(?:UT|Utah)\b", re.I)),
    ("Ivins", "UT", re.compile(r"\bIvins,?\s*(?:UT|Utah)\b", re.I)),
    ("Cedar City", "UT", re.compile(r"\bCedar\s+City\b", re.I)),
    ("Kanab", "UT", re.compile(r"\bKanab\b", re.I)),
    ("Parowan", "UT", re.compile(r"\bParowan\b", re.I)),
    ("Provo", "UT", re.compile(r"\bProvo\b", re.I)),
    ("Orem", "UT", re.compile(r"\bOrem\b", re.I)),
    ("Heber City", "UT", re.compile(r"\bHeber(?:\s+City)?\b|\bWasatch\s+County\b", re.I)),
    ("Salt Lake City", "UT", re.compile(r"\bSalt\s+Lake\b", re.I)),
    ("Ogden", "UT", re.compile(r"\bOgden\b", re.I)),
    ("Logan", "UT", re.compile(r"\bLogan,?\s*(?:UT|Utah)\b", re.I)),
    ("Vernal", "UT", re.compile(r"\bVernal\b", re.I)),
    ("Price", "UT", re.compile(r"\bPrice,?\s*(?:UT|Utah)\b", re.I)),
    ("Moab", "UT", re.compile(r"\bMoab\b", re.I)),
    ("Nephi", "UT", re.compile(r"\bNephi\b", re.I)),
    ("Richfield", "UT", re.compile(r"\bRichfield,?\s*(?:UT|Utah)\b", re.I)),
    ("Utah", "UT", re.compile(r"\bUtah\b", re.I)),
    # Arizona (covered northern/central counties)
    ("Flagstaff", "AZ", re.compile(r"\bFlagstaff\b", re.I)),
    ("Ash Fork", "AZ", re.compile(r"\bAsh\s*Fork\b", re.I)),
    ("Williams", "AZ", re.compile(r"\bWilliams,?\s*(?:AZ|Arizona)\b", re.I)),
    ("Winslow", "AZ", re.compile(r"\bWinslow,?\s*(?:AZ|Arizona)\b", re.I)),
    ("Prescott", "AZ", re.compile(r"\bPrescott\b", re.I)),
    ("Jerome", "AZ", re.compile(r"\bJerome,?\s*(?:AZ|Arizona)\b", re.I)),
    ("Globe", "AZ", re.compile(r"\bGlobe,?\s*(?:AZ|Arizona)\b", re.I)),
    ("Winkelman", "AZ", re.compile(r"\bWinkelman\b", re.I)),
    ("Hayden", "AZ", re.compile(r"\bHayden,?\s*(?:AZ|Arizona)\b", re.I)),
    ("Sedona", "AZ", re.compile(r"\bSedona\b", re.I)),
    ("Holbrook", "AZ", re.compile(r"\bHolbrook\b", re.I)),
    ("Kingman", "AZ", re.compile(r"\bKingman\b", re.I)),
    ("Page", "AZ", re.compile(r"\bPage,?\s*(?:AZ|Arizona)\b", re.I)),
    ("Coconino County", "AZ", re.compile(r"\bCoconino\b", re.I)),
    ("Yavapai County", "AZ", re.compile(r"\bYavapai\b", re.I)),
    ("Gila County", "AZ", re.compile(r"\bGila\s+County\b", re.I)),
    ("Navajo County", "AZ", re.compile(r"\bNavajo\s+County\b", re.I)),
    ("Apache County", "AZ", re.compile(r"\bApache\s+County\b", re.I)),
    ("Mohave County", "AZ", re.compile(r"\bMohave\b", re.I)),
    # Idaho (entire state covered)
    ("Twin Falls", "ID", re.compile(r"\bTwin\s+Falls\b", re.I)),
    ("Pocatello", "ID", re.compile(r"\bPocatello\b", re.I)),
    ("Idaho Falls", "ID", re.compile(r"\bIdaho\s+Falls\b", re.I)),
    ("Boise", "ID", re.compile(r"\bBoise\b", re.I)),
    ("Rexburg", "ID", re.compile(r"\bRexburg\b", re.I)),
    ("Blackfoot", "ID", re.compile(r"\bBlackfoot\b", re.I)),
    ("Burley", "ID", re.compile(r"\bBurley\b", re.I)),
    ("Idaho", "ID", re.compile(r"\bIdaho\b", re.I)),
    # New Mexico (entire state covered)
    ("Albuquerque", "NM", re.compile(r"\bAlbuquerque\b", re.I)),
    ("Santa Fe", "NM", re.compile(r"\bSanta\s+Fe\b", re.I)),
    ("Las Cruces", "NM", re.compile(r"\bLas\s+Cruces\b", re.I)),
    ("Alamogordo", "NM", re.compile(r"\bAlamogordo\b", re.I)),
    ("Socorro", "NM", re.compile(r"\bSocorro\b", re.I)),
    ("Los Alamos", "NM", re.compile(r"\bLos\s+Alamos\b", re.I)),
    ("Farmington", "NM", re.compile(r"\bFarmington,?\s*(?:NM|New\s+Mexico)\b", re.I)),
    ("New Mexico", "NM", re.compile(r"\bNew\s+Mexico\b", re.I)),
    # Nevada (covered counties)
    ("Las Vegas", "NV", re.compile(r"\bLas\s+Vegas\b", re.I)),
    ("Mesquite", "NV", re.compile(r"\bMesquite,?\s*(?:NV|Nevada)\b", re.I)),
    ("Ely", "NV", re.compile(r"\bEly,?\s*(?:NV|Nevada)\b", re.I)),
    ("Tonopah", "NV", re.compile(r"\bTonopah\b", re.I)),
    ("Caliente", "NV", re.compile(r"\bCaliente\b", re.I)),
    ("Pioche", "NV", re.compile(r"\bPioche\b", re.I)),
    ("Elko", "NV", re.compile(r"\bElko\b", re.I)),
    ("Nye County", "NV", re.compile(r"\bNye\s+County\b", re.I)),
    ("Lincoln County", "NV", re.compile(r"\bLincoln\s+County,?\s*(?:NV|Nevada)\b", re.I)),
    ("White Pine County", "NV", re.compile(r"\bWhite\s+Pine\b", re.I)),
    ("Nevada", "NV", re.compile(r"\bNevada\b", re.I)),
]


def _split_sentences(text: str) -> list[str]:
    clean = re.sub(r"\s+", " ", text).strip()
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean) if s.strip()]


def extract_cancer_mentions(text: str) -> tuple[bool, list[dict]]:
    mentions: list[dict] = []
    direct_found = False
    seen_sentences: set[str] = set()
    for sentence in _split_sentences(text):
        matched_terms = []
        for label, pat in CANCER_PATTERNS:
            if pat.search(sentence):
                matched_terms.append(label)
        if not matched_terms:
            continue
        # Prefer specific cancer type over generic "cancer"
        specific = [t for t in matched_terms if t != "cancer"]
        labels = specific or matched_terms
        is_donation = bool(DONATION_ONLY.search(sentence)) and not bool(DIRECT_ILLNESS.search(sentence))
        is_direct = not is_donation
        if is_direct:
            direct_found = True
        key = sentence[:120]
        if key not in seen_sentences:
            seen_sentences.add(key)
            mentions.append({"terms": labels, "direct": is_direct, "sentence": sentence[:500]})
    return direct_found, mentions


def extract_locations(text: str) -> tuple[list[str], list[str]]:
    places: list[str] = []
    states: set[str] = set()
    for place, state, pat in COVERED_PLACES:
        if pat.search(text):
            states.add(state)
            if place not in ("Utah", "Idaho", "New Mexico", "Nevada") and place not in places:
                places.append(f"{place}, {state}")
    if not places and states:
        places = sorted(states)
    return places[:12], sorted(states)


def extract_survivors(text: str) -> list[str]:
    hits: list[str] = []
    pat = re.compile(
        r"\b(?:survived\s+by|is\s+survived|leaves\s+behind|he\s+leaves|she\s+leaves|"
        r"cherished\s+by|remembered\s+by|living\s+children)\b",
        re.I,
    )
    for s in _split_sentences(text):
        if pat.search(s):
            hits.append(s[:500])
    return hits[:4]


def parse_name_parts(full_name: str) -> tuple[str, str, list[str]]:
    """Return (surname, first_name, extra_surnames_including_maiden)."""
    cleaned = re.sub(r"\b(?:obituary|obituaries|in\s+loving\s+memory\s+of|remembering)\b", "", full_name, flags=re.I)
    cleaned = re.sub(r"\s*[\|\-–—]\s*.*$", "", cleaned).strip()
    cleaned = re.sub(r"\(\s*\d{4}\s*[-–—]\s*\d{4}\s*\)", "", cleaned).strip()
    # Extract maiden name / nickname inside parentheses or quotes
    extra_surnames: list[str] = []
    for paren in re.findall(r"\(([^)]+)\)", cleaned):
        toks = [t for t in re.findall(r"[A-Za-z'-]+", paren) if len(t) > 1]
        extra_surnames.extend(toks)
    no_parens = re.sub(r"\([^)]*\)|[\"“”][^\"“”]*[\"“”]", " ", cleaned)
    tokens = [t.strip(".,") for t in no_parens.split() if t.strip(".,")]
    # Drop trailing suffixes Jr., Sr., III, MD, etc.
    suffixes = {"jr", "sr", "ii", "iii", "iv", "md", "phd", "dds", "esq"}
    while len(tokens) > 2 and tokens[-1].lower() in suffixes:
        tokens.pop()
    prefixes = {"mr", "mrs", "ms", "miss", "dr", "rev", "elder", "sister", "brother"}
    while len(tokens) > 2 and tokens[0].lower() in prefixes:
        tokens.pop(0)
    if not tokens:
        return "", "", extra_surnames
    first = tokens[0]
    surname = tokens[-1] if len(tokens) > 1 else ""
    return surname, first, extra_surnames


def extract_years_and_age(text: str) -> tuple[int | None, int | None, int | None]:
    birth_year = None
    death_year = None
    age = None
    # e.g. "1932 - 2024" or "May 4, 1932 – June 12, 2024"
    m_span = re.search(r"\b(19\d{2}|18\d{2})\s*[-–—]\s*(20\d{2}|19\d{2})\b", text[:600])
    if m_span:
        birth_year, death_year = int(m_span.group(1)), int(m_span.group(2))
    else:
        m_born = re.search(r"\bborn\b[^.]{0,50}\b(19\d{2}|18\d{2})\b", text, re.I)
        if m_born:
            birth_year = int(m_born.group(1))
        m_died = re.search(r"\b(?:died|passed\s+away|departed)\b[^.]{0,50}\b(20\d{2}|19\d{2})\b", text, re.I)
        if m_died:
            death_year = int(m_died.group(1))
    m_age = re.search(r"\b(?:age|aged)\s+(\d{2,3})\b|\b(\d{2,3})\s*,?\s*(?:passed\s+away|died|of\s+[A-Z])", text[:1200], re.I)
    if m_age:
        val = int(m_age.group(1) or m_age.group(2))
        if 15 <= val <= 115:
            age = val
    return birth_year, death_year, age


def cross_match_archive(
    conn: sqlite3.Connection,
    surname: str,
    first_name: str,
    extra_surnames: list[str],
    states: list[str],
) -> tuple[list[dict], list[dict]]:
    """Match an obituary against existing `people` timelines and `documents_fts` (yearbooks, etc.)."""
    norm = lambda s: re.sub(r"[^a-z]", "", s.lower())
    fn = norm(first_name)
    surnames = [norm(s) for s in [surname, *extra_surnames] if norm(s)]
    if not fn or not surnames:
        return [], []

    matched_people: list[dict] = []
    seen_pkeys: set[str] = set()
    for sn in surnames:
        # Match exact surname + first name in people table across any state (boost if state matches)
        rows = conn.execute(
            "SELECT person_key, name, places_json, state, first_date, last_date, editions, covered_editions, strength, basis "
            "FROM people WHERE person_key LIKE ?",
            (f"%:{sn}:{fn}",),
        ).fetchall()
        for r in rows:
            pk = r["person_key"]
            if pk in seen_pkeys:
                continue
            seen_pkeys.add(pk)
            state_match = r["state"] in states if states else False
            matched_people.append(
                {
                    "person_key": pk,
                    "name": r["name"],
                    "places": json.loads(r["places_json"]),
                    "state": r["state"],
                    "years": f"{r['first_date'][:4]}–{r['last_date'][:4]}",
                    "strength": r["strength"],
                    "basis": r["basis"],
                    "state_match": state_match,
                }
            )
    matched_people.sort(key=lambda m: (not m["state_match"], m["strength"] != "strong", m["name"]))

    # Also check non-directory archive pages (e.g., Dixie Yearbooks, BYU Commencement, newspapers)
    # Require adjacent first+surname or surname+first so unrelated names on the same page don't false-match.
    matched_docs: list[dict] = []
    seen_docs: set[str] = set()
    if len(fn) >= 3:
        for sn_raw in [surname, *extra_surnames][:2]:
            sn = norm(sn_raw)
            if len(sn) < 3:
                continue
            adj_pat = re.compile(
                rf"\b(?:{re.escape(first_name)}[\w\s.\-]{{0,18}}{re.escape(sn_raw)}|{re.escape(sn_raw)},\s*{re.escape(first_name)})\b",
                re.I,
            )
            hits = db.search_documents(conn, f"{first_name} {sn_raw}", limit=8)
            for h in hits:
                if h["key"] in seen_docs:
                    continue
                if h["source_key"].startswith("loc-") or h["source_key"] == "ia-heber-utah-1954":
                    continue
                doc = db.get_document(conn, h["key"])
                if not doc or not adj_pat.search(doc["text"]):
                    continue
                seen_docs.add(h["key"])
                matched_docs.append(
                    {
                        "document_key": h["key"],
                        "source_title": h["source_title"],
                        "page": h["page"],
                        "url": h["url"],
                        "snippet": h["snippet"],
                    }
                )
    return matched_people[:10], matched_docs[:5]


def compute_priority(
    cancer_direct: bool,
    matched_people: list[dict],
    matched_docs: list[dict],
    states: list[str],
    birth_year: int | None,
) -> str:
    has_match = bool(matched_people or matched_docs)
    has_strong_match = any(m["strength"] == "strong" for m in matched_people)
    born_in_window = birth_year is None or birth_year <= 1962
    if cancer_direct and (has_match or (states and born_in_window)):
        return "high"
    if has_strong_match:
        return "high"
    if cancer_direct or has_match or (states and born_in_window):
        return "medium"
    return "low"


def save_obituary(
    conn: sqlite3.Connection,
    name: str,
    full_text: str,
    url: str = "",
    source_name: str = "",
    death_date: str = "",
    default_place: str = "",
    default_state: str = "",
) -> dict:
    clean_text = re.sub(r"\n{3,}", "\n\n", full_text).strip()
    if not clean_text:
        raise ValueError("Obituary text is empty")
    name = (name or "").strip() or clean_text.splitlines()[0][:80]
    surname, first_name, extra_surnames = parse_name_parts(name)
    birth_year, death_year, age = extract_years_and_age(clean_text)
    cancer_direct, cancer_mentions = extract_cancer_mentions(clean_text)
    locations, states = extract_locations(clean_text)
    if default_state and default_state not in states:
        states = sorted({*states, default_state})
    if default_place and not any(default_place.lower() in p.lower() for p in locations):
        locations.append(f"{default_place}, {default_state}".strip(", "))
    survivors = extract_survivors(clean_text)
    matched_people, matched_docs = cross_match_archive(conn, surname, first_name, extra_surnames, states)
    match_count = len(matched_people) + len(matched_docs)
    priority = compute_priority(cancer_direct, matched_people, matched_docs, states, birth_year)

    obit_id = hashlib.sha256((url or f"{name}|{source_name}|{clean_text[:200]}").encode("utf-8")).hexdigest()[:16]
    now = db.utc_now()
    conn.execute(
        """
        INSERT INTO obituaries (
            id, url, source_name, name, surname, first_name, birth_year, death_year,
            death_date, age, locations_json, states_json, cancer_direct, cancer_mentions_json,
            survivors_json, matched_people_json, matched_docs_json, match_count, priority,
            full_text, scraped_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name = excluded.name,
            surname = excluded.surname,
            first_name = excluded.first_name,
            birth_year = excluded.birth_year,
            death_year = excluded.death_year,
            death_date = excluded.death_date,
            age = excluded.age,
            locations_json = excluded.locations_json,
            states_json = excluded.states_json,
            cancer_direct = excluded.cancer_direct,
            cancer_mentions_json = excluded.cancer_mentions_json,
            survivors_json = excluded.survivors_json,
            matched_people_json = excluded.matched_people_json,
            matched_docs_json = excluded.matched_docs_json,
            match_count = excluded.match_count,
            priority = excluded.priority,
            full_text = excluded.full_text,
            scraped_at = excluded.scraped_at
        """,
        (
            obit_id,
            url or None,
            source_name,
            name,
            surname,
            first_name,
            birth_year,
            death_year,
            death_date,
            age,
            json.dumps(locations),
            json.dumps(states),
            1 if cancer_direct else 0,
            json.dumps(cancer_mentions),
            json.dumps(survivors),
            json.dumps(matched_people),
            json.dumps(matched_docs),
            match_count,
            priority,
            clean_text,
            now,
        ),
    )
    conn.execute("DELETE FROM obituaries_fts WHERE obit_id = ?", (obit_id,))
    cancer_text = " ".join(" ".join(m["terms"]) for m in cancer_mentions)
    conn.execute(
        "INSERT INTO obituaries_fts (obit_id, name, locations, cancer_text, full_text) VALUES (?, ?, ?, ?, ?)",
        (obit_id, name, " ".join(locations), cancer_text, clean_text),
    )
    conn.commit()
    db.sync_people_enrichments(conn)
    return get_obituary(conn, obit_id)  # type: ignore[return-value]


def _deserialize_obit(row: sqlite3.Row) -> dict:
    d = dict(row)
    d["cancer_direct"] = bool(d["cancer_direct"])
    d["locations"] = json.loads(d.pop("locations_json"))
    d["states"] = json.loads(d.pop("states_json"))
    d["cancer_mentions"] = json.loads(d.pop("cancer_mentions_json"))
    d["survivors"] = json.loads(d.pop("survivors_json"))
    d["matched_people"] = json.loads(d.pop("matched_people_json"))
    d["matched_docs"] = json.loads(d.pop("matched_docs_json"))
    return d


def get_obituary(conn: sqlite3.Connection, obit_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM obituaries WHERE id = ?", (obit_id,)).fetchone()
    return _deserialize_obit(row) if row else None


def list_obituaries(
    conn: sqlite3.Connection,
    query: str | None = None,
    cancer_only: bool = False,
    matched_only: bool = False,
    priority: str | None = None,
    state: str | None = None,
    limit: int = 100,
) -> list[dict]:
    conds = []
    params: list = []
    if cancer_only:
        conds.append("o.cancer_direct = 1")
    if matched_only:
        conds.append("o.match_count > 0")
    if priority and priority != "all":
        conds.append("o.priority = ?")
        params.append(priority)
    if state and state != "all":
        conds.append("o.states_json LIKE ?")
        params.append(f'%"{state}"%')

    prio_rank = "CASE o.priority WHEN 'high' THEN 3 WHEN 'medium' THEN 2 ELSE 1 END"
    if query and query.strip():
        fts = db._fts_query(query)
        if not fts:
            return []
        conds.insert(0, "obituaries_fts MATCH ?")
        params.insert(0, fts)
        where = "WHERE " + " AND ".join(conds)
        rows = conn.execute(
            f"""
            SELECT o.* FROM obituaries_fts
            JOIN obituaries o ON o.id = obituaries_fts.obit_id
            {where}
            ORDER BY {prio_rank} DESC, o.cancer_direct DESC, o.match_count DESC, o.scraped_at DESC
            LIMIT ?
            """,
            [*params, limit],
        ).fetchall()
    else:
        where = ("WHERE " + " AND ".join(conds)) if conds else ""
        rows = conn.execute(
            f"""
            SELECT o.* FROM obituaries o
            {where}
            ORDER BY {prio_rank} DESC, o.cancer_direct DESC, o.match_count DESC, o.scraped_at DESC
            LIMIT ?
            """,
            [*params, limit],
        ).fetchall()
    return [_deserialize_obit(r) for r in rows]


def rematch_all(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT * FROM obituaries").fetchall()
    matched = 0
    high = 0
    for r in rows:
        d = _deserialize_obit(r)
        surname, first_name, extra = parse_name_parts(d["name"])
        mp, md = cross_match_archive(conn, surname, first_name, extra, d["states"])
        mc = len(mp) + len(md)
        prio = compute_priority(d["cancer_direct"], mp, md, d["states"], d["birth_year"])
        if mc > 0:
            matched += 1
        if prio == "high":
            high += 1
        conn.execute(
            "UPDATE obituaries SET matched_people_json = ?, matched_docs_json = ?, match_count = ?, priority = ? WHERE id = ?",
            (json.dumps(mp), json.dumps(md), mc, prio, d["id"]),
        )
    conn.commit()
    db.sync_people_enrichments(conn)
    return {"total": len(rows), "matched": matched, "high_priority": high}


# ---------------------------------------------------------------- HTML / RSS / Sitemap Scraping


def _fetch(url: str, timeout: int = 20) -> tuple[bytes, str, str]:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        if url.lower().endswith(".gz") or resp.headers.get("Content-Encoding", "").lower() == "gzip":
            try:
                data = gzip.decompress(data)
            except Exception:
                pass
        return data, resp.geturl(), resp.headers.get("Content-Type", "")


def _strip_html(fragment: str) -> str:
    fragment = re.sub(r"<(script|style|noscript|svg|header|footer|nav)[^>]*>[\s\S]*?</\1>", " ", fragment, flags=re.I)
    fragment = re.sub(r"<(?:br|p|div|li|h[1-6]|tr)[^>]*>", "\n", fragment, flags=re.I)
    fragment = re.sub(r"<[^>]+>", " ", fragment)
    text = html_lib.unescape(fragment)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def extract_obituary_from_html(raw_html: str, url: str = "") -> tuple[str, str, str]:
    """Return (name, body_text, death_date) from an obituary HTML page."""
    name = ""
    body = ""
    death_date = ""

    # 1. Inspect JSON-LD blocks (NewsArticle, Person, BlogPosting)
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>([\s\S]*?)</script>', raw_html, re.I):
        try:
            payload = json.loads(m.group(1).strip())
        except Exception:
            continue
        objs = payload if isinstance(payload, list) else (payload.get("@graph") or [payload])
        for obj in objs:
            if not isinstance(obj, dict):
                continue
            if not name and isinstance(obj.get("headline"), str):
                name = html_lib.unescape(obj["headline"]).strip()
            if not name and obj.get("@type") == "Person" and isinstance(obj.get("name"), str):
                name = html_lib.unescape(obj["name"]).strip()
            if not body and isinstance(obj.get("articleBody"), str) and len(obj["articleBody"]) > 120:
                body = _strip_html(html_lib.unescape(obj["articleBody"]))
            if not body and isinstance(obj.get("description"), str) and len(obj["description"]) > 200:
                body = _strip_html(html_lib.unescape(obj["description"]))
            if not death_date and isinstance(obj.get("datePublished"), str):
                death_date = obj["datePublished"][:10]

    # 2. Fallback title from og:title, <h1>, or <title>
    if not name:
        m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', raw_html, re.I)
        if m:
            name = html_lib.unescape(m.group(1)).strip()
    if not name:
        m = re.search(r"<h1[^>]*>([\s\S]*?)</h1>", raw_html, re.I)
        if m:
            name = _strip_html(m.group(1)).strip()
    if not name:
        m = re.search(r"<title[^>]*>([\s\S]*?)</title>", raw_html, re.I)
        if m:
            name = _strip_html(m.group(1)).strip()

    # 3. Fallback body from <article>, obituary container, or <main>
    if not body:
        for pat in [
            r'<div[^>]+(?:class|id)=["\'][^"\']*(?:obituary[-_ ]?(?:text|body|content)|asset-body|subscriber-only|tribute-text)[^"\']*["\'][^>]*>([\s\S]*?)</div>',
            r"<article[^>]*>([\s\S]*?)</article>",
            r"<main[^>]*>([\s\S]*?)</main>",
        ]:
            m = re.search(pat, raw_html, re.I)
            if m:
                cand = _strip_html(m.group(1))
                if len(cand) > 150:
                    body = cand
                    break
    if not body:
        # Join substantial <p> tags
        paras = [_strip_html(p) for p in re.findall(r"<p[^>]*>([\s\S]*?)</p>", raw_html, re.I)]
        good = [p for p in paras if len(p) > 40 and not re.search(r"cookie|subscribe|sign in|all rights reserved", p, re.I)]
        body = "\n\n".join(good)

    return name, body, death_date


def discover_links_from_html(raw_html: str, base_url: str) -> list[str]:
    base_host = urllib.parse.urlparse(base_url).netloc
    seen: set[str] = set()
    links: list[str] = []
    for href in re.findall(r'href=["\']([^"\']+)["\']', raw_html, re.I):
        full = urllib.parse.urljoin(base_url, html_lib.unescape(href)).split("#")[0]
        p = urllib.parse.urlparse(full)
        if p.scheme not in ("http", "https") or p.netloc != base_host:
            continue
        path = p.path.rstrip("/")
        if not path or path in ("/obituaries", "/obituary", "/tributes"):
            continue
        if re.search(r"/(?:obituar(?:y|ies)|tribute|memorial)/[^/]+", path, re.I):
            if re.search(r"(?:notifications?|submissions?|submit|subscribe|flowers|trees|search|category|tag|page/\d+|send-|plant-)", path, re.I):
                continue
            if full not in seen:
                seen.add(full)
                links.append(full)
    return links


def discover_links_from_xml(raw_xml: bytes, max_items: int = 25) -> tuple[str, list[dict]]:
    """Parse RSS, Atom, Sitemap Index, or Sitemap XML. Returns (kind, entries)."""
    root = ET.fromstring(raw_xml)
    tag = root.tag.split("}")[-1].lower()
    ns = ""
    if "}" in root.tag:
        ns = root.tag.split("}")[0] + "}"

    # Sitemap index -> follow obituary child sitemaps
    if tag == "sitemapindex":
        child_sitemaps = [loc.text.strip() for loc in root.findall(f".//{ns}loc") if loc.text]
        obit_maps = [u for u in child_sitemaps if "obituar" in u.lower() or "tribute" in u.lower()] or child_sitemaps
        urls: list[dict] = []
        for sm_url in obit_maps[:3]:
            try:
                data, _, _ = _fetch(sm_url)
                _, sub_entries = discover_links_from_xml(data, max_items=max_items)
                urls.extend(sub_entries)
                if len(urls) >= max_items:
                    break
            except Exception as exc:
                print(f"[obits] sitemap error {sm_url}: {exc}", file=sys.stderr)
        return "sitemap", urls[:max_items]

    # Sitemap urlset -> prefer newest lastmod first
    if tag == "urlset":
        items = []
        for uel in root.findall(f".//{ns}url"):
            loc = uel.findtext(f"{ns}loc")
            lastmod = uel.findtext(f"{ns}lastmod") or ""
            if loc and re.search(r"obituar|tribute|memorial", loc, re.I):
                items.append({"url": loc.strip(), "date": lastmod[:10]})
        items.sort(key=lambda x: x["date"], reverse=True)
        return "sitemap", items[:max_items]

    # RSS
    if tag == "rss" or root.find(".//item") is not None:
        items = []
        for item in root.findall(".//item")[:max_items]:
            link = (item.findtext("link") or "").strip()
            title = (item.findtext("title") or "").strip()
            desc = (item.findtext("description") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            if link or desc:
                items.append({"url": link, "title": title, "description": _strip_html(desc), "date": pub})
        return "rss", items

    # Atom
    if tag == "feed":
        items = []
        for entry in root.findall(f".//{ns}entry")[:max_items]:
            link_el = entry.find(f"{ns}link")
            link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
            title = (entry.findtext(f"{ns}title") or "").strip()
            summary = _strip_html(entry.findtext(f"{ns}summary") or entry.findtext(f"{ns}content") or "")
            items.append({"url": link, "title": title, "description": summary, "date": ""})
        return "atom", items

    return "unknown", []


def scrape_obituaries(
    conn: sqlite3.Connection,
    url: str,
    source_name: str = "",
    crawl: bool = False,
    max_items: int = 20,
    default_place: str = "",
    default_state: str = "",
    delay: float = 0.6,
    log_job: bool = True,
) -> dict:
    host = urllib.parse.urlparse(url).netloc
    source_label = source_name or host
    job_id = db.start_job(conn, "obits-scrape", source_label, f"Scraping {url}") if log_job else None
    try:
        raw, final_url, content_type = _fetch(url)
        is_xml = (
            "xml" in content_type.lower()
            or url.lower().endswith((".xml", ".xml.gz", ".rss"))
            or raw.lstrip()[:20].startswith(b"<?xml")
            or raw.lstrip()[:10].startswith((b"<rss", b"<feed", b"<urlset", b"<sitemapindex"))
        )

        targets: list[dict] = []
        if is_xml:
            _, targets = discover_links_from_xml(raw, max_items=max_items)
        else:
            html_str = raw.decode("utf-8", errors="replace")
            if crawl:
                links = discover_links_from_html(html_str, final_url)
                targets = [{"url": ln} for ln in links[:max_items]]
            if not targets:
                # Single obituary page
                name, body, death_date = extract_obituary_from_html(html_str, final_url)
                if len(body) < 60:
                    raise RuntimeError("Could not extract obituary text (page may be JS-rendered; paste text or use Grok Bot browser + `obits ingest`).")
                saved = save_obituary(
                    conn,
                    name=name,
                    full_text=body,
                    url=final_url,
                    source_name=source_label,
                    death_date=death_date,
                    default_place=default_place,
                    default_state=default_state,
                )
                stats = {"scraped": 1, "cancer": 1 if saved["cancer_direct"] else 0, "matched": 1 if saved["match_count"] else 0, "errors": 0}
                if job_id:
                    db.finish_job(conn, job_id, "done", f"1 obituary saved ({saved['name']})", stats)
                return {"items": [saved], **stats}

        saved_items: list[dict] = []
        errors = 0
        for idx, t in enumerate(targets):
            item_url = t.get("url", "")
            if idx > 0 and delay > 0:
                time.sleep(delay)
            try:
                name = t.get("title", "")
                body = t.get("description", "")
                death_date = t.get("date", "")
                if item_url:
                    iraw, ifinal, _ = _fetch(item_url)
                    ihtml = iraw.decode("utf-8", errors="replace")
                    ename, ebody, edate = extract_obituary_from_html(ihtml, ifinal)
                    name = ename or name
                    if len(ebody) > len(body):
                        body = ebody
                    death_date = edate or death_date
                    item_url = ifinal
                if len(body) < 60:
                    continue
                saved = save_obituary(
                    conn,
                    name=name,
                    full_text=body,
                    url=item_url,
                    source_name=source_label,
                    death_date=death_date,
                    default_place=default_place,
                    default_state=default_state,
                )
                saved_items.append(saved)
            except Exception as exc:
                errors += 1
                print(f"[obits] skip {item_url}: {exc}", file=sys.stderr)

        cancer_cnt = sum(1 for x in saved_items if x["cancer_direct"])
        matched_cnt = sum(1 for x in saved_items if x["match_count"] > 0)
        stats = {"scraped": len(saved_items), "cancer": cancer_cnt, "matched": matched_cnt, "errors": errors}
        if job_id:
            db.finish_job(
                conn,
                job_id,
                "done",
                f"{len(saved_items)} obituaries ({cancer_cnt} cancer, {matched_cnt} archive matches)",
                stats,
            )
        return {"items": saved_items, **stats}
    except Exception as exc:
        if job_id:
            db.finish_job(conn, job_id, "error", str(exc))
        raise


def load_obit_sources() -> list[dict]:
    if not OBIT_SOURCES_JSON.exists():
        return []
    return json.loads(OBIT_SOURCES_JSON.read_text(encoding="utf-8")).get("sources", [])


def generate_match_targets(conn: sqlite3.Connection, strength: str = "strong", state: str = "all", limit: int = 30) -> list[dict]:
    """Generate obituary search queries for people already found in 1950s directories."""
    res = db.query_people(conn, strength=strength, state=state, limit=limit)
    targets = []
    for p in res["items"]:
        name = p["name"]
        if "," in name:
            sn, gn = [x.strip() for x in name.split(",", 1)]
            display = f"{gn} {sn}".strip()
        else:
            display = name
        place = p["places"][0] if p["places"] else p["state"]
        targets.append(
            {
                "person_key": p["person_key"],
                "name": display,
                "place": f"{place}, {p['state']}",
                "years": f"{p['first_date'][:4]}–{p['last_date'][:4]}",
                "strength": p["strength"],
                "queries": [
                    f'"{display}" "{place}" obituary',
                    f'"{display}" "{place}" obituary cancer',
                ],
            }
        )
    return targets


def create_lead_from_obituary(conn: sqlite3.Connection, obit_id: str, stage: str = "Ready") -> dict:
    obit = get_obituary(conn, obit_id)
    if not obit:
        raise ValueError(f"Obituary not found: {obit_id}")
    person_key = obit["matched_people"][0]["person_key"] if obit["matched_people"] else None
    places = ", ".join(obit["locations"][:3]) or ", ".join(obit["states"]) or "Covered area"
    years = f"{obit['birth_year'] or '?'}–{obit['death_year'] or '?'}"
    cancer_terms = sorted({t for m in obit["cancer_mentions"] if m["direct"] for t in m["terms"]})
    strength_parts = [f"Obituary ({obit['priority']} priority)"]
    if cancer_terms:
        strength_parts.append("Cancer: " + ", ".join(cancer_terms))
    if obit["matched_people"]:
        mp = obit["matched_people"][0]
        strength_parts.append(f"Archive match: {mp['name']} ({mp['strength']}, {mp['years']})")
    elif obit["matched_docs"]:
        md = obit["matched_docs"][0]
        strength_parts.append(f"Archive match: {md['source_title']} p.{md['page']}")

    notes_parts = []
    if obit["survivors"]:
        notes_parts.append("Survivors:\n" + "\n".join(obit["survivors"]))
    if obit["cancer_mentions"]:
        notes_parts.append("Cancer context:\n" + "\n".join(m["sentence"] for m in obit["cancer_mentions"][:2]))

    lead = db.create_lead(
        conn,
        contact=obit["name"],
        place_period=f"{places} · {years}",
        source=obit["source_name"] or obit.get("url") or "Obituary",
        strength_basis=" | ".join(strength_parts),
        stage=stage,
        notes="\n\n".join(notes_parts),
        person_key=person_key,
    )
    # Attach obituary excerpt
    excerpt = (
        obit["cancer_mentions"][0]["sentence"]
        if obit["cancer_mentions"]
        else (obit["survivors"][0] if obit["survivors"] else obit["full_text"][:300])
    )
    db.attach_evidence(
        conn,
        lead["id"],
        excerpt=excerpt,
        note=f"Obituary ({obit['source_name']})",
        source_title=f"Obituary: {obit['name']}",
        url=obit.get("url") or "",
    )
    # Also attach matched 1950s directory listings if matched!
    if person_key:
        person = db.get_person(conn, person_key)
        if person:
            for item in person["listings"][:6]:
                db.attach_evidence(
                    conn,
                    lead["id"],
                    excerpt=item["line"],
                    note=f"Matched 1950s directory: {item['edition']} ({item['place']}, {item['state']})",
                    document_key=item["document_key"],
                    source_title=item.get("source_title") or item["source_key"],
                    page=item["page"],
                    url=item.get("page_url") or "",
                )
    return db.get_lead(conn, lead["id"])  # type: ignore[return-value]
