"""Unified CLI for Grok Bot and local research workflows."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys

from . import db, extractor, ghl, obituaries, scraper, web


def _dump(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _cmd_stats(conn: sqlite3.Connection, args: argparse.Namespace) -> None:
    stats = {**db.get_stats(conn), "ghl": ghl.status_summary()}
    if args.json:
        return _dump(stats)
    s = stats["strengths"]
    o = stats["obituaries"]
    print(
        f"Sources: {stats['sources_imported']} imported / {stats['sources_catalog']} ready in catalog\n"
        f"Pages indexed: {stats['pages']:,} ({stats['listings']:,} directory listings)\n"
        f"People: {stats['people']:,} (strong 1951–62: {s['strong']:,}, obituaries: {o['total']:,}, cancer clues: {o['cancer']:,})\n"
        f"Leads: {stats['leads']} {stats['lead_stages']}\n"
        f"GHL: {'connected' if stats['ghl']['configured'] else 'not configured (.env)'}"
    )


def _cmd_sources(conn: sqlite3.Connection, args: argparse.Namespace) -> None:
    if args.src_cmd == "list":
        sources = db.list_sources(conn)
        if args.json:
            return _dump(sources)
        for s in sources:
            tag = f"IMPORTED ({s['page_count']}p, {s['listing_count']} listings)" if s["status"] == "imported" else "READY"
            print(f"[{tag}] {s['key']} — {s['title']} ({s['state'] or '?'} · {s['years']})")
    elif args.src_cmd == "add":
        spec = {
            "key": args.key, "title": args.title, "kind": args.kind, "url": args.url, "item_id": args.item_id,
            "place": args.place, "state": args.state, "years": args.years, "publisher": args.publisher,
            "is_directory": args.directory, "directory_style": args.style,
        }
        db.upsert_source(conn, {**spec, "status": "catalog", "spec": spec})
        conn.commit()
        _dump({"ok": True, "key": args.key})


def _cmd_scrape(conn: sqlite3.Connection, args: argparse.Namespace) -> None:
    keys = [s["key"] for s in db.list_sources(conn) if (s.get("spec") or {}).get("enabled")] if args.all_enabled else ([args.source_key] if args.source_key else [])
    if not keys:
        raise SystemExit("Provide a source_key or --all-enabled")
    results = []
    for k in keys:
        res = scraper.scrape_source(conn, k, force=args.force, ocr_override=args.ocr)
        if args.extract and (row := conn.execute("SELECT is_directory FROM sources WHERE key = ?", (k,)).fetchone()) and row["is_directory"]:
            res["extract"] = extractor.run_extract(conn, [k])
        results.append(res)
    _dump(results if len(results) > 1 else results[0])


def _cmd_people(conn: sqlite3.Connection, args: argparse.Namespace) -> None:
    res = db.query_people(conn, query=args.query, strength=args.strength, clue=args.clue, state=args.state, place=args.place, sort=args.sort, limit=args.limit)
    if args.json:
        return _dump(res)
    print(f"Showing {len(res['items'])} of {res['total']:,} people:")
    for p in res["items"]:
        places = ", ".join(p["places"][:2])
        clues = ", ".join(c["label"] for c in p["clues"][:2]) or p["strength"]
        y1 = p["first_date"][:4] if p["first_date"] else str(p.get("birth_year") or "?")
        y2 = p["last_date"][:4] if p["last_date"] else str(p.get("death_year") or "?")
        print(f"  {p['name']:28} | {places}, {p['state']:2} | {y1}–{y2} | {clues} | {p['person_key']}")


def _cmd_person(conn: sqlite3.Connection, args: argparse.Namespace) -> None:
    person = (
        db.add_person_condition(conn, args.person_key, args.add_condition, args.quote, args.condition_source)
        if args.add_condition
        else db.get_person(conn, args.person_key)
    )
    if not person:
        raise SystemExit(f"Person not found: {args.person_key}")
    if args.json:
        return _dump(person)
    print(f"{person['name']} ({', '.join(c['label'] for c in person['clues']) or person['basis']})")
    print(f"Places: {', '.join(person['places'])}, {person['state']} | Key: {person['person_key']}")
    if person["conditions"]:
        print("Conditions:")
        for c in person["conditions"]:
            print(f"  * {c['term']} ({c.get('source', '')}): {c.get('quote', '')}")
    if person["survivors"]:
        print("Survivors:", " | ".join(person["survivors"]))
    for l in person["listings"]:
        print(f"  • {l['edition']} (p.{l['page']}) — {l['line']}")
        if l.get("page_url"):
            print(f"    {l['page_url']}")


def _cmd_leads(conn: sqlite3.Connection, args: argparse.Namespace) -> None:
    if args.leads_cmd == "list":
        _dump(db.list_leads(conn, stage=args.stage, query=args.query))
    elif args.leads_cmd == "from-person":
        lead = db.create_lead_from_person(conn, args.person_key, notes=args.notes)
        _dump(lead)
    elif args.leads_cmd == "create":
        _dump(db.create_lead(conn, contact=args.contact, subject=args.subject, relationship=args.relationship, place_period=args.place_period, email=args.email, phone=args.phone, source=args.source, strength_basis=args.strength, notes=args.notes))
    elif args.leads_cmd == "attach":
        _dump(db.attach_evidence(conn, args.lead_id, excerpt=args.excerpt, note=args.note, document_key=args.doc_key, url=args.url))
    elif args.leads_cmd == "update":
        fields = {k: v for k, v in {
            "contact": args.contact, "relationship": args.relationship, "stage": args.stage,
            "email": args.email, "phone": args.phone, "notes": args.notes,
        }.items() if v is not None}
        _dump(db.update_lead(conn, args.lead_id, fields))


def _cmd_obits(conn: sqlite3.Connection, args: argparse.Namespace) -> None:
    if args.ob_cmd == "sources":
        srcs = obituaries.load_obit_sources()
        if args.json:
            return _dump(srcs)
        for s in srcs:
            print(f"[{s['state']}] {s['key']} — {s['name']}\n    {s['url']}")
    elif args.ob_cmd == "scrape":
        res = obituaries.scrape(conn, args.target, source_name=args.source_name, crawl=args.crawl, max_items=args.max, default_place=args.place, default_state=args.state)
        if args.json:
            return _dump(res)
        print(f"Scraped {res['scraped']} obituaries (cancer: {res['cancer']}, archive matches: {res['matched']}, errors: {res['errors']})")
        for item in res["items"][:10]:
            flags = " ".join(f for f in ("CANCER" if item["cancer_direct"] else "", f"MATCH({item['match_count']})" if item["match_count"] else "") if f)
            print(f"  {item['name']} {flags} | {', '.join(item['locations'][:2])} | {item['person_key']}")
    elif args.ob_cmd == "ingest":
        raw = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8", errors="replace")
        name, death_date = args.name, ""
        if "<html" in raw[:500].lower() or "<body" in raw[:1500].lower():
            ename, body, death_date = obituaries.extract_obituary_from_html(raw)
            name, raw = name or ename, body or raw
        _dump(obituaries.save_obituary(conn, name=name, full_text=raw, url=args.url, source_name=args.source_name, death_date=death_date, default_place=args.place, default_state=args.state))
    elif args.ob_cmd == "rematch":
        _dump(obituaries.rematch_all(conn))
    elif args.ob_cmd == "match-targets":
        _dump(obituaries.generate_match_targets(conn, strength=args.strength, state=args.state, limit=args.limit))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="downwinders", description="Local SQLite, scraping, unified people, GHL handoff, and browser UI toolkit.")
    parser.add_argument("--db", type=Path, default=None, help="Path to SQLite database (default: data/downwinders.db)")
    parser.add_argument("--json", action="store_true", help="Output structured JSON")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("serve", help="Start the local browser dashboard")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--password", default=None, help="Optional Basic Auth password")

    sub.add_parser("stats", help="Show corpus, people, and lead progress stats")

    p_src = sub.add_parser("sources", help="List or add archive sources")
    ss = p_src.add_subparsers(dest="src_cmd", required=True)
    ss.add_parser("list")
    pa = ss.add_parser("add")
    pa.add_argument("--key", required=True)
    pa.add_argument("--title", required=True)
    pa.add_argument("--kind", default="pdf_url", choices=["pdf_url", "loc_telephone", "internet_archive", "bepress_collection"])
    for opt in ("--url", "--item-id", "--place", "--state", "--years", "--publisher"):
        pa.add_argument(opt, default="")
    pa.add_argument("--directory", action="store_true")
    pa.add_argument("--style", default="space", choices=["space", "comma"])

    p = sub.add_parser("scrape", help="Download and index a catalog source")
    p.add_argument("source_key", nargs="?")
    p.add_argument("--all-enabled", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--extract", action="store_true")
    p.add_argument("--ocr", choices=["never", "auto", "always"], default=None)

    p = sub.add_parser("ingest", help="Import any local PDF, TXT, MD, HTML, or JSON file")
    p.add_argument("file", type=Path)
    p.add_argument("--key", required=True)
    p.add_argument("--title", required=True)
    for opt, d in (("--place", ""), ("--state", ""), ("--years", ""), ("--url", ""), ("--publisher", "Local ingest")):
        p.add_argument(opt, default=d)
    p.add_argument("--directory", action="store_true")
    p.add_argument("--style", default="space", choices=["space", "comma"])
    p.add_argument("--extract", action="store_true")

    p = sub.add_parser("extract", help="Parse directory PDFs into listings and rebuild people")
    p.add_argument("--source", action="append")

    p = sub.add_parser("search", help="Full-text search across indexed archive pages")
    p.add_argument("query")
    p.add_argument("--source", default=None)
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("page", help="Read one archive page (e.g. loc-flagstaff-1931-1953:646)")
    p.add_argument("doc_key")

    p = sub.add_parser("people", help="Search or browse unified people (timelines + obituaries + conditions)")
    p.add_argument("--query", "-q", default="")
    p.add_argument("--clue", default="all", choices=["all", "cancer", "strong", "obituary", "matched"])
    p.add_argument("--strength", default="all", choices=["all", "strong", "moderate", "weak", "context", "obituary"])
    p.add_argument("--state", default="all")
    p.add_argument("--place", default="all")
    p.add_argument("--sort", default="clues", choices=["clues", "strength", "name", "place", "years", "sources", "editions", "span", "status"])
    p.add_argument("--limit", type=int, default=30)

    p = sub.add_parser("person", help="Show one person's dossier or attach a condition")
    p.add_argument("person_key")
    p.add_argument("--add-condition", default="")
    p.add_argument("--quote", default="")
    p.add_argument("--condition-source", default="manual")

    p_leads = sub.add_parser("leads", help="Manage research leads")
    ls = p_leads.add_subparsers(dest="leads_cmd", required=True)
    pl = ls.add_parser("list")
    pl.add_argument("--stage", default="all")
    pl.add_argument("--query", "-q", default="")
    pfp = ls.add_parser("from-person")
    pfp.add_argument("person_key")
    pfp.add_argument("--notes", default="")
    pc = ls.add_parser("create")
    pc.add_argument("--contact", required=True)
    for opt, d in (("--subject", ""), ("--relationship", ""), ("--place-period", ""), ("--email", ""), ("--phone", ""), ("--source", ""), ("--strength", ""), ("--notes", "")):
        pc.add_argument(opt, default=d)
    pa = ls.add_parser("attach")
    pa.add_argument("lead_id")
    pa.add_argument("--excerpt", required=True)
    for opt in ("--doc-key", "--url", "--note"):
        pa.add_argument(opt, default="")
    pu = ls.add_parser("update")
    pu.add_argument("lead_id")
    for opt in ("--contact", "--relationship", "--stage", "--email", "--phone", "--notes"):
        pu.add_argument(opt, default=None)

    p_ghl = sub.add_parser("ghl", help="GoHighLevel test and push")
    gs = p_ghl.add_subparsers(dest="ghl_cmd", required=True)
    gs.add_parser("test")
    gs.add_parser("push").add_argument("lead_id")
    gs.add_parser("push-ready")

    p_ob = sub.add_parser("obits", help="Scrape, ingest, and match obituaries into People")
    osub = p_ob.add_subparsers(dest="ob_cmd", required=True)
    osub.add_parser("sources")
    pos = osub.add_parser("scrape")
    pos.add_argument("target")
    pos.add_argument("--crawl", action="store_true")
    pos.add_argument("--max", type=int, default=20)
    for opt in ("--source-name", "--place", "--state"):
        pos.add_argument(opt, default="")
    poi = osub.add_parser("ingest")
    poi.add_argument("file")
    for opt, d in (("--name", ""), ("--url", ""), ("--source-name", "Grok Bot"), ("--place", ""), ("--state", "")):
        poi.add_argument(opt, default=d)
    osub.add_parser("rematch")
    pmt = osub.add_parser("match-targets")
    pmt.add_argument("--strength", default="strong", choices=["all", "strong", "moderate", "weak"])
    pmt.add_argument("--state", default="all")
    pmt.add_argument("--limit", type=int, default=30)
    _accept_json_anywhere(parser)
    return parser


def _accept_json_anywhere(parser: argparse.ArgumentParser) -> None:
    """Let `--json` follow any subcommand (`stats --json`), not only precede it."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                child.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="Output structured JSON")
                _accept_json_anywhere(child)


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)
    if args.cmd == "serve":
        web.serve(host=args.host or os.environ.get("HOST") or "127.0.0.1", port=args.port or int(os.environ.get("PORT") or "8787"), db_path=args.db, password=args.password)
        return

    conn = db.connect(args.db)
    db.sync_catalog(conn)
    try:
        if args.cmd == "stats":
            _cmd_stats(conn, args)
        elif args.cmd == "sources":
            _cmd_sources(conn, args)
        elif args.cmd == "scrape":
            _cmd_scrape(conn, args)
        elif args.cmd == "ingest":
            res = scraper.ingest_local_file(conn, args.file, args.key, args.title, args.place, args.state, args.years, args.url, args.publisher, args.directory, args.style)
            if args.extract or args.directory:
                res["extract"] = extractor.run_extract(conn, [args.key])
            _dump(res)
        elif args.cmd == "extract":
            _dump(extractor.run_extract(conn, args.source))
        elif args.cmd == "search":
            rows = db.search_documents(conn, args.query, source_key=args.source, limit=args.limit)
            if args.json:
                _dump(rows)
            else:
                for r in rows:
                    print(f"{r['key']} ({r['source_title']} p.{r['page']})\n  {r['snippet']}\n  {r['url']}")
        elif args.cmd == "page":
            doc = db.get_document(conn, args.doc_key)
            if not doc:
                raise SystemExit(f"Page not found: {args.doc_key}")
            _dump(doc) if args.json else print(f"{doc['source_title']} — Page {doc['page']} ({doc['url']})\n{'-' * 60}\n{doc['text']}")
        elif args.cmd == "people":
            _cmd_people(conn, args)
        elif args.cmd == "person":
            _cmd_person(conn, args)
        elif args.cmd == "leads":
            _cmd_leads(conn, args)
        elif args.cmd == "obits":
            _cmd_obits(conn, args)
        elif args.cmd == "ghl":
            _dump(ghl.test_connection() if args.ghl_cmd == "test" else (ghl.push_lead(conn, args.lead_id) if args.ghl_cmd == "push" else ghl.push_ready_leads(conn)))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
