"""Local HTTP dashboard server and JSON API for Downwinders Toolkit."""

from __future__ import annotations

import base64
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading
import urllib.parse

from . import db, extractor, ghl, obituaries, scraper

UI_HTML = Path(__file__).resolve().parent / "ui.html"


def _auth_credentials(password_override: str | None = None) -> tuple[str, str] | None:
    env = ghl.load_env()
    password = (
        password_override
        if password_override is not None
        else os.environ.get("DASHBOARD_PASSWORD", env.get("DASHBOARD_PASSWORD", ""))
    ).strip()
    if not password:
        return None
    username = (
        os.environ.get("DASHBOARD_USERNAME", env.get("DASHBOARD_USERNAME", "admin")) or "admin"
    ).strip()
    return username, password


def _run_bg(fn, *args, **kwargs):
    t = threading.Thread(target=fn, args=args, kwargs=kwargs, daemon=True)
    t.start()


def _bg_scrape(db_path: Path | None, source_key: str, auto_extract: bool):
    conn = db.connect(db_path)
    try:
        scraper.scrape_source(conn, source_key)
        src = conn.execute("SELECT is_directory FROM sources WHERE key = ?", (source_key,)).fetchone()
        if auto_extract and src and src["is_directory"]:
            extractor.run_extract(conn, [source_key])
    except Exception:
        pass
    finally:
        conn.close()


def _bg_extract(db_path: Path | None, source_key: str | None):
    conn = db.connect(db_path)
    try:
        extractor.run_extract(conn, [source_key] if source_key else None)
    except Exception:
        pass
    finally:
        conn.close()


def _bg_obits_scrape(db_path: Path | None, target: str, crawl: bool, max_items: int, source_name: str, place: str, state: str):
    conn = db.connect(db_path)
    try:
        srcs = {s["key"]: s for s in obituaries.load_obit_sources()}
        if target in srcs:
            s = srcs[target]
            obituaries.scrape_obituaries(
                conn,
                s["url"],
                source_name=source_name or s["name"],
                crawl=True if crawl or s.get("crawl") else False,
                max_items=max_items,
                default_place=place or s.get("place", ""),
                default_state=state or s.get("state", ""),
            )
        else:
            obituaries.scrape_obituaries(
                conn,
                target,
                source_name=source_name,
                crawl=crawl,
                max_items=max_items,
                default_place=place,
                default_state=state,
            )
    except Exception:
        pass
    finally:
        conn.close()


def make_handler(db_path: Path | None, auth: tuple[str, str] | None = None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            pass

        def _check_auth(self) -> bool:
            if not auth:
                return True
            header = self.headers.get("Authorization", "")
            if header.startswith("Basic "):
                try:
                    decoded = base64.b64decode(header[6:].strip()).decode("utf-8", errors="replace")
                    user, _, pwd = decoded.partition(":")
                    if hmac.compare_digest(user, auth[0]) and hmac.compare_digest(pwd, auth[1]):
                        return True
                except Exception:
                    pass
            body = b"Authentication required.\n"
            self.send_response(HTTPStatus.UNAUTHORIZED)
            self.send_header("WWW-Authenticate", 'Basic realm="Downwinders Research Toolkit", charset="UTF-8"')
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return False

        def do_HEAD(self) -> None:
            if not self._check_auth():
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()

        def _send_json(self, data: object, status: int = 200) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

        def do_GET(self) -> None:
            if not self._check_auth():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            q1 = lambda name, default="": (qs.get(name) or [default])[0]

            if path in ("/", "/index.html"):
                html = UI_HTML.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            conn = db.connect(db_path)
            try:
                if path == "/api/stats":
                    stats = db.get_stats(conn)
                    stats["ghl"] = ghl.status_summary()
                    stats["jobs"] = db.list_jobs(conn, limit=12)
                    self._send_json(stats)
                    return

                if path == "/api/sources":
                    self._send_json({"sources": db.list_sources(conn)})
                    return

                if path == "/api/jobs":
                    self._send_json({"jobs": db.list_jobs(conn, limit=30)})
                    return

                if path == "/api/people":
                    res = db.query_people(
                        conn,
                        query=q1("q"),
                        strength=q1("strength", "all"),
                        clue=q1("clue", "all"),
                        state=q1("state", "all"),
                        place=q1("place", "all"),
                        sort=q1("sort", "clues"),
                        order=q1("order", "desc"),
                        limit=min(250, max(1, int(q1("limit", "100")))),
                        offset=max(0, int(q1("offset", "0"))),
                    )
                    self._send_json(res)
                    return

                if path.startswith("/api/person/"):
                    pkey = urllib.parse.unquote(path[len("/api/person/") :])
                    person = db.get_person(conn, pkey)
                    if not person:
                        self._send_json({"error": "Not found"}, 404)
                        return
                    self._send_json(person)
                    return

                if path == "/api/search":
                    q = q1("q")
                    src = q1("source") or None
                    limit = min(50, max(1, int(q1("limit", "25"))))
                    self._send_json({"results": db.search_documents(conn, q, source_key=src, limit=limit)})
                    return

                if path.startswith("/api/page/"):
                    dkey = urllib.parse.unquote(path[len("/api/page/") :])
                    doc = db.get_document(conn, dkey)
                    if not doc:
                        self._send_json({"error": "Not found"}, 404)
                        return
                    self._send_json(doc)
                    return

                if path == "/api/leads":
                    self._send_json(
                        {
                            "leads": db.list_leads(conn, stage=q1("stage", "all"), query=q1("q")),
                            "ghl": ghl.status_summary(),
                        }
                    )
                    return

                if path == "/api/obits":
                    self._send_json(
                        {
                            "items": obituaries.list_obituaries(
                                conn,
                                query=q1("q"),
                                cancer_only=q1("cancer") == "1",
                                matched_only=q1("matched") == "1",
                                priority=q1("priority", "all"),
                                state=q1("state", "all"),
                                limit=min(200, max(1, int(q1("limit", "100")))),
                            ),
                            "sources": obituaries.load_obit_sources(),
                        }
                    )
                    return

                if path.startswith("/api/obits/"):
                    oid = urllib.parse.unquote(path[len("/api/obits/") :])
                    ob = obituaries.get_obituary(conn, oid)
                    if not ob:
                        self._send_json({"error": "Not found"}, 404)
                        return
                    self._send_json(ob)
                    return

                self._send_json({"error": "Not found"}, 404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, 500)
            finally:
                conn.close()

        def do_POST(self) -> None:
            if not self._check_auth():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            conn = db.connect(db_path)
            try:
                body = self._read_json()

                if path == "/api/sources/add":
                    key = (body.get("key") or "").strip()
                    title = (body.get("title") or "").strip()
                    kind = (body.get("kind") or "pdf_url").strip()
                    if not key or not title:
                        self._send_json({"error": "key and title are required"}, 400)
                        return
                    spec = {
                        "key": key,
                        "title": title,
                        "kind": kind,
                        "publisher": body.get("publisher", ""),
                        "place": body.get("place", ""),
                        "state": body.get("state", ""),
                        "years": body.get("years", ""),
                        "url": body.get("url", ""),
                        "item_id": body.get("item_id", ""),
                        "is_directory": bool(body.get("is_directory")),
                        "directory_style": body.get("directory_style", "space"),
                        "ocr": body.get("ocr", "never"),
                    }
                    db.upsert_source(
                        conn,
                        {
                            **spec,
                            "coverage": " · ".join(x for x in (spec["years"], f"{spec['place']}, {spec['state']}".strip(", ")) if x),
                            "status": "catalog",
                            "spec": spec,
                        },
                    )
                    conn.commit()
                    self._send_json({"ok": True, "key": key})
                    return

                if path == "/api/scrape":
                    source_key = (body.get("source_key") or "").strip()
                    if not source_key:
                        self._send_json({"error": "source_key required"}, 400)
                        return
                    auto_extract = bool(body.get("extract", True))
                    _run_bg(_bg_scrape, db_path, source_key, auto_extract)
                    self._send_json({"ok": True, "started": source_key})
                    return

                if path == "/api/extract":
                    source_key = (body.get("source_key") or "").strip() or None
                    _run_bg(_bg_extract, db_path, source_key)
                    self._send_json({"ok": True, "started": source_key or "all"})
                    return

                if path == "/api/leads/from-person":
                    pkey = (body.get("person_key") or "").strip()
                    stage = (body.get("stage") or "Ready").strip()
                    lead = db.create_lead_from_person(conn, pkey, stage=stage, notes=body.get("notes", ""))
                    if body.get("push_ghl"):
                        res = ghl.push_lead(conn, lead["id"])
                        self._send_json({"ok": True, "lead": res["lead"], "pushed": True})
                        return
                    self._send_json({"ok": True, "lead": lead})
                    return

                if path == "/api/leads/from-obituary":
                    oid = (body.get("obit_id") or "").strip()
                    stage = (body.get("stage") or "Ready").strip()
                    lead = obituaries.create_lead_from_obituary(conn, oid, stage=stage)
                    if body.get("push_ghl"):
                        res = ghl.push_lead(conn, lead["id"])
                        self._send_json({"ok": True, "lead": res["lead"], "pushed": True})
                        return
                    self._send_json({"ok": True, "lead": lead})
                    return

                if path == "/api/obits/scrape":
                    target = (body.get("target") or "").strip()
                    if not target:
                        self._send_json({"error": "target URL or source key required"}, 400)
                        return
                    _run_bg(
                        _bg_obits_scrape,
                        db_path,
                        target,
                        bool(body.get("crawl", True)),
                        min(100, max(1, int(body.get("max", 20)))),
                        body.get("source_name", ""),
                        body.get("place", ""),
                        body.get("state", ""),
                    )
                    self._send_json({"ok": True, "started": target})
                    return

                if path == "/api/obits/ingest":
                    text = (body.get("text") or "").strip()
                    if not text:
                        self._send_json({"error": "text is required"}, 400)
                        return
                    saved = obituaries.save_obituary(
                        conn,
                        name=(body.get("name") or "").strip(),
                        full_text=text,
                        url=(body.get("url") or "").strip(),
                        source_name=(body.get("source_name") or "Pasted in Dashboard").strip(),
                        default_place=(body.get("place") or "").strip(),
                        default_state=(body.get("state") or "").strip(),
                    )
                    self._send_json({"ok": True, "item": saved})
                    return

                if path == "/api/obits/rematch":
                    self._send_json(obituaries.rematch_all(conn))
                    return

                if path == "/api/person/condition":
                    pkey = (body.get("person_key") or "").strip()
                    term = (body.get("term") or "").strip()
                    if not pkey or not term:
                        self._send_json({"error": "person_key and term required"}, 400)
                        return
                    person = db.add_person_condition(
                        conn,
                        person_key=pkey,
                        term=term,
                        quote=body.get("quote", ""),
                        source=body.get("source", "manual"),
                    )
                    self._send_json({"ok": True, "person": person})
                    return

                if path == "/api/leads/create":
                    contact = (body.get("contact") or "").strip()
                    if not contact:
                        self._send_json({"error": "contact required"}, 400)
                        return
                    lead = db.create_lead(
                        conn,
                        contact=contact,
                        place_period=body.get("place_period", ""),
                        email=body.get("email", ""),
                        phone=body.get("phone", ""),
                        source=body.get("source", ""),
                        strength_basis=body.get("strength_basis", ""),
                        stage=body.get("stage", "Unreviewed"),
                        notes=body.get("notes", ""),
                    )
                    self._send_json({"ok": True, "lead": lead})
                    return

                if path.startswith("/api/leads/") and path.endswith("/update"):
                    lead_id = path[len("/api/leads/") : -len("/update")]
                    lead = db.update_lead(conn, lead_id, body)
                    if not lead:
                        self._send_json({"error": "Not found"}, 404)
                        return
                    self._send_json({"ok": True, "lead": lead})
                    return

                if path == "/api/ghl/test":
                    self._send_json(ghl.test_connection())
                    return

                if path == "/api/ghl/push":
                    lead_id = (body.get("lead_id") or "").strip()
                    if not lead_id:
                        self._send_json({"error": "lead_id required"}, 400)
                        return
                    res = ghl.push_lead(conn, lead_id)
                    self._send_json(res)
                    return

                if path == "/api/ghl/push-ready":
                    self._send_json(ghl.push_ready_leads(conn))
                    return

                self._send_json({"error": "Not found"}, 404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, 500)
            finally:
                conn.close()

    return Handler


def serve(
    host: str = "127.0.0.1",
    port: int = 8787,
    db_path: Path | None = None,
    password: str | None = None,
) -> None:
    conn = db.connect(db_path)
    db.sync_catalog(conn)
    conn.close()
    auth = _auth_credentials(password)
    server = ThreadingHTTPServer((host, port), make_handler(db_path, auth=auth))
    auth_note = f" (Basic Auth enabled for user '{auth[0]}')" if auth else " (no auth — set DASHBOARD_PASSWORD in .env to protect)"
    print(f"Downwinders dashboard running at http://{host}:{port}{auth_note}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.", flush=True)
    finally:
        server.server_close()
