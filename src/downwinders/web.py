"""Local HTTP dashboard server and JSON API for Downwinders Toolkit."""

from __future__ import annotations

import base64
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import urllib.parse

from . import db, ghl, obituaries

UI_HTML = Path(__file__).resolve().parent / "ui.html"


def _auth_credentials(password_override: str | None = None) -> tuple[str, str] | None:
    env = db.load_env()
    password = (password_override if password_override is not None else env.get("DASHBOARD_PASSWORD", "")).strip()
    if not password:
        return None
    return (env.get("DASHBOARD_USERNAME", "admin").strip() or "admin"), password


REVIEW_DECISIONS = {"approve": "Ready", "reject": "Archived", "reset": "Unreviewed"}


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
            # The dashboard is read-only except for the human review step. Everything
            # else (scraping, ingesting, conditions, creating and pushing leads) is done
            # by Grok Bot through the CLI so there is one auditable path for changes.
            if not self._check_auth():
                return
            path = urllib.parse.urlparse(self.path).path
            if not (path.startswith("/api/leads/") and path.endswith("/review")):
                return self._send_json({"error": "Not found"}, 404)
            conn = db.connect(db_path)
            try:
                stage = REVIEW_DECISIONS.get((self._read_json().get("decision") or "").strip())
                if not stage:
                    return self._send_json({"error": f"decision must be one of: {', '.join(REVIEW_DECISIONS)}"}, 400)
                lead_id = path[len("/api/leads/"):-len("/review")]
                lead = db.get_lead(conn, lead_id)
                if not lead:
                    return self._send_json({"error": "Not found"}, 404)
                if lead["stage"] == "Sent to GHL":
                    return self._send_json({"error": "This lead is already in GoHighLevel. Change it there."}, 409)
                self._send_json({"ok": True, "lead": db.update_lead(conn, lead_id, {"stage": stage})})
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
