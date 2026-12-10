"""Directory line reconstruction, residential listing parser, and residence timeline linker."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

import pymupdf

from . import db

# RECA downwinder affected-area presence window (1951-01 to 1962-11)
COVERED_START = "1951-01"
COVERED_END = "1962-11"

MONTHS = {
    m: i + 1
    for i, m in enumerate(
        "january february march april may june july august september october november december".split()
    )
}
SEASONS = {"spring": 4, "summer": 7, "fall": 10, "autumn": 10, "winter": 1}


def page_lines(page: pymupdf.Page) -> list[str]:
    """Rebuild reading-order lines from word boxes, splitting at vertical column gutters."""
    words = [w for w in page.get_text("words") if w[4].strip()]
    if not words:
        return []
    width = page.rect.width
    bins = int(width // 2) + 2
    coverage = [0] * bins
    for x0, _, x1, *_ in words:
        for b in range(max(0, int(x0 // 2)), min(bins, int(x1 // 2) + 1)):
            coverage[b] += 1
    limit = max(1, len(words) // 150)
    splits, run = [], []
    for b in range(int(bins * 0.2), int(bins * 0.8)):
        if coverage[b] <= limit:
            run.append(b)
        else:
            if len(run) >= 4:
                splits.append(run[len(run) // 2] * 2)
            run = []
    if len(run) >= 4:
        splits.append(run[len(run) // 2] * 2)
    edges = [0.0, *splits, width + 1]
    columns: list[list] = [[] for _ in range(len(edges) - 1)]
    for w in words:
        center = (w[0] + w[2]) / 2
        for i in range(len(edges) - 1):
            if edges[i] <= center < edges[i + 1]:
                columns[i].append(w)
                break
    lines: list[str] = []
    for column in columns:
        rows: list[dict] = []
        for w in sorted(column, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
            middle = (w[1] + w[3]) / 2
            height = max(1.0, w[3] - w[1])
            if rows and abs(rows[-1]["y"] - middle) < 0.5 * height:
                rows[-1]["w"].append(w)
            else:
                rows.append({"y": middle, "w": [w]})
        for row in rows:
            text = " ".join(w[4] for w in sorted(row["w"], key=lambda w: w[0]))
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                lines.append(text)
    return lines


EDITION = re.compile(
    r"(?i)\b(?:(january|february|march|april|may|june|july|august|september|october|november|december)"
    r"|(spring|summer|fall|autumn|winter))[\s,]*(?:\d{1,2},\s*)?(19[3-6]\d)"
)
ISSUE = re.compile(r"(?i)issue\s*(19[3-6]\d)\s*-\s*(\d{2,4})")
REVISED = re.compile(
    r"(?i)revised\s+to\s+(january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{1,2},?\s*(19[3-6]\d)"
)


def detect_edition(text: str) -> dict | None:
    head = text[:600]
    if "REEL CONTENTS" in head.upper() or "DIRECTORY" not in head.upper().replace(" ", ""):
        return None
    revised = REVISED.search(head)
    match = EDITION.search(head)
    issue = ISSUE.search(head)
    if match:
        month = MONTHS.get((match.group(1) or "").lower()) or SEASONS[match.group(2).lower()]
        year = int(match.group(3))
        label = f"{(match.group(1) or match.group(2)).title()} {year}"
        later = re.match(r"\s*[-–/]\s*(19)?(\d{2})", head[match.end() :])
        if match.group(2) and match.group(2).lower() == "winter" and later:
            year = 1900 + int(later.group(2))
            label = f"Winter {match.group(3)}–{later.group(2)}"
    elif issue:
        year, month = int(issue.group(1)), 9
        label = f"Issue {issue.group(1)}–{issue.group(2)[-2:]}"
    else:
        return None
    if revised:
        month = MONTHS[revised.group(1).lower()]
        year = int(revised.group(2))
    return {"label": label, "date": f"{year:04d}-{month:02d}"}


BUSINESS = set(
    """co inc corp company cafe motel motels store stores service serv sta station church market
    agcy agency court ct hotel bros laundry theatre theater dealer liquor motors motor hospital
    parlor club lodge school schools dept office ofc bureau garage shop supply supplies sales
    bank barber beauty bar tavern grill inn camp lumber mfg mill mine mines mining assn association
    society union county city state national natl board post depot ranch trading express transfer
    storage cleaners electric gas oil dairy farm drug drugs pharmacy clinic apts apartments apt courts
    restaurant bakery cafeteria insurance realty construction contrs contr plumbing builders
    hardware furniture jewelry radio auto taxi bus airlines airline railway ry college
    university hall library museum park manor homes""".split()
)
STOPWORDS = set(
    """for your the see and of to in on at by with from all any call calls dial use when where what if
    oils oil fuel service supplies information directory telephone page pages number numbers
    emergency long distance local residence business classified listed listing vacation
    line party lines station operator toll rate rates""".split()
)
TITLES = {"mrs", "mr", "miss", "dr", "rev", "jr", "sr", "ii", "iii", "capt", "col", "sgt", "prof", "atty"}
NAME = re.compile(r"^(?:Mc|Mac|O'|O’|De|Di|La|Le|Van)?[A-Z][a-zà-ÿ'’]+(?:-[A-Z][a-zà-ÿ'’]+)?$")
INITIALS = re.compile(r"^[A-Z]{1,3}$")
ADDRESS_START = re.compile(r"^(?:\d|[NSEW]$|[NSEW]\.?$|Rt$|RFD$|Box$|Hwy$|Highway$|Star$|P\.?O\.?$)")
PHONE_TAIL = re.compile(r"[\s\-—–.]{1,}(?:\d{1,5}(?:-[A-Z0-9]{1,3})?|\d{1,3}-[A-Z])\s*$")
LEADERS = re.compile(r"\s*[.·•…_\-—–]{3,}[.·•…_\-—– ]*")


def split_merged(token: str) -> list[str]:
    match = re.fullmatch(r"([A-Z]{1,3})(\d[\w%/!-]*)", token)
    if match:
        return [*match.group(1), match.group(2)]
    match = re.fullmatch(r"([A-Z][a-z]+)([A-Z][a-z]*)", token)
    if match and not token.startswith(("Mc", "Mac")):
        return [match.group(1), match.group(2)]
    return [token]


def parse_listing(line: str, style: str = "space") -> dict | None:
    raw = line
    line = LEADERS.sub(" … ", line).strip()
    if style == "comma":
        match = re.match(r"^([A-Z][A-Za-z'’\-]+),\s*(.+)$", line)
        if not match:
            return None
        surname, rest = match.group(1), match.group(2)
        if "…" not in rest and not re.search(r"\d", rest):
            return None
        if "…" in rest:
            given_part, address = rest.split("…", 1)
        else:
            parts = re.split(r"\s(?=\d)", rest, maxsplit=1)
            given_part, address = parts[0], parts[1] if len(parts) > 1 else ""
        given = [t.strip(".,") for t in given_part.replace(",", " ").split() if t.strip(".,")]
        address = address.strip(" .…")
    else:
        line = PHONE_TAIL.sub("", line).strip()
        tokens = [p for t in line.replace("…", " ").split() for p in split_merged(t)]
        if len(tokens) < 2:
            return None
        surname = tokens[0]
        given, i = [], 1
        while i < len(tokens) and not ADDRESS_START.match(tokens[i]):
            token = tokens[i]
            if INITIALS.match(token):
                given.extend(token)
                i += 1
            elif NAME.match(token) or token.lower().strip(".") in TITLES:
                given.append(token.strip("."))
                i += 1
            else:
                break
        address = " ".join(tokens[i:])

    if not NAME.match(surname) or surname.lower() in BUSINESS or re.search(r"['’]s$", surname):
        return None
    name_tokens = [surname, *given]
    if any(t.lower().strip(".,") in BUSINESS for t in name_tokens):
        return None
    if sum(1 for t in raw.split() if len(t) > 2 and t.isupper()) >= 2:
        return None
    people = [g for g in given if g.lower() not in TITLES]
    if not people or len(given) > 4:
        return None
    if {surname.lower(), *(g.lower() for g in people)} & STOPWORDS:
        return None
    first = people[0]
    if len(first) > 1 and not NAME.match(first):
        return None
    if address and not re.search(r"\d|\b[A-Z][a-z]", address):
        address = ""
    address = re.sub(r"[^\w%/)]+$", "", address).strip()
    if not address:
        return None
    return {
        "surname": surname.replace("’", "'"),
        "given": " ".join(given),
        "first": first,
        "address": address[:200],
        "line": raw,
    }


def household(line: str) -> str | None:
    if re.search(r"\d|…|\.{3}", line) or not line.rstrip().endswith("."):
        return None
    names = [n.strip(" .") for n in line.split(",")]
    if names and all(re.fullmatch(r"[A-Z][a-zA-Z'’ ]{1,30}", n) for n in names if n):
        return ", ".join(n for n in names if n)
    return None


def months_between(a: str, b: str) -> int:
    ay, am = map(int, a.split("-"))
    by, bm = map(int, b.split("-"))
    return (by - ay) * 12 + (bm - am)


def rate(dates: list[str]) -> tuple[str, str]:
    covered = sorted({d for d in dates if COVERED_START <= d <= COVERED_END})
    span = months_between(covered[0], covered[-1]) if len(covered) > 1 else 0
    if len(covered) >= 2 and span >= 12:
        return "strong", f"{len(covered)} editions in 1951–1962 spanning {span} months"
    if covered and len(set(dates)) >= 2:
        return "moderate", f"{len(covered)} covered edition(s) + {len(set(dates)) - len(covered)} adjacent listing(s)"
    if covered:
        return "weak", "1 listing in 1951–1962"
    return "context", "listed outside 1951–1962"


def person_key(state: str, surname: str, first: str) -> str:
    norm = lambda s: re.sub(r"[^a-z]", "", s.lower())
    return f"{state}:{norm(surname)}:{norm(first)}"


def extract_source_listings(conn: sqlite3.Connection, source_key: str, pdf_override: Path | None = None) -> dict:
    """Extract listings for one directory source into SQLite (rebuilding page lines if PDF is present)."""
    src = conn.execute("SELECT * FROM sources WHERE key = ?", (source_key,)).fetchone()
    if not src:
        raise ValueError(f"Unknown source: {source_key}")

    style = src["directory_style"] or "space"
    first_page = int(src["first_page"] or 1)
    fixed_edition = json.loads(src["edition_json"]) if src["edition_json"] else None
    place = src["place"] or src["title"]
    state = src["state"] or "US"

    pdf_path = pdf_override or (Path(src["local_pdf"]) if src["local_pdf"] else None)
    page_lines_map: dict[int, list[str]] = {}
    rebuilt_pages: list[dict] = []

    if pdf_path and pdf_path.exists():
        pdf = pymupdf.open(str(pdf_path))
        try:
            for number in range(1, pdf.page_count + 1):
                lines = page_lines(pdf[number - 1])
                if not lines:
                    continue
                page_lines_map[number] = lines
                text = "\n".join(lines)
                rebuilt_pages.append(
                    {
                        "key": f"{source_key}:{number}",
                        "page": number,
                        "title": src["title"],
                        "url": f"{src['url']}#page={number}" if src["url"] else "",
                        "text": text,
                        "checksum": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    }
                )
        finally:
            pdf.close()
        if rebuilt_pages:
            db.upsert_pages(conn, source_key, rebuilt_pages)
    else:
        rows = conn.execute("SELECT page, text FROM documents WHERE source_key = ? ORDER BY page ASC", (source_key,)).fetchall()
        for r in rows:
            page_lines_map[r["page"]] = [ln.strip() for ln in r["text"].splitlines() if ln.strip()]

    detections: list[tuple[int, dict]] = []
    if not fixed_edition:
        for number in sorted(page_lines_map):
            found = detect_edition("\n".join(page_lines_map[number]))
            if found:
                if detections and number - detections[-1][0] <= 2:
                    detections[-1] = (detections[-1][0], found)
                elif detections and found["label"].lower() == detections[-1][1]["label"].lower():
                    continue
                else:
                    detections.append((number, found))

    listings: list[tuple] = []
    editions_seen: set[str] = set()
    for number in sorted(page_lines_map):
        lines = page_lines_map[number]
        edition = fixed_edition
        for start, found in detections:
            if start <= number:
                edition = found
        if number < first_page or not edition:
            continue
        if re.search(r"(?i)classified", "\n".join(lines[:4])):
            continue
        doc_key = f"{source_key}:{number}"
        for i, line in enumerate(lines):
            parsed = parse_listing(line, style)
            if not parsed:
                continue
            fam = ""
            if style == "comma" and i + 1 < len(lines):
                fam = household(lines[i + 1]) or ""
            editions_seen.add(edition["date"])
            listings.append(
                (
                    source_key,
                    doc_key,
                    person_key(state, parsed["surname"], parsed["first"]),
                    parsed["surname"],
                    parsed["given"],
                    parsed["address"],
                    fam,
                    parsed["line"],
                    number,
                    edition["label"],
                    edition["date"],
                    place,
                    state,
                )
            )

    conn.execute("DELETE FROM listings WHERE source_key = ?", (source_key,))
    conn.executemany(
        """
        INSERT INTO listings (
            source_key, document_key, person_key, surname, given, address, household,
            line, page, edition, edition_date, place, state
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        listings,
    )
    conn.execute("UPDATE sources SET listing_count = ?, is_directory = 1 WHERE key = ?", (len(listings), source_key))
    conn.commit()
    print(f"[extract] {source_key}: {len(listings)} listings across {len(editions_seen)} editions", file=sys.stderr, flush=True)
    return {"source_key": source_key, "listings": len(listings), "editions": sorted(editions_seen)}


def rebuild_people(conn: sqlite3.Connection) -> dict:
    """Group all listings into residence timelines and rebuild people + people_fts."""
    source_meta = {
        r["key"]: {"key": r["key"], "title": r["title"], "publisher": r["publisher"], "url": r["url"]}
        for r in conn.execute("SELECT key, title, publisher, url FROM sources").fetchall()
    }
    rows = conn.execute("SELECT * FROM listings ORDER BY edition_date ASC, page ASC").fetchall()
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[r["person_key"]].append(dict(r))

    conn.execute("DELETE FROM people")
    conn.execute("DELETE FROM people_fts")

    counts = defaultdict(int)
    people_rows = []
    fts_rows = []
    for pkey, items in groups.items():
        dates = [x["edition_date"] for x in items]
        strength, basis = rate(dates)
        counts[strength] += 1
        covered = sorted({d for d in dates if COVERED_START <= d <= COVERED_END})
        names = sorted({f"{x['surname']}, {x['given']}" for x in items}, key=len, reverse=True)
        places = sorted({x["place"] for x in items})
        addresses = sorted({x["address"] for x in items if x["address"]})[:8]
        src_counts: dict[str, int] = defaultdict(int)
        for x in items:
            src_counts[x["source_key"]] += 1
        sources_summary = [
            {**source_meta.get(sk, {"key": sk, "title": sk, "publisher": "", "url": ""}), "count": cnt}
            for sk, cnt in sorted(src_counts.items(), key=lambda kv: -kv[1])
        ]
        search_text = " ".join(
            {
                *names,
                *places,
                *(x["address"] for x in items if x["address"]),
                *(x["household"] for x in items if x["household"]),
            }
        )[:2000]
        span = months_between(covered[0], covered[-1]) if len(covered) > 1 else 0
        people_rows.append(
            (
                pkey,
                names[0],
                items[0]["surname"],
                json.dumps(places),
                items[0]["state"],
                dates[0],
                dates[-1],
                len(set(dates)),
                len(covered),
                span,
                strength,
                basis,
                json.dumps(addresses),
                json.dumps(sources_summary),
                len(items),
                search_text,
            )
        )
        fts_rows.append((pkey, names[0], " ".join(places), search_text))

    conn.executemany(
        """
        INSERT INTO people (
            person_key, name, surname, places_json, state, first_date, last_date,
            editions, covered_editions, covered_span_months, strength, basis,
            addresses_json, sources_json, listing_count, search_text
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        people_rows,
    )
    conn.executemany(
        "INSERT INTO people_fts (person_key, name, places, search_text) VALUES (?, ?, ?, ?)",
        fts_rows,
    )
    conn.commit()
    db.sync_people_enrichments(conn)
    return {"total_people": len(people_rows), "total_listings": len(rows), "strengths": dict(counts)}


def run_extract(conn: sqlite3.Connection, source_keys: list[str] | None = None, log_job: bool = True) -> dict:
    if source_keys:
        targets = source_keys
    else:
        targets = [
            r["key"]
            for r in conn.execute("SELECT key FROM sources WHERE is_directory = 1 AND status = 'imported'").fetchall()
        ]
    target_label = ", ".join(targets) if targets else "all"
    job_id = db.start_job(conn, "extract", target_label, "Extracting directory listings & building timelines") if log_job else None
    try:
        per_source = []
        for sk in targets:
            per_source.append(extract_source_listings(conn, sk))
        summary = rebuild_people(conn)
        result = {"sources": per_source, **summary}
        if job_id:
            db.finish_job(conn, job_id, "done", f"{summary['total_people']} people from {summary['total_listings']} listings", result)
        return result
    except Exception as exc:
        if job_id:
            db.finish_job(conn, job_id, "error", str(exc))
        raise
