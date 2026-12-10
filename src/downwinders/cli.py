"""Unified CLI for Grok Bot and local research workflows."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from . import db, extractor, ghl, scraper, web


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
    p_people = sub.add_parser("people", help="Search or browse grouped residence timelines")
    p_people.add_argument("--query", "-q", default="")
    p_people.add_argument("--strength", default="all", choices=["all", "strong", "moderate", "weak", "context"])
    p_people.add_argument("--state", default="all")
    p_people.add_argument("--place", default="all")
    p_people.add_argument("--sort", default="strength", choices=["strength", "name", "place", "years", "editions", "span"])
    p_people.add_argument("--limit", type=int, default=30)

    # person
    p_person = sub.add_parser("person", help="Show one person's full cited residence timeline")
    p_person.add_argument("person_key")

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
                    places = ", ".join(p["places"])
                    print(
                        f"  [{p['strength']:8}] {p['name']:28} | {places}, {p['state']} | "
                        f"{p['first_date'][:4]}–{p['last_date'][:4]} ({p['covered_editions']} cov) | {p['person_key']}"
                    )
            return

        if args.cmd == "person":
            person = db.get_person(conn, args.person_key)
            if not person:
                raise SystemExit(f"Person not found: {args.person_key}")
            if args.json:
                _print(person, True)
            else:
                print(f"{person['name']} ({person['strength']} — {person['basis']})")
                print(f"Places: {', '.join(person['places'])}, {person['state']} | Key: {person['person_key']}")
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
    finally:
        conn.close()


if __name__ == "__main__":
    main()
