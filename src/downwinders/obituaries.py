"""Obituary scraping, RECA cancer/survivor extraction, and 1950s archive cross-matching."""

from __future__ import annotations

import gzip
import hashlib
import html as html_lib
import json
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import db

USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
OBIT_SOURCES_JSON = db.ROOT / "obituary_sources.json"

CANCER_PATTERNS: list[tuple[str, re.Pattern]] = [
    (label, re.compile(pattern, re.I))
    for label, pattern in [
        ("leukemia", r"\bleukemia\b"),
        ("multiple myeloma", r"\b(?:multiple\s+)?myeloma\b"),
        ("lymphoma", r"\b(?:non-?hodgkin'?s?\s+)?lymphoma\b|\bhodgkin'?s?\b"),
        ("thyroid cancer", r"\bthyroid\s+(?:cancer|carcinoma|tumor)\b"),
        ("breast cancer", r"\bbreast\s+cancer\b"),
        ("esophageal cancer", r"\besophageal\s+cancer\b|\bcancer\s+of\s+the\s+esophagus\b"),
        ("stomach cancer", r"\b(?:stomach|gastric)\s+cancer\b"),
        ("pharynx cancer", r"\b(?:pharynx|throat|pharyngeal)\s+cancer\b"),
        ("small intestine cancer", r"\bsmall\s+intestine\s+cancer\b"),
        ("pancreatic cancer", r"\bpancreatic\s+cancer\b|\bcancer\s+of\s+the\s+pancreas\b"),
        ("bile duct cancer", r"\bbile\s+duct\s+cancer\b|\bcholangiocarcinoma\b"),
        ("gallbladder cancer", r"\bgall\s*bladder\s+cancer\b"),
        ("salivary gland cancer", r"\bsalivary\s+gland\s+cancer\b"),
        ("bladder cancer", r"\b(?:urinary\s+)?bladder\s+cancer\b"),
        ("brain cancer", r"\bbrain\s+(?:cancer|tumor)\b|\bglioblastoma\b"),
        ("colon cancer", r"\b(?:colon|colorectal|rectal)\s+cancer\b"),
        ("ovarian cancer", r"\bovarian\s+cancer\b"),
        ("lung cancer", r"\blung\s+cancer\b"),
        ("liver cancer", r"\bliver\s+cancer\b|\bhepatocellular\b"),
        ("prostate cancer", r"\bprostate\s+cancer\b"),
        ("kidney cancer", r"\bkidney\s+cancer\b|\brenal\s+(?:cell\s+)?(?:cancer|carcinoma)\b"),
        ("melanoma", r"\bmelanoma\b"),
        ("carcinoma/sarcoma", r"\b(?:carcinoma|sarcoma|mesothelioma|myelodysplastic)\b"),
        ("cancer", r"\bcancer\b"),
    ]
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

# A cancer mention is attributed to a relative when, shortly before the disease term,
# the sentence names a family member ("his wife", "their son") or uses someone else's
# possessive name ("following Aileen's treatment for Hodgkin's").
RELATIVE_WINDOW = 90
RELATION_RE = re.compile(
    r"\b(?:wife|husband|spouse|son|daughter|child|children|mother|father|mom|dad|parents?|brother|sister|"
    r"sibling|grandson|granddaughter|grandchild(?:ren)?|grandmother|grandfather|aunt|uncle|nephew|niece|"
    r"cousin|in-law|stepson|stepdaughter|fianc[ée]e?|sweetheart)s?(?:'s|')?\b",
    re.I,
)
POSSESSIVE_NAME_RE = re.compile(r"\b([A-Z][a-z]+)'s\b")
NOT_PEOPLE = {"hodgkin", "huntsman", "jude", "lou", "gehrig", "parkinson", "alzheimer", "crohn", "god", "today"}


SELF_CUE_RE = re.compile(r"\b(?:his|her|their)\s+own\s+(?:\w+\s+){0,2}$", re.I)


def _relative_mention(sentence: str, term_start: int, self_names: set[str]) -> bool:
    before = sentence[max(0, term_start - RELATIVE_WINDOW):term_start]
    if SELF_CUE_RE.search(before):
        return False
    if RELATION_RE.search(before):
        return True
    return any(
        m.group(1).lower() not in self_names and m.group(1).lower() not in NOT_PEOPLE
        for m in POSSESSIVE_NAME_RE.finditer(before)
    )


# (label, state, optional custom regex; default matches word-bounded label)
_RAW_PLACES: list[tuple[str, str, str | None]] = [
    ("St. George", "UT", r"\bSt\.?\s*George\b|\bSaint\s+George\b"),
    ("Washington County", "UT", None), ("Hurricane", "UT", r"\bHurricane,?\s*(?:UT|Utah)\b"),
    ("Santa Clara", "UT", r"\bSanta\s+Clara,?\s*(?:UT|Utah)\b"), ("Ivins", "UT", r"\bIvins,?\s*(?:UT|Utah)\b"),
    ("Cedar City", "UT", None), ("Kanab", "UT", None), ("Parowan", "UT", None),
    ("Provo", "UT", None), ("Orem", "UT", None), ("Heber City", "UT", r"\bHeber(?:\s+City)?\b|\bWasatch\s+County\b"),
    ("Salt Lake City", "UT", r"\bSalt\s+Lake\b"), ("Ogden", "UT", None),
    ("Logan", "UT", r"\bLogan,?\s*(?:UT|Utah)\b"), ("Vernal", "UT", None),
    ("Price", "UT", r"\bPrice,?\s*(?:UT|Utah)\b"), ("Moab", "UT", None), ("Nephi", "UT", None),
    ("Richfield", "UT", r"\bRichfield,?\s*(?:UT|Utah)\b"), ("Utah", "UT", None),
    ("Flagstaff", "AZ", None), ("Ash Fork", "AZ", r"\bAsh\s*Fork\b"),
    ("Williams", "AZ", r"\bWilliams,?\s*(?:AZ|Arizona)\b"), ("Winslow", "AZ", r"\bWinslow,?\s*(?:AZ|Arizona)\b"),
    ("Prescott", "AZ", None), ("Jerome", "AZ", r"\bJerome,?\s*(?:AZ|Arizona)\b"),
    ("Globe", "AZ", r"\bGlobe,?\s*(?:AZ|Arizona)\b"), ("Winkelman", "AZ", None),
    ("Hayden", "AZ", r"\bHayden,?\s*(?:AZ|Arizona)\b"), ("Sedona", "AZ", None),
    ("Holbrook", "AZ", None), ("Kingman", "AZ", None), ("Page", "AZ", r"\bPage,?\s*(?:AZ|Arizona)\b"),
    ("Coconino County", "AZ", r"\bCoconino\b"), ("Yavapai County", "AZ", r"\bYavapai\b"),
    ("Gila County", "AZ", None), ("Navajo County", "AZ", None), ("Apache County", "AZ", None), ("Mohave County", "AZ", r"\bMohave\b"),
    ("Twin Falls", "ID", None), ("Pocatello", "ID", None), ("Idaho Falls", "ID", None),
    ("Boise", "ID", None), ("Rexburg", "ID", None), ("Blackfoot", "ID", None), ("Burley", "ID", None), ("Idaho", "ID", None),
    ("Albuquerque", "NM", None), ("Santa Fe", "NM", None), ("Las Cruces", "NM", None), ("Alamogordo", "NM", None),
    ("Socorro", "NM", None), ("Los Alamos", "NM", None), ("Farmington", "NM", r"\bFarmington,?\s*(?:NM|New\s+Mexico)\b"), ("New Mexico", "NM", None),
    ("Las Vegas", "NV", None), ("Mesquite", "NV", r"\bMesquite,?\s*(?:NV|Nevada)\b"),
    ("Ely", "NV", r"\bEly,?\s*(?:NV|Nevada)\b"), ("Tonopah", "NV", None), ("Caliente", "NV", None),
    ("Pioche", "NV", None), ("Elko", "NV", None), ("Nye County", "NV", None),
    ("Lincoln County", "NV", r"\bLincoln\s+County,?\s*(?:NV|Nevada)\b"), ("White Pine County", "NV", r"\bWhite\s+Pine\b"), ("Nevada", "NV", None),
]
COVERED_PLACES = [(p, st, re.compile(pat or rf"\b{re.escape(p)}\b", re.I)) for p, st, pat in _RAW_PLACES]
STATE_NAMES = {"Utah", "Idaho", "New Mexico", "Nevada"}
SURVIVOR_RE = re.compile(r"\b(?:survived\s+by|is\s+survived|leaves\s+behind|(?:he|she)\s+leaves|cherished\s+by|remembered\s+by|living\s+children)\b", re.I)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text).strip()) if s.strip()]


def extract_cancer_mentions(text: str, name: str = "") -> tuple[bool, list[dict]]:
    """Return (has a direct mention about the deceased, all mentions).

    Each mention is tagged `about`: "self", "relative" (a family member's illness), or
    "donation" (memorial-gift wording only). Only "self" mentions count as direct.
    """
    self_names = {w.lower() for w in re.findall(r"[A-Za-z]+", name) if len(w) > 1}
    mentions, direct_found, seen = [], False, set()
    for sentence in _sentences(text):
        hits = [(label, m.start()) for label, pat in CANCER_PATTERNS if (m := pat.search(sentence))]
        if not hits or sentence[:120] in seen:
            continue
        seen.add(sentence[:120])
        labels = [t for t, _ in hits if t != "cancer"] or [t for t, _ in hits]
        if DONATION_ONLY.search(sentence) and not DIRECT_ILLNESS.search(sentence):
            about = "donation"
        elif all(_relative_mention(sentence, pos, self_names) for _, pos in hits):
            about = "relative"
        else:
            about = "self"
        direct_found = direct_found or about == "self"
        mentions.append({"terms": labels, "direct": about == "self", "about": about, "sentence": sentence[:500]})
    return direct_found, mentions


def extract_locations(text: str) -> tuple[list[str], list[str]]:
    places, states = [], set()
    for place, state, pat in COVERED_PLACES:
        if pat.search(text):
            states.add(state)
            entry = f"{place}, {state}"
            if place not in STATE_NAMES and entry not in places:
                places.append(entry)
    return (places[:12] or sorted(states)), sorted(states)


def extract_survivors(text: str) -> list[str]:
    return [s[:500] for s in _sentences(text) if SURVIVOR_RE.search(s)][:4]


def parse_name_parts(full_name: str) -> tuple[str, str, list[str]]:
    cleaned = re.sub(r"\b(?:obituary|obituaries|in\s+loving\s+memory\s+of|remembering)\b", "", full_name, flags=re.I)
    cleaned = re.sub(r"\s*[\|\-–—]\s*.*$|\(\s*\d{4}\s*[-–—]\s*\d{4}\s*\)", "", cleaned).strip()
    extra = [t for p in re.findall(r"\(([^)]+)\)", cleaned) for t in re.findall(r"[A-Za-z'-]+", p) if len(t) > 1]
    tokens = [t.strip(".,") for t in re.sub(r"\([^)]*\)|[\"“”][^\"“”]*[\"“”]", " ", cleaned).split() if t.strip(".,")]
    while len(tokens) > 2 and tokens[-1].lower() in {"jr", "sr", "ii", "iii", "iv", "md", "phd", "dds", "esq"}:
        tokens.pop()
    while len(tokens) > 2 and tokens[0].lower() in {"mr", "mrs", "ms", "miss", "dr", "rev", "elder", "sister", "brother"}:
        tokens.pop(0)
    return (tokens[-1] if len(tokens) > 1 else ""), (tokens[0] if tokens else ""), extra


def extract_years_and_age(text: str) -> tuple[int | None, int | None, int | None]:
    birth = death = age = None
    if m := re.search(r"\b(19\d{2}|18\d{2})\s*[-–—]\s*(20\d{2}|19\d{2})\b", text[:600]):
        birth, death = int(m.group(1)), int(m.group(2))
    else:
        if m := re.search(r"\bborn\b[^.]{0,50}\b(19\d{2}|18\d{2})\b", text, re.I):
            birth = int(m.group(1))
        if m := re.search(r"\b(?:died|passed\s+away|departed)\b[^.]{0,50}\b(20\d{2}|19\d{2})\b", text, re.I):
            death = int(m.group(1))
    if m := re.search(r"\b(?:age|aged)\s+(\d{2,3})\b|\b(\d{2,3})\s*,?\s*(?:passed\s+away|died|of\s+[A-Z])", text[:1200], re.I):
        val = int(m.group(1) or m.group(2))
        if 15 <= val <= 115:
            age = val
    return birth, death, age


def cross_match_archive(conn: sqlite3.Connection, surname: str, first_name: str, extra_surnames: list[str], states: list[str]) -> tuple[list[dict], list[dict]]:
    norm = lambda s: re.sub(r"[^a-z]", "", s.lower())
    fn = norm(first_name)
    raw_surnames = [s for s in [surname, *extra_surnames] if norm(s)]
    if not fn or not raw_surnames:
        return [], []

    matched_people, seen_p = [], set()
    for sn in {norm(s) for s in raw_surnames}:
        rows = conn.execute(
            "SELECT person_key, name, places_json, state, first_date, last_date, strength, basis "
            "FROM people WHERE has_timeline = 1 AND person_key LIKE ?",
            (f"%:{sn}:{fn}",),
        ).fetchall()
        for r in rows:
            if r["person_key"] in seen_p:
                continue
            seen_p.add(r["person_key"])
            matched_people.append({
                "person_key": r["person_key"], "name": r["name"], "places": json.loads(r["places_json"]),
                "state": r["state"], "years": f"{r['first_date'][:4]}–{r['last_date'][:4]}",
                "strength": r["strength"], "basis": r["basis"], "state_match": r["state"] in states,
            })
    matched_people.sort(key=lambda m: (not m["state_match"], m["strength"] != "strong", m["name"]))

    matched_docs, seen_d = [], set()
    if len(fn) >= 3:
        for sn_raw in raw_surnames[:2]:
            if len(norm(sn_raw)) < 3:
                continue
            adj = re.compile(rf"\b(?:{re.escape(first_name)}[\w\s.\-]{{0,18}}{re.escape(sn_raw)}|{re.escape(sn_raw)},\s*{re.escape(first_name)})\b", re.I)
            for h in db.search_documents(conn, f"{first_name} {sn_raw}", limit=8):
                if h["key"] in seen_d or h["source_key"].startswith("loc-") or h["source_key"] == "ia-heber-utah-1954":
                    continue
                doc = db.get_document(conn, h["key"])
                if doc and adj.search(doc["text"]):
                    seen_d.add(h["key"])
                    matched_docs.append({"document_key": h["key"], "source_title": h["source_title"], "page": h["page"], "url": h["url"], "snippet": h["snippet"]})
    return matched_people[:10], matched_docs[:5]


def save_obituary(
    conn: sqlite3.Connection, name: str, full_text: str, url: str = "",
    source_name: str = "", death_date: str = "", default_place: str = "", default_state: str = "",
) -> dict:
    clean_text = re.sub(r"\n{3,}", "\n\n", full_text).strip()
    if not clean_text:
        raise ValueError("Obituary text is empty")
    name = (name or "").strip() or clean_text.splitlines()[0][:80]
    surname, first_name, extra = parse_name_parts(name)
    birth_year, death_year, age = extract_years_and_age(clean_text)
    cancer_direct, cancer_mentions = extract_cancer_mentions(clean_text, name)
    locations, states = extract_locations(clean_text)
    if default_state and default_state not in states:
        states = sorted({*states, default_state})
    if default_place and not any(default_place.lower() in p.lower() for p in locations):
        locations.append(f"{default_place}, {default_state}".strip(", "))
    survivors = extract_survivors(clean_text)
    matched_people, matched_docs = cross_match_archive(conn, surname, first_name, extra, states)
    match_count = len(matched_people) + len(matched_docs)
    priority = "high" if (cancer_direct or any(m["strength"] == "strong" for m in matched_people)) else ("medium" if (match_count or states) else "low")
    obit_id = hashlib.sha256((url or f"{name}|{source_name}|{clean_text[:200]}").encode("utf-8")).hexdigest()[:16]

    conn.execute(
        """
        INSERT INTO obituaries (
            id, url, source_name, name, surname, first_name, birth_year, death_year, death_date, age,
            locations_json, states_json, cancer_direct, cancer_mentions_json, survivors_json,
            matched_people_json, matched_docs_json, match_count, priority, full_text, scraped_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name=excluded.name, surname=excluded.surname, first_name=excluded.first_name,
            birth_year=excluded.birth_year, death_year=excluded.death_year, death_date=excluded.death_date,
            age=excluded.age, locations_json=excluded.locations_json, states_json=excluded.states_json,
            cancer_direct=excluded.cancer_direct, cancer_mentions_json=excluded.cancer_mentions_json,
            survivors_json=excluded.survivors_json, matched_people_json=excluded.matched_people_json,
            matched_docs_json=excluded.matched_docs_json, match_count=excluded.match_count,
            priority=excluded.priority, full_text=excluded.full_text, scraped_at=excluded.scraped_at
        """,
        (
            obit_id, url or None, source_name, name, surname, first_name, birth_year, death_year, death_date, age,
            json.dumps(locations), json.dumps(states), int(cancer_direct), json.dumps(cancer_mentions),
            json.dumps(survivors), json.dumps(matched_people), json.dumps(matched_docs), match_count,
            priority, clean_text, db.utc_now(),
        ),
    )
    conn.commit()
    db.sync_people_enrichments(conn)
    person_key = matched_people[0]["person_key"] if matched_people else f"OBIT:{obit_id}"
    return {"id": obit_id, "person_key": person_key, "name": name, "cancer_direct": cancer_direct, "match_count": match_count, "priority": priority, "locations": locations}


def rematch_all(conn: sqlite3.Connection) -> dict:
    """Re-run cancer extraction and archive matching for every stored obituary."""
    rows = conn.execute("SELECT id, name, states_json, full_text FROM obituaries").fetchall()
    matched = 0
    for r in rows:
        cancer_direct, cancer_mentions = extract_cancer_mentions(r["full_text"] or "", r["name"])
        surname, first_name, extra = parse_name_parts(r["name"])
        mp, md = cross_match_archive(conn, surname, first_name, extra, json.loads(r["states_json"] or "[]"))
        mc = len(mp) + len(md)
        matched += int(mc > 0)
        prio = "high" if (cancer_direct or any(m["strength"] == "strong" for m in mp)) else ("medium" if mc else "low")
        conn.execute(
            "UPDATE obituaries SET cancer_direct=?, cancer_mentions_json=?, matched_people_json=?, matched_docs_json=?, "
            "match_count=?, priority=? WHERE id=?",
            (int(cancer_direct), json.dumps(cancer_mentions), json.dumps(mp), json.dumps(md), mc, prio, r["id"]),
        )
    conn.commit()
    db.sync_people_enrichments(conn)
    return {"total": len(rows), "matched": matched}


# ---------------------------------------------------------------- HTML / RSS / Sitemap Scraping


def _fetch(url: str, timeout: int = 20) -> tuple[bytes, str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xml;q=0.9,*/*;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        if url.lower().endswith(".gz") or resp.headers.get("Content-Encoding", "").lower() == "gzip":
            try:
                data = gzip.decompress(data)
            except Exception:
                pass
        return data, resp.geturl(), resp.headers.get("Content-Type", "")


def strip_html(fragment: str) -> str:
    fragment = re.sub(r"<(script|style|noscript|svg|header|footer|nav)[^>]*>[\s\S]*?</\1>", " ", fragment, flags=re.I)
    fragment = re.sub(r"<(?:br|p|div|li|h[1-6]|tr)[^>]*>", "\n", fragment, flags=re.I)
    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", fragment))
    return "\n".join(ln for ln in (re.sub(r"[ \t]+", " ", x).strip() for x in text.splitlines()) if ln)


def extract_obituary_from_html(raw_html: str) -> tuple[str, str, str]:
    name = body = death_date = ""
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>([\s\S]*?)</script>', raw_html, re.I):
        try:
            payload = json.loads(m.group(1).strip())
        except Exception:
            continue
        for obj in (payload if isinstance(payload, list) else (payload.get("@graph") or [payload])):
            if not isinstance(obj, dict):
                continue
            if not name and isinstance(obj.get("headline"), str):
                name = html_lib.unescape(obj["headline"]).strip()
            if not name and obj.get("@type") == "Person" and isinstance(obj.get("name"), str):
                name = html_lib.unescape(obj["name"]).strip()
            if not body and isinstance(obj.get("articleBody"), str) and len(obj["articleBody"]) > 120:
                body = strip_html(html_lib.unescape(obj["articleBody"]))
            if not body and isinstance(obj.get("description"), str) and len(obj["description"]) > 200:
                body = strip_html(html_lib.unescape(obj["description"]))
            if not death_date and isinstance(obj.get("datePublished"), str):
                death_date = obj["datePublished"][:10]

    for pat in (r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', r"<h1[^>]*>([\s\S]*?)</h1>", r"<title[^>]*>([\s\S]*?)</title>"):
        if not name and (m := re.search(pat, raw_html, re.I)):
            name = strip_html(m.group(1)).strip()

    if not body:
        for pat in (
            r'<div[^>]+(?:class|id)=["\'][^"\']*(?:obituary[-_ ]?(?:text|body|content)|asset-body|tribute-text)[^"\']*["\'][^>]*>([\s\S]*?)</div>',
            r"<article[^>]*>([\s\S]*?)</article>",
            r"<main[^>]*>([\s\S]*?)</main>",
        ):
            if (m := re.search(pat, raw_html, re.I)) and len(cand := strip_html(m.group(1))) > 150:
                body = cand
                break
    if not body:
        paras = [strip_html(p) for p in re.findall(r"<p[^>]*>([\s\S]*?)</p>", raw_html, re.I)]
        body = "\n\n".join(p for p in paras if len(p) > 40 and not re.search(r"cookie|subscribe|sign in|all rights reserved", p, re.I))
    return name, body, death_date


def _discover_html_links(raw_html: str, base_url: str) -> list[str]:
    base_host = urllib.parse.urlparse(base_url).netloc
    seen, links = set(), []
    for href in re.findall(r'href=["\']([^"\']+)["\']', raw_html, re.I):
        full = urllib.parse.urljoin(base_url, html_lib.unescape(href)).split("#")[0]
        p = urllib.parse.urlparse(full)
        path = p.path.rstrip("/")
        if p.scheme not in ("http", "https") or p.netloc != base_host or not path or path in ("/obituaries", "/obituary", "/tributes"):
            continue
        if re.search(r"/(?:obituar(?:y|ies)|tribute|memorial)/[^/]+", path, re.I) and not re.search(
            r"(?:notifications?|submissions?|submit|subscribe|flowers|trees|search|category|tag|page/\d+|send-|plant-)", path, re.I
        ):
            if full not in seen:
                seen.add(full)
                links.append(full)
    return links


def _discover_xml_entries(raw_xml: bytes, max_items: int) -> list[dict]:
    root = ET.fromstring(raw_xml)
    tag = root.tag.split("}")[-1].lower()
    ns = (root.tag.split("}")[0] + "}") if "}" in root.tag else ""

    if tag == "sitemapindex":
        locs = [el.text.strip() for el in root.findall(f".//{ns}loc") if el.text]
        ob_maps = [u for u in locs if re.search(r"obituar|tribute", u, re.I)] or locs
        out: list[dict] = []
        for sm in ob_maps[:3]:
            try:
                out.extend(_discover_xml_entries(_fetch(sm)[0], max_items))
                if len(out) >= max_items:
                    break
            except Exception as exc:
                print(f"[obits] sitemap error {sm}: {exc}", file=sys.stderr)
        return out[:max_items]

    if tag == "urlset":
        items = [
            {"url": loc.strip(), "date": (u.findtext(f"{ns}lastmod") or "")[:10]}
            for u in root.findall(f".//{ns}url")
            if (loc := u.findtext(f"{ns}loc")) and re.search(r"obituar|tribute|memorial", loc, re.I)
        ]
        items.sort(key=lambda x: x["date"], reverse=True)
        return items[:max_items]

    if tag == "rss" or root.find(".//item") is not None:
        return [
            {"url": (i.findtext("link") or "").strip(), "title": (i.findtext("title") or "").strip(),
             "description": strip_html(i.findtext("description") or ""), "date": (i.findtext("pubDate") or "").strip()}
            for i in root.findall(".//item")[:max_items]
        ]

    if tag == "feed":
        return [
            {"url": (e.find(f"{ns}link").attrib.get("href", "") if e.find(f"{ns}link") is not None else "").strip(),
             "title": (e.findtext(f"{ns}title") or "").strip(),
             "description": strip_html(e.findtext(f"{ns}summary") or e.findtext(f"{ns}content") or ""), "date": ""}
            for e in root.findall(f".//{ns}entry")[:max_items]
        ]
    return []


def load_obit_sources() -> list[dict]:
    return json.loads(OBIT_SOURCES_JSON.read_text(encoding="utf-8")).get("sources", []) if OBIT_SOURCES_JSON.exists() else []


def scrape(
    conn: sqlite3.Connection, target: str, source_name: str = "", crawl: bool = False,
    max_items: int = 20, default_place: str = "", default_state: str = "", delay: float = 0.6,
) -> dict:
    """Scrape a preset source key OR any URL (obituary page, listing page, RSS, or sitemap.xml)."""
    presets = {s["key"]: s for s in load_obit_sources()}
    if target in presets:
        s = presets[target]
        url = s["url"]
        source_name = source_name or s["name"]
        crawl = crawl or bool(s.get("crawl"))
        default_place = default_place or s.get("place", "")
        default_state = default_state or s.get("state", "")
    else:
        url = target

    source_label = source_name or urllib.parse.urlparse(url).netloc
    job_id = db.start_job(conn, "obits-scrape", source_label, f"Scraping {url}")
    try:
        raw, final_url, ctype = _fetch(url)
        is_xml = "xml" in ctype.lower() or url.lower().endswith((".xml", ".xml.gz", ".rss")) or raw.lstrip()[:20].startswith((b"<?xml", b"<rss", b"<feed", b"<urlset", b"<sitemapindex"))

        targets = _discover_xml_entries(raw, max_items) if is_xml else []
        if not is_xml:
            html_str = raw.decode("utf-8", errors="replace")
            if crawl:
                targets = [{"url": ln} for ln in _discover_html_links(html_str, final_url)[:max_items]]
            if not targets:
                name, body, death_date = extract_obituary_from_html(html_str)
                if len(body) < 60:
                    raise RuntimeError("Could not extract obituary text (page may be JS-rendered; use `obits ingest`).")
                saved = save_obituary(conn, name=name, full_text=body, url=final_url, source_name=source_label, death_date=death_date, default_place=default_place, default_state=default_state)
                stats = {"scraped": 1, "cancer": int(saved["cancer_direct"]), "matched": int(saved["match_count"] > 0), "errors": 0}
                db.finish_job(conn, job_id, "done", f"1 obituary saved ({saved['name']})", stats)
                return {"items": [saved], **stats}

        saved_items, errors = [], 0
        for idx, t in enumerate(targets):
            if idx > 0 and delay > 0:
                time.sleep(delay)
            try:
                name, body, death_date, item_url = t.get("title", ""), t.get("description", ""), t.get("date", ""), t.get("url", "")
                if item_url:
                    iraw, item_url, _ = _fetch(item_url)
                    ename, ebody, edate = extract_obituary_from_html(iraw.decode("utf-8", errors="replace"))
                    name, death_date = ename or name, edate or death_date
                    if len(ebody) > len(body):
                        body = ebody
                if len(body) >= 60:
                    saved_items.append(save_obituary(conn, name=name, full_text=body, url=item_url, source_name=source_label, death_date=death_date, default_place=default_place, default_state=default_state))
            except Exception as exc:
                errors += 1
                print(f"[obits] skip {t.get('url', '')}: {exc}", file=sys.stderr)

        stats = {
            "scraped": len(saved_items),
            "cancer": sum(int(x["cancer_direct"]) for x in saved_items),
            "matched": sum(int(x["match_count"] > 0) for x in saved_items),
            "errors": errors,
        }
        db.finish_job(conn, job_id, "done", f"{stats['scraped']} obituaries ({stats['cancer']} cancer, {stats['matched']} archive matches)", stats)
        return {"items": saved_items, **stats}
    except Exception as exc:
        db.finish_job(conn, job_id, "error", str(exc))
        raise


def generate_match_targets(conn: sqlite3.Connection, strength: str = "strong", state: str = "all", limit: int = 30) -> list[dict]:
    res = db.query_people(conn, strength=strength, state=state, limit=limit)
    out = []
    for p in res["items"]:
        display = " ".join(x.strip() for x in reversed(p["name"].split(",", 1))) if "," in p["name"] else p["name"]
        place = p["places"][0] if p["places"] else p["state"]
        out.append({
            "person_key": p["person_key"], "name": display, "place": f"{place}, {p['state']}",
            "years": f"{p['first_date'][:4]}–{p['last_date'][:4]}", "strength": p["strength"],
            "queries": [f'"{display}" "{place}" obituary', f'"{display}" "{place}" obituary cancer'],
        })
    return out
