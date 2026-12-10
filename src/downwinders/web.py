"""Local HTTP dashboard server and JSON API for Downwinders Toolkit."""

from __future__ import annotations

import base64
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import urllib.parse

from . import db, extractor, ghl, obituaries, scraper

UI_HTML = Path(__file__).resolve().parent / "ui.html"


def _auth_credentials(password_override: str | None = None) -> tuple[str, str] | None:
    env = db.load_env()
    password = (password_override if password_override is not None else env.get("DASHBOARD_PASSWORD", "")).strip()
    if not password:
        return None
    return (env.get("DASHBOARD_USERNAME", "admin").strip() or "admin"), password


def _spawn_db_job(db_path: Path | None, fn) -> None:
    def runner():
        conn = db.connect(db_path)
        try:
            fn(conn)
        except Exception:
            pass
        finally:
            conn.close()

    threading.Thread(target=runner, daemon=True).start()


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
                    user, _, pwd = base64.b64decode(header[6:].strip()).decode("utf-8", errors="replace").partition(":")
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

        def do_HEAD(self) -> None:
            if not self._check_auth():
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()

        def do_GET(self) -> None:
            if not self._check_auth():
                return
            parsed = urllib.parse.urlparse(self.path)
            path, qs = parsed.path, urllib.parse.parse_qs(parsed.query)
            q1 = lambda k, d="": (qs.get(k) or [d])[0]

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
                    self._send_json({**db.get_stats(conn), "ghl": ghl.status_summary(), "jobs": db.list_jobs(conn, limit=12)})
                elif path == "/api/sources":
                    self._send_json({"sources": db.list_sources(conn), "obit_sources": obituaries.load_obit_sources()})
                elif path == "/api/jobs":
                    self._send_json({"jobs": db.list_jobs(conn, limit=30)})
                elif path == "/api/people":
                    self._send_json(db.query_people(
                        conn, query=q1("q"), strength=q1("strength", "all"), clue=q1("clue", "all"),
                        state=q1("state", "all"), place=q1("place", "all"),
                        sort=q1("sort", "clues"), order=q1("order", "desc"),
                        limit=min(250, max(1, int(q1("limit", "100")))), offset=max(0, int(q1("offset", "0"))),
                    ))
                elif path.startswith("/api/person/"):
                    person = db.get_person(conn, urllib.parse.unquote(path[len("/api/person/"):]))
                    self._send_json(person or {"error": "Not found"}, 200 if person else 404)
                elif path == "/api/search":
                    self._send_json({"results": db.search_documents(conn, q1("q"), source_key=q1("source") or None, limit=min(50, max(1, int(q1("limit", "25")))))})
                elif path.startswith("/api/page/"):
                    doc = db.get_document(conn, urllib.parse.unquote(path[len("/api/page/"):]))
                    self._send_json(doc or {"error": "Not found"}, 200 if doc else 404)
                elif path == "/api/leads":
                    self._send_json({"leads": db.list_leads(conn, stage=q1("stage", "all"), query=q1("q")), "ghl": ghl.status_summary()})
                else:
                    self._send_json({"error": "Not found"}, 404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, 500)
            finally:
                conn.close()

        def do_POST(self) -> None:
            if not self._check_auth():
                return
            path = urllib.parse.urlparse(self.path).path
            conn = db.connect(db_path)
            try:
                body = self._read_json()

                if path == "/api/sources/add":
                    key, title = (body.get("key") or "").strip(), (body.get("title") or "").strip()
                    if not key or not title:
                        return self._send_json({"error": "key and title are required"}, 400)
                    spec = {k: body.get(k, d) for k, d in (("kind", "pdf_url"), ("publisher", ""), ("place", ""), ("state", ""), ("years", ""), ("url", ""), ("item_id", ""), ("directory_style", "space"), ("ocr", "never"))}
                    spec.update({"key": key, "title": title, "is_directory": bool(body.get("is_directory"))})
                    db.upsert_source(conn, {**spec, "coverage": " · ".join(x for x in (spec["years"], f"{spec['place']}, {spec['state']}".strip(", ")) if x), "status": "catalog", "spec": spec})
                    conn.commit()
                    self._send_json({"ok": True, "key": key})

                elif path == "/api/scrape":
                    sk = (body.get("source_key") or "").strip()
                    if not sk:
                        return self._send_json({"error": "source_key required"}, 400)
                    auto_extract = bool(body.get("extract", True))

                    def job(c):
                        scraper.scrape_source(c, sk)
                        row = c.execute("SELECT is_directory FROM sources WHERE key = ?", (sk,)).fetchone()
                        if auto_extract and row and row["is_directory"]:
                            extractor.run_extract(c, [sk])

                    _spawn_db_job(db_path, job)
                    self._send_json({"ok": True, "started": sk})

                elif path == "/api/extract":
                    sk = (body.get("source_key") or "").strip() or None
                    _spawn_db_job(db_path, lambda c: extractor.run_extract(c, [sk] if sk else None))
                    self._send_json({"ok": True, "started": sk or "all"})

                elif path == "/api/obits/scrape":
                    target = (body.get("target") or "").strip()
                    if not target:
                        return self._send_json({"error": "target required"}, 400)
                    _spawn_db_job(db_path, lambda c: obituaries.scrape(
                        c, target, source_name=body.get("source_name", ""), crawl=bool(body.get("crawl", True)),
                        max_items=min(100, max(1, int(body.get("max", 20)))),
                        default_place=body.get("place", ""), default_state=body.get("state", ""),
                    ))
                    self._send_json({"ok": True, "started": target})

                elif path == "/api/obits/ingest":
                    text = (body.get("text") or "").strip()
                    if not text:
                        return self._send_json({"error": "text is required"}, 400)
                    saved = obituaries.save_obituary(
                        conn, name=(body.get("name") or "").strip(), full_text=text, url=(body.get("url") or "").strip(),
                        source_name=(body.get("source_name") or "Pasted in Dashboard").strip(),
                        default_place=(body.get("place") or "").strip(), default_state=(body.get("state") or "").strip(),
                    )
                    self._send_json({"ok": True, "item": saved})

                elif path == "/api/obits/rematch":
                    self._send_json(obituaries.rematch_all(conn))

                elif path == "/api/person/condition":
                    pkey, term = (body.get("person_key") or "").strip(), (body.get("term") or "").strip()
                    if not pkey or not term:
                        return self._send_json({"error": "person_key and term required"}, 400)
                    self._send_json({"ok": True, "person": db.add_person_condition(conn, pkey, term, body.get("quote", ""), body.get("source", "manual"))})

                elif path == "/api/leads/from-person":
                    lead = db.create_lead_from_person(conn, (body.get("person_key") or "").strip(), stage=(body.get("stage") or "Ready").strip(), notes=body.get("notes", ""))
                    if body.get("push_ghl"):
                        res = ghl.push_lead(conn, lead["id"])
                        return self._send_json({"ok": True, "lead": res["lead"], "pushed": True})
                    self._send_json({"ok": True, "lead": lead})

                elif path == "/api/leads/create":
                    contact = (body.get("contact") or "").strip()
                    if not contact:
                        return self._send_json({"error": "contact required"}, 400)
                    lead = db.create_lead(conn, contact=contact, **{k: body.get(k, "") for k in ("place_period", "email", "phone", "source", "strength_basis", "notes")}, stage=body.get("stage", "Unreviewed"))
                    self._send_json({"ok": True, "lead": lead})

                elif path.startswith("/api/leads/") and path.endswith("/update"):
                    lead = db.update_lead(conn, path[len("/api/leads/"):-len("/update")], body)
                    self._send_json({"ok": True, "lead": lead} if lead else {"error": "Not found"}, 200 if lead else 404)

                elif path == "/api/ghl/test":
                    self._send_json(ghl.test_connection())
                elif path == "/api/ghl/push":
                    lid = (body.get("lead_id") or "").strip()
                    if not lid:
                        return self._send_json({"error": "lead_id required"}, 400)
                    self._send_json(ghl.push_lead(conn, lid))
                elif path == "/api/ghl/push-ready":
                    self._send_json(ghl.push_ready_leads(conn))
                else:
                    self._send_json({"error": "Not found"}, 404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, 500)
            finally:
                conn.close()

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8787, db_path: Path | None = None, password: str | None = None) -> None:
    conn = db.connect(db_path)
    db.sync_catalog(conn)
    conn.close()
    auth = _auth_credentials(password)
    server = ThreadingHTTPServer((host, port), make_handler(db_path, auth=auth))
    note = f" (Basic Auth enabled for '{auth[0]}')" if auth else " (no auth — set DASHBOARD_PASSWORD in .env to protect)"
    print(f"Downwinders dashboard running at http://{host}:{port}{note}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.", flush=True)
    finally:
        server.server_close()
