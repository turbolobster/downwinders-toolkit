"""Fetch, extract text/OCR, and ingest historical archives into SQLite."""

from __future__ import annotations

import hashlib
import html as html_lib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import pymupdf

from . import db

CACHE_DIR = db.ROOT / ".data" / "sources"
USER_AGENT = "Mozilla/5.0 (compatible; DownwindersResearch/1.0)"
MIN_EMBEDDED_CHARS = 35


def sanitize_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "document.pdf"


class Fetcher:
    """Rate-limited HTTP downloader with retry/backoff and local caching."""

    def __init__(self, delay_seconds: float = 0.8, timeout: int = 120):
        self.delay_seconds = max(0.2, delay_seconds)
        self.timeout = timeout
        self._last_request: dict[str, float] = {}

    def _open_with_retry(self, url: str, retries: int = 3):
        host = urllib.parse.urlparse(url).netloc
        last_err: Exception | None = None
        for attempt in range(retries):
            prev = self._last_request.get(host)
            if prev is not None and (gap := time.monotonic() - prev) < self.delay_seconds:
                time.sleep(self.delay_seconds - gap)
            self._last_request[host] = time.monotonic()
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                return urllib.request.urlopen(req, timeout=self.timeout)
            except urllib.error.HTTPError as err:
                if err.code in (401, 403, 404, 410):
                    raise RuntimeError(f"HTTP {err.code} fetching {url}") from err
                last_err = err
            except Exception as err:
                last_err = err
            time.sleep(min(20.0, (2**attempt) * 1.5))
        raise RuntimeError(f"Failed fetching {url}: {last_err}")

    def get_bytes(self, url: str) -> bytes:
        with self._open_with_retry(url) as resp:
            return resp.read()

    def download(self, url: str, target: Path, force: bool = False) -> Path:
        if target.exists() and target.stat().st_size > 0 and not force:
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".part")
        try:
            with self._open_with_retry(url) as resp, tmp.open("wb") as out:
                while chunk := resp.read(256 * 1024):
                    out.write(chunk)
            tmp.replace(target)
            return target
        except Exception:
            tmp.unlink(missing_ok=True)
            raise


def ocr_page_tesseract(page: pymupdf.Page) -> str:
    if not shutil.which("tesseract"):
        return ""
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        img = Path(f.name)
    try:
        page.get_pixmap(dpi=220).save(str(img))
        res = subprocess.run(["tesseract", str(img), "stdout", "--psm", "6"], capture_output=True, text=True, timeout=60)
        return res.stdout.strip() if res.returncode == 0 else ""
    finally:
        img.unlink(missing_ok=True)


def extract_pdf_pages(
    pdf_path: Path, source_key: str, title: str, base_url: str,
    label: str = "", ocr_mode: str = "never", page_offset: int = 0,
) -> list[dict]:
    pages: list[dict] = []
    with pymupdf.open(str(pdf_path)) as doc:
        for idx in range(doc.page_count):
            pdf_page = idx + 1
            page_num = page_offset + pdf_page
            page = doc[idx]
            text = (page.get_text("text") or "").strip()
            method = "embedded"
            if len(text) < MIN_EMBEDDED_CHARS and ocr_mode in ("auto", "always"):
                if len(ocr_text := ocr_page_tesseract(page)) > len(text):
                    text, method = ocr_text, "tesseract"
            if not text:
                continue
            pages.append({
                "key": f"{source_key}:{page_num}", "page": page_num,
                "title": f"{title} · {label}" if label else title,
                "url": f"{base_url}#page={pdf_page}" if base_url else "",
                "text": text, "checksum": hashlib.sha256(text.encode("utf-8")).hexdigest(), "ocr_method": method,
            })
    return pages


def resolve_items(spec: dict, fetcher: Fetcher) -> tuple[str, list[dict]]:
    kind = spec.get("kind", "pdf_url")
    if kind == "loc_telephone":
        iid = spec["item_id"]
        pdf_url = f"https://tile.loc.gov/storage-services/public/gdcmassbookdig/{iid}/{iid}.pdf"
        return spec.get("url") or pdf_url, [{"label": "", "url": pdf_url, "filename": f"{iid}.pdf"}]

    if kind == "pdf_url":
        url = spec["url"]
        fname = spec.get("filename") or sanitize_filename(Path(urllib.parse.urlparse(url).path).name or f"{spec['key']}.pdf")
        return url, [{"label": spec.get("label", ""), "url": url, "filename": fname if fname.lower().endswith(".pdf") else fname + ".pdf"}]

    if kind == "internet_archive":
        item_ids = spec.get("item_ids") or [spec["item_id"]]
        prefer = spec.get("prefer_pdf_suffix")
        items = []
        for iid in item_ids:
            meta = json.loads(fetcher.get_bytes(f"https://archive.org/metadata/{urllib.parse.quote(iid)}").decode("utf-8"))
            pdfs = [f for f in meta.get("files", []) if f.get("name", "").lower().endswith(".pdf")]
            if not pdfs:
                raise RuntimeError(f"No PDF found in Internet Archive item {iid}")
            chosen = (next((f for f in pdfs if prefer and f["name"].endswith(prefer)), None)
                      or next((f for f in pdfs if not f["name"].endswith("_bw.pdf")), pdfs[0]))
            items.append({
                "label": str(meta.get("metadata", {}).get("title") or iid) if len(item_ids) > 1 else "",
                "url": f"https://archive.org/download/{urllib.parse.quote(iid)}/{urllib.parse.quote(chosen['name'])}",
                "filename": sanitize_filename(f"{iid}.pdf"),
            })
        return spec.get("url") or f"https://archive.org/details/{item_ids[0]}", items

    if kind == "bepress_collection":
        base = spec["collection_url"].rstrip("/")
        items = []
        for iid in [str(i) for i in spec.get("item_ids", [])]:
            html_str = fetcher.get_bytes(f"{base}/{iid}").decode("utf-8", errors="replace")
            if pdf_m := re.search(r'<meta\s+name="bepress_citation_pdf_url"\s+content="([^"]+)"', html_str):
                title_m = re.search(r'<meta\s+name="bepress_citation_title"\s+content="([^"]+)"', html_str)
                items.append({
                    "label": html_lib.unescape(title_m.group(1)) if title_m else f"Issue {iid}",
                    "url": html_lib.unescape(pdf_m.group(1)), "filename": sanitize_filename(f"issue-{iid}.pdf"),
                })
        return base, items

    raise ValueError(f"Unsupported source kind: {kind}")


def scrape_source(conn: sqlite3.Connection, source_key: str, force: bool = False, ocr_override: str | None = None) -> dict:
    row = conn.execute("SELECT * FROM sources WHERE key = ?", (source_key,)).fetchone()
    if not row:
        raise ValueError(f"Unknown source key: {source_key}")
    spec = json.loads(row["spec_json"]) if row["spec_json"] else dict(row)
    job_id = db.start_job(conn, "scrape", source_key, f"Scraping {row['title']}")
    try:
        fetcher = Fetcher()
        source_url, items = resolve_items(spec, fetcher)
        raw_dir = CACHE_DIR / source_key / "raw"
        all_pages, local_pdf, offset = [], None, 0
        ocr_mode = ocr_override or spec.get("ocr", "never")
        for item in items:
            target = raw_dir / item["filename"]
            print(f"[scrape] {source_key}: {item['url']} -> {target.name}", file=sys.stderr, flush=True)
            fetcher.download(item["url"], target, force=force)
            local_pdf = local_pdf or str(target)
            pages = extract_pdf_pages(target, source_key, row["title"], item["url"], item.get("label", ""), ocr_mode, offset)
            offset += len(pages) if len(items) > 1 else 0
            all_pages.extend(pages)
        db.upsert_source(conn, {"key": source_key, "url": source_url, "local_pdf": local_pdf, "status": "imported"})
        stats = {**db.upsert_pages(conn, source_key, all_pages), "source_key": source_key, "local_pdf": local_pdf}
        db.finish_job(conn, job_id, "done", f"Imported {stats['total_pages']} pages", stats)
        return stats
    except Exception as exc:
        db.finish_job(conn, job_id, "error", str(exc))
        raise


def ingest_local_file(
    conn: sqlite3.Connection, file_path: Path, source_key: str, title: str,
    place: str = "", state: str = "", years: str = "", url: str = "",
    publisher: str = "Local ingest", is_directory: bool = False, directory_style: str = "space", ocr_mode: str = "auto",
) -> dict:
    path = file_path.resolve()
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")
    job_id = db.start_job(conn, "ingest", source_key, f"Ingesting {path.name}")
    try:
        suffix = path.suffix.lower()
        local_pdf = str(path) if suffix == ".pdf" else None
        if suffix == ".pdf":
            pages = extract_pdf_pages(path, source_key, title, url, ocr_mode=ocr_mode)
        elif suffix == ".json":
            raw = json.loads(path.read_text(encoding="utf-8"))
            items = raw if isinstance(raw, list) else raw.get("pages", [])
            pages = [
                {"key": f"{source_key}:{int(e.get('page') or i)}", "page": int(e.get("page") or i),
                 "title": e.get("title") or title, "url": e.get("url") or (f"{url}#page={int(e.get('page') or i)}" if url else ""),
                 "text": txt, "ocr_method": e.get("ocr_method") or "imported-json"}
                for i, e in enumerate(items, start=1) if (txt := (e.get("text") or "").strip())
            ]
        else:
            raw_text = path.read_text(encoding="utf-8", errors="replace")
            if suffix in (".html", ".htm"):
                raw_text = html_lib.unescape(re.sub(r"<[^>]+>", "\n", re.sub(r"<(script|style)[\s\S]*?</\1>", " ", raw_text, flags=re.I)))
            pages = [
                {"key": f"{source_key}:{i}", "page": i, "title": title, "url": url, "text": chunk, "ocr_method": "text"}
                for i, chunk in enumerate((raw_text[j : j + 4000].strip() for j in range(0, len(raw_text), 4000)), start=1) if chunk
            ]

        db.upsert_source(conn, {
            "key": source_key, "title": title, "publisher": publisher, "url": url, "kind": "local_file",
            "place": place, "state": state, "years": years,
            "coverage": " · ".join(x for x in (years, f"{place}, {state}".strip(", ")) if x),
            "description": f"Ingested from {path.name}", "access": f"Local file ({path.name})",
            "is_directory": is_directory, "directory_style": directory_style, "local_pdf": local_pdf, "status": "imported",
        })
        stats = {**db.upsert_pages(conn, source_key, pages), "source_key": source_key}
        db.finish_job(conn, job_id, "done", f"Ingested {stats['total_pages']} pages", stats)
        return stats
    except Exception as exc:
        db.finish_job(conn, job_id, "error", str(exc))
        raise
