"""Unified CLI for Grok Bot and local research workflows."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from . import db, extractor, ghl, obituaries, scraper, web


def _print(data: object, as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(json.dumps(data, indent=2, ensure_ascii=False))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="downwinders",
        description="Local SQLite, scraping, person-linking, GHL handoff, and browser UI toolkit.",
    )
    parser.add_argument("--db", type=Path, default=None, help="Path to SQLite database (default: data/downwinders.db)")
    parser.add_argument("--json", action="store_true", help="Output structured JSON")
    sub = parser.add_subparsers(dest="cmd", required=True)

    # serve
    p_serve = sub.add_parser("serve", help="Start the local browser dashboard")
    p_serve.add_argument("--host", default=None, help="Bind host (defaults to HOST env or 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=None, help="Port number (defaults to PORT env or 8787)")
    p_serve.add_argument("--password", default=None, help="Optional Basic Auth password (overrides DASHBOARD_PASSWORD)")

    # stats
    sub.add_parser("stats", help="Show corpus, timeline, and lead progress stats")

    # sources
    p_src = sub.add_parser("sources", help="List or add archive sources")
    src_sub = p_src.add_subparsers(dest="src_cmd", required=True)
    src_sub.add_parser("list", help="List imported and ready-to-scrape sources")
    p_src_add = src_sub.add_parser("add", help="Add a source to the catalog")
    p_src_add.add_argument("--key", required=True)
    p_src_add.add_argument("--title", required=True)
    p_src_add.add_argument("--kind", default="pdf_url", choices=["pdf_url", "loc_telephone", "internet_archive", "bepress_collection"])
    p_src_add.add_argument("--url", default="")
    p_src_add.add_argument("--item-id", default="")
    p_src_add.add_argument("--place", default="")
    p_src_add.add_argument("--state", default="")
    p_src_add.add_argument("--years", default="")
    p_src_add.add_argument("--publisher", default="")
    p_src_add.add_argument("--directory", action="store_true", help="Parse as residential directory")
    p_src_add.add_argument("--style", default="space", choices=["space", "comma"])

    # scrape
    p_scrape = sub.add_parser("scrape", help="Download and index a catalog source into SQLite")
    p_scrape.add_argument("source_key", nargs="?", help="Source key from `sources list`")
    p_scrape.add_argument("--all-enabled", action="store_true", help="Scrape all enabled catalog sources")
    p_scrape.add_argument("--force", action="store_true", help="Re-download cached PDFs")
    p_scrape.add_argument("--extract", action="store_true", help="Automatically extract people timelines after scraping")
    p_scrape.add_argument("--ocr", choices=["never", "auto", "always"], default=None)

    # ingest
    p_ingest = sub.add_parser("ingest", help="Import any local PDF, TXT, MD, HTML, or JSON file")
    p_ingest.add_argument("file", type=Path, help="Path to local file")
    p_ingest.add_argument("--key", required=True, help="Unique source key (e.g. utah-stgeorge-1955)")
    p_ingest.add_argument("--title", required=True, help="Human-readable source title")
    p_ingest.add_argument("--place", default="")
    p_ingest.add_argument("--state", default="")
    p_ingest.add_argument("--years", default="")
    p_ingest.add_argument("--url", default="", help="Original archive URL for citations")
    p_ingest.add_argument("--publisher", default="Local ingest")
    p_ingest.add_argument("--directory", action="store_true", help="Parse as residential directory")
    p_ingest.add_argument("--style", default="space", choices=["space", "comma"])
    p_ingest.add_argument("--extract", action="store_true", help="Run person extraction immediately")

    # extract
    p_ext = sub.add_parser("extract", help="Parse directory PDFs into listings and rebuild people timelines")
    p_ext.add_argument("--source", action="append", help="Limit to specific source key(s)")

    # search
    p_search = sub.add_parser("search", help="Full-text search across all indexed archive pages")
    p_search.add_argument("query", help="Search keywords")
    p_search.add_argument("--source", default=None, help="Filter by source key")
    p_search.add_argument("--limit", type=int, default=20)

    # page
    p_page = sub.add_parser("page", help="Read full text and metadata of one page (e.g. loc-flagstaff-1931-1953:646)")
    p_page.add_argument("doc_key")

    # people
    p_people = sub.add_parser("people", help="Search or browse unified people records (timelines + obituaries + conditions)")
    p_people.add_argument("--query", "-q", default="")
    p_people.add_argument("--clue", default="all", choices=["all", "cancer", "strong", "obituary", "matched"])
    p_people.add_argument("--strength", default="all", choices=["all", "strong", "moderate", "weak", "context", "obituary"])
    p_people.add_argument("--state", default="all")
    p_people.add_argument("--place", default="all")
    p_people.add_argument("--sort", default="clues", choices=["clues", "strength", "name", "place", "years", "sources", "editions", "span", "status"])
    p_people.add_argument("--limit", type=int, default=30)

    # person
    p_person = sub.add_parser("person", help="Show one person's unified dossier (timeline, obituary, conditions, survivors)")
    p_person.add_argument("person_key")
    p_person.add_argument("--add-condition", default="", help="Attach a medical condition (e.g. 'Thyroid cancer')")
    p_person.add_argument("--quote", default="", help="Source quote for the attached condition")
    p_person.add_argument("--condition-source", default="manual", help="Source label for the condition")

    # leads
    p_leads = sub.add_parser("leads", help="Create, inspect, and update research leads")
    leads_sub = p_leads.add_subparsers(dest="leads_cmd", required=True)
    p_ll = leads_sub.add_parser("list", help="List leads")
    p_ll.add_argument("--stage", default="all")
    p_ll.add_argument("--query", "-q", default="")
    p_lfp = leads_sub.add_parser("from-person", help="Create a lead with all timeline citations attached")
    p_lfp.add_argument("person_key")
    p_lfp.add_argument("--stage", default="Ready")
    p_lfp.add_argument("--notes", default="")
    p_lfp.add_argument("--push", action="store_true", help="Also push immediately to GoHighLevel")
    p_lfo = leads_sub.add_parser("from-obituary", help="Create a lead from an obituary (+ matched 1950s archive timeline)")
    p_lfo.add_argument("obit_id")
    p_lfo.add_argument("--stage", default="Ready")
    p_lfo.add_argument("--push", action="store_true", help="Also push immediately to GoHighLevel")
    p_lc = leads_sub.add_parser("create", help="Create a custom lead")
    p_lc.add_argument("--contact", required=True)
    p_lc.add_argument("--place-period", default="")
    p_lc.add_argument("--email", default="")
    p_lc.add_argument("--phone", default="")
    p_lc.add_argument("--source", default="")
    p_lc.add_argument("--strength", default="")
    p_lc.add_argument("--stage", default="Ready")
    p_lc.add_argument("--notes", default="")
    p_la = leads_sub.add_parser("attach", help="Attach a citation excerpt to a lead")
    p_la.add_argument("lead_id")
    p_la.add_argument("--excerpt", required=True)
    p_la.add_argument("--doc-key", default="")
    p_la.add_argument("--url", default="")
    p_la.add_argument("--note", default="")
    p_lu = leads_sub.add_parser("update", help="Update lead fields")
    p_lu.add_argument("lead_id")
    p_lu.add_argument("--stage", default=None)
    p_lu.add_argument("--email", default=None)
    p_lu.add_argument("--phone", default=None)
    p_lu.add_argument("--notes", default=None)

    # ghl
    p_ghl = sub.add_parser("ghl", help="GoHighLevel connection test and lead push")
    ghl_sub = p_ghl.add_subparsers(dest="ghl_cmd", required=True)
    ghl_sub.add_parser("test", help="Verify GHL API key and Location ID")
    p_gp = ghl_sub.add_parser("push", help="Push one lead (contact + citation note) to GHL")
    p_gp.add_argument("lead_id")
    ghl_sub.add_parser("push-ready", help="Push all leads in Ready stage to GHL")

    # obits
    p_obits = sub.add_parser("obits", help="Scrape, ingest, and cross-match obituaries for cancer & archive hits")
    ob_sub = p_obits.add_subparsers(dest="ob_cmd", required=True)
    ob_sub.add_parser("sources", help="List built-in regional obituary sources (UT, ID, AZ)")
    p_os = ob_sub.add_parser("scrape", help="Scrape an obituary URL, RSS feed, sitemap.xml, listing page, or source key")
    p_os.add_argument("target", help="URL or source key from `obits sources`")
    p_os.add_argument("--crawl", action="store_true", help="Discover and scrape obituary links on an index page")
    p_os.add_argument("--max", type=int, default=20, help="Max obituaries to fetch (default: 20)")
    p_os.add_argument("--source-name", default="")
    p_os.add_argument("--place", default="")
    p_os.add_argument("--state", default="")
    p_oi = ob_sub.add_parser("ingest", help="Ingest a local obituary text/HTML file (or stdin with -)")
    p_oi.add_argument("file", help="Path to file or '-' for stdin")
    p_oi.add_argument("--name", default="")
    p_oi.add_argument("--url", default="")
    p_oi.add_argument("--source-name", default="Grok Bot")
    p_oi.add_argument("--place", default="")
    p_oi.add_argument("--state", default="")
    p_ol = ob_sub.add_parser("list", help="List and filter scraped obituaries")
    p_ol.add_argument("--query", "-q", default="")
    p_ol.add_argument("--cancer", action="store_true", help="Only obituaries with direct cancer mentions")
    p_ol.add_argument("--matched", action="store_true", help="Only obituaries matching existing 1950s archive people/pages")
    p_ol.add_argument("--priority", default="all", choices=["all", "high", "medium", "low"])
    p_ol.add_argument("--state", default="all")
    p_ol.add_argument("--limit", type=int, default=50)
    p_osh = ob_sub.add_parser("show", help="Show full parsed details for one obituary")
    p_osh.add_argument("obit_id")
    ob_sub.add_parser("rematch", help="Re-run archive cross-matching for all stored obituaries")
    p_omt = ob_sub.add_parser("match-targets", help="Generate obituary search queries for people already in 1950s directories")
    p_omt.add_argument("--strength", default="strong", choices=["all", "strong", "moderate", "weak"])
    p_omt.add_argument("--state", default="all")
    p_omt.add_argument("--limit", type=int, default=30)

    args = parser.parse_args(argv)

    if args.cmd == "serve":
        host = args.host or os.environ.get("HOST") or "127.0.0.1"
        port = args.port or int(os.environ.get("PORT") or "8787")
        web.serve(host=host, port=port, db_path=args.db, password=args.password)
        return

    conn = db.connect(args.db)
    db.sync_catalog(conn)
    try:
        if args.cmd == "stats":
            stats = db.get_stats(conn)
            stats["ghl"] = ghl.status_summary()
            if args.json:
                _print(stats, True)
            else:
                print(
                    f"Sources: {stats['sources_imported']} imported / {stats['sources_catalog']} ready in catalog\n"
                    f"Pages indexed: {stats['pages']:,}\n"
                    f"Directory listings: {stats['listings']:,}\n"
                    f"People timelines: {stats['people']:,} "
                    f"(strong: {stats['strengths']['strong']:,}, moderate: {stats['strengths']['moderate']:,}, "
                    f"weak: {stats['strengths']['weak']:,}, context: {stats['strengths']['context']:,})\n"
                    f"Leads: {stats['leads']} {stats['lead_stages']}\n"
                    f"GHL: {'connected' if stats['ghl']['configured'] else 'not configured (.env)'}"
                )
            return

        if args.cmd == "sources":
            if args.src_cmd == "list":
                sources = db.list_sources(conn)
                if args.json:
                    _print(sources, True)
                else:
                    for s in sources:
                        tag = f"IMPORTED ({s['page_count']}p, {s['listing_count']} listings)" if s["status"] == "imported" else "READY"
                        print(f"[{tag}] {s['key']} — {s['title']} ({s['state'] or '?'} · {s['years']})")
                return
            if args.src_cmd == "add":
                spec = {
                    "key": args.key,
                    "title": args.title,
                    "kind": args.kind,
                    "url": args.url,
                    "item_id": args.item_id,
                    "place": args.place,
                    "state": args.state,
                    "years": args.years,
                    "publisher": args.publisher,
                    "is_directory": args.directory,
                    "directory_style": args.style,
                }
                db.upsert_source(conn, {**spec, "status": "catalog", "spec": spec})
                conn.commit()
                _print({"ok": True, "key": args.key}, args.json)
                return

        if args.cmd == "scrape":
            keys = []
            if args.all_enabled:
                for s in db.list_sources(conn):
                    if (s.get("spec") or {}).get("enabled"):
                        keys.append(s["key"])
            elif args.source_key:
                keys = [args.source_key]
            else:
                raise SystemExit("Provide a source_key or --all-enabled")
            results = []
            for k in keys:
                res = scraper.scrape_source(conn, k, force=args.force, ocr_override=args.ocr)
                results.append(res)
                if args.extract:
                    src = conn.execute("SELECT is_directory FROM sources WHERE key = ?", (k,)).fetchone()
                    if src and src["is_directory"]:
                        res["extract"] = extractor.run_extract(conn, [k])
            _print(results if len(results) > 1 else results[0], args.json)
            return

        if args.cmd == "ingest":
            res = scraper.ingest_local_file(
                conn,
                args.file,
                source_key=args.key,
                title=args.title,
                place=args.place,
                state=args.state,
                years=args.years,
                url=args.url,
                publisher=args.publisher,
                is_directory=args.directory,
                directory_style=args.style,
            )
            if args.extract or args.directory:
                res["extract"] = extractor.run_extract(conn, [args.key])
            _print(res, args.json)
            return

        if args.cmd == "extract":
            res = extractor.run_extract(conn, args.source)
            _print(res, args.json)
            return

        if args.cmd == "search":
            rows = db.search_documents(conn, args.query, source_key=args.source, limit=args.limit)
            if args.json:
                _print(rows, True)
            else:
                for r in rows:
                    print(f"{r['key']} ({r['source_title']} p.{r['page']})\n  {r['snippet']}\n  {r['url']}")
            return

        if args.cmd == "page":
            doc = db.get_document(conn, args.doc_key)
            if not doc:
                raise SystemExit(f"Page not found: {args.doc_key}")
            if args.json:
                _print(doc, True)
            else:
                print(f"{doc['source_title']} — Page {doc['page']} ({doc['url']})\n{'-' * 60}\n{doc['text']}")
            return

        if args.cmd == "people":
            res = db.query_people(
                conn,
                query=args.query,
                strength=args.strength,
                clue=args.clue,
                state=args.state,
                place=args.place,
                sort=args.sort,
                limit=args.limit,
            )
            if args.json:
                _print(res, True)
            else:
                print(f"Showing {len(res['items'])} of {res['total']:,} people:")
                for p in res["items"]:
                    places = ", ".join(p["places"][:2])
                    clues = ", ".join(c["label"] for c in p.get("clues", [])[:2]) or p["strength"]
                    y1 = (p["first_date"][:4] if p["first_date"] else str(p.get("birth_year") or "?"))
                    y2 = (p["last_date"][:4] if p["last_date"] else str(p.get("death_year") or "?"))
                    print(f"  {p['name']:28} | {places}, {p['state']:2} | {y1}–{y2} | {clues} | {p['person_key']}")
            return

        if args.cmd == "person":
            if args.add_condition:
                person = db.add_person_condition(
                    conn, args.person_key, term=args.add_condition, quote=args.quote, source=args.condition_source
                )
            else:
                person = db.get_person(conn, args.person_key)
            if not person:
                raise SystemExit(f"Person not found: {args.person_key}")
            if args.json:
                _print(person, True)
            else:
                print(f"{person['name']} ({', '.join(c['label'] for c in person.get('clues', [])) or person['basis']})")
                print(f"Places: {', '.join(person['places'])}, {person['state']} | Key: {person['person_key']}")
                if person.get("conditions"):
                    print("Conditions:")
                    for c in person["conditions"]:
                        print(f"  * {c['term']} ({c.get('source', '')}): {c.get('quote', '')}")
                if person.get("survivors"):
                    print("Survivors:", " | ".join(person["survivors"]))
                for l in person["listings"]:
                    print(f"  • {l['edition']} (p.{l['page']}) — {l['line']}")
                    if l.get("page_url"):
                        print(f"    {l['page_url']}")
            return

        if args.cmd == "leads":
            if args.leads_cmd == "list":
                _print(db.list_leads(conn, stage=args.stage, query=args.query), args.json)
            elif args.leads_cmd == "from-person":
                lead = db.create_lead_from_person(conn, args.person_key, stage=args.stage, notes=args.notes)
                if args.push:
                    res = ghl.push_lead(conn, lead["id"])
                    _print(res, args.json)
                else:
                    _print(lead, args.json)
            elif args.leads_cmd == "from-obituary":
                lead = obituaries.create_lead_from_obituary(conn, args.obit_id, stage=args.stage)
                if args.push:
                    res = ghl.push_lead(conn, lead["id"])
                    _print(res, args.json)
                else:
                    _print(lead, args.json)
            elif args.leads_cmd == "create":
                lead = db.create_lead(
                    conn,
                    contact=args.contact,
                    place_period=args.place_period,
                    email=args.email,
                    phone=args.phone,
                    source=args.source,
                    strength_basis=args.strength,
                    stage=args.stage,
                    notes=args.notes,
                )
                _print(lead, args.json)
            elif args.leads_cmd == "attach":
                lead = db.attach_evidence(conn, args.lead_id, excerpt=args.excerpt, note=args.note, document_key=args.doc_key, url=args.url)
                _print(lead, args.json)
            elif args.leads_cmd == "update":
                fields = {k: v for k, v in {"stage": args.stage, "email": args.email, "phone": args.phone, "notes": args.notes}.items() if v is not None}
                _print(db.update_lead(conn, args.lead_id, fields), args.json)
            return

        if args.cmd == "ghl":
            if args.ghl_cmd == "test":
                _print(ghl.test_connection(), args.json)
            elif args.ghl_cmd == "push":
                _print(ghl.push_lead(conn, args.lead_id), args.json)
            elif args.ghl_cmd == "push-ready":
                _print(ghl.push_ready_leads(conn), args.json)
            return

        if args.cmd == "obits":
            if args.ob_cmd == "sources":
                srcs = obituaries.load_obit_sources()
                if args.json:
                    _print(srcs, True)
                else:
                    for s in srcs:
                        print(f"[{s['state']}] {s['key']} — {s['name']}\n    {s['url']}")
                return
            if args.ob_cmd == "scrape":
                srcs = {s["key"]: s for s in obituaries.load_obit_sources()}
                if args.target in srcs:
                    s = srcs[args.target]
                    res = obituaries.scrape_obituaries(
                        conn,
                        s["url"],
                        source_name=args.source_name or s["name"],
                        crawl=True if args.crawl or s.get("crawl") else False,
                        max_items=args.max,
                        default_place=args.place or s.get("place", ""),
                        default_state=args.state or s.get("state", ""),
                    )
                else:
                    res = obituaries.scrape_obituaries(
                        conn,
                        args.target,
                        source_name=args.source_name,
                        crawl=args.crawl,
                        max_items=args.max,
                        default_place=args.place,
                        default_state=args.state,
                    )
                if args.json:
                    _print(res, True)
                else:
                    print(f"Scraped {res['scraped']} obituaries (cancer: {res['cancer']}, archive matches: {res['matched']}, errors: {res['errors']})")
                    for item in res["items"][:10]:
                        flags = []
                        if item["cancer_direct"]:
                            flags.append("CANCER")
                        if item["match_count"]:
                            flags.append(f"MATCH({item['match_count']})")
                        print(f"  [{item['priority']:6}] {item['name']} {' '.join(flags)} | {', '.join(item['locations'][:2])} | id={item['id']}")
                return
            if args.ob_cmd == "ingest":
                raw = sys.stdin.read() if args.file == "-" else Path(args.file).read_text(encoding="utf-8", errors="replace")
                name = args.name
                death_date = ""
                if "<html" in raw[:500].lower() or "<body" in raw[:1500].lower():
                    ename, body, death_date = obituaries.extract_obituary_from_html(raw, args.url)
                    name = name or ename
                    raw = body or raw
                saved = obituaries.save_obituary(
                    conn,
                    name=name,
                    full_text=raw,
                    url=args.url,
                    source_name=args.source_name,
                    death_date=death_date,
                    default_place=args.place,
                    default_state=args.state,
                )
                _print(saved, args.json)
                return
            if args.ob_cmd == "list":
                items = obituaries.list_obituaries(
                    conn,
                    query=args.query,
                    cancer_only=args.cancer,
                    matched_only=args.matched,
                    priority=args.priority,
                    state=args.state,
                    limit=args.limit,
                )
                if args.json:
                    _print(items, True)
                else:
                    print(f"Showing {len(items)} obituaries:")
                    for o in items:
                        c = "CANCER" if o["cancer_direct"] else "-"
                        m = f"MATCH({o['match_count']})" if o["match_count"] else "-"
                        print(f"  [{o['priority']:6}] {o['name']:28} | {c:6} | {m:8} | {', '.join(o['locations'][:2])} | {o['id']}")
                return
            if args.ob_cmd == "show":
                obit = obituaries.get_obituary(conn, args.obit_id)
                if not obit:
                    raise SystemExit(f"Obituary not found: {args.obit_id}")
                _print(obit, args.json)
                return
            if args.ob_cmd == "rematch":
                _print(obituaries.rematch_all(conn), args.json)
                return
            if args.ob_cmd == "match-targets":
                _print(obituaries.generate_match_targets(conn, strength=args.strength, state=args.state, limit=args.limit), args.json)
                return
    finally:
        conn.close()


if __name__ == "__main__":
    main()
