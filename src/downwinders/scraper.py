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
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return cleaned or "document.pdf"


class Fetcher:
    """Rate-limited HTTP downloader with retry/backoff and local file caching."""

    def __init__(self, delay_seconds: float = 0.8, timeout: int = 120):
        self.delay_seconds = max(0.2, delay_seconds)
        self.timeout = timeout
        self._last_request: dict[str, float] = {}

    def _wait(self, host: str) -> None:
        prev = self._last_request.get(host)
        if prev is not None:
            gap = time.monotonic() - prev
            if gap < self.delay_seconds:
                time.sleep(self.delay_seconds - gap)
        self._last_request[host] = time.monotonic()

    def get_bytes(self, url: str, retries: int = 3) -> tuple[bytes, str]:
        host = urllib.parse.urlparse(url).netloc
        last_err: Exception | None = None
        for attempt in range(retries):
            self._wait(host)
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return resp.read(), resp.geturl()
            except urllib.error.HTTPError as err:
                if err.code in (401, 403, 404, 410):
                    raise RuntimeError(f"HTTP {err.code} fetching {url}") from err
                last_err = err
                time.sleep(min(20.0, (2**attempt) * 1.5))
            except Exception as err:
                last_err = err
                time.sleep(min(20.0, (2**attempt) * 1.5))
        raise RuntimeError(f"Failed fetching {url}: {last_err}")

    def download(self, url: str, target: Path, force: bool = False) -> Path:
        if target.exists() and target.stat().st_size > 0 and not force:
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        host = urllib.parse.urlparse(url).netloc
        last_err: Exception | None = None
        for attempt in range(3):
            self._wait(host)
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            tmp = target.with_suffix(target.suffix + ".part")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    with tmp.open("wb") as out:
                        while True:
                            chunk = resp.read(256 * 1024)
                            if not chunk:
                                break
                            out.write(chunk)
                tmp.replace(target)
                return target
            except urllib.error.HTTPError as err:
                tmp.unlink(missing_ok=True)
                if err.code in (401, 403, 404, 410):
                    raise RuntimeError(f"HTTP {err.code} downloading {url}") from err
                last_err = err
                time.sleep(min(20.0, (2**attempt) * 1.5))
            except Exception as err:
                tmp.unlink(missing_ok=True)
                last_err = err
                time.sleep(min(20.0, (2**attempt) * 1.5))
        raise RuntimeError(f"Failed downloading {url}: {last_err}")


def ocr_page_tesseract(page: pymupdf.Page) -> str:
    """Fallback OCR using tesseract if installed (works on Linux & macOS)."""
    if not shutil.which("tesseract"):
        return ""
    pix = page.get_pixmap(dpi=220)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        img_path = Path(f.name)
    try:
        pix.save(str(img_path))
        res = subprocess.run(
            ["tesseract", str(img_path), "stdout", "--psm", "6"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return res.stdout.strip() if res.returncode == 0 else ""
    finally:
        img_path.unlink(missing_ok=True)


def extract_pdf_pages(
    pdf_path: Path,
    source_key: str,
    title: str,
    base_url: str,
    label: str = "",
    ocr_mode: str = "never",
    start_page: int = 1,
    page_offset: int = 0,
) -> list[dict]:
    doc = pymupdf.open(str(pdf_path))
    pages: list[dict] = []
    try:
        for idx in range(max(0, start_page - 1), doc.page_count):
            pdf_page = idx + 1
            page_num = page_offset + pdf_page
            page = doc[idx]
            text = (page.get_text("text") or "").strip()
            method = "embedded"
            if len(text) < MIN_EMBEDDED_CHARS and ocr_mode in ("auto", "always"):
                ocr_text = ocr_page_tesseract(page)
                if len(ocr_text) > len(text):
                    text = ocr_text
                    method = "tesseract"
            if not text:
                continue
            page_title = f"{title} · {label}" if label else title
            page_url = f"{base_url}#page={pdf_page}" if base_url else ""
            pages.append(
                {
                    "key": f"{source_key}:{page_num}",
                    "page": page_num,
                    "title": page_title,
                    "url": page_url,
                    "text": text,
                    "checksum": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "ocr_method": method,
                }
            )
    finally:
        doc.close()
    return pages


def resolve_items(spec: dict, fetcher: Fetcher) -> tuple[str, list[dict]]:
    kind = spec.get("kind", "pdf_url")
    if kind == "loc_telephone":
        item_id = spec["item_id"]
        pdf_url = f"https://tile.loc.gov/storage-services/public/gdcmassbookdig/{item_id}/{item_id}.pdf"
        return spec.get("url") or pdf_url, [{"label": "", "url": pdf_url, "filename": f"{item_id}.pdf"}]

    if kind == "pdf_url":
        url = spec["url"]
        fname = spec.get("filename") or sanitize_filename(Path(urllib.parse.urlparse(url).path).name or f"{spec['key']}.pdf")
        if not fname.lower().endswith(".pdf"):
            fname += ".pdf"
        return url, [{"label": spec.get("label", ""), "url": url, "filename": fname}]

    if kind == "internet_archive":
        item_ids = spec.get("item_ids") or [spec["item_id"]]
        prefer_suffix = spec.get("prefer_pdf_suffix")
        items = []
        for iid in item_ids:
            meta_url = f"https://archive.org/metadata/{urllib.parse.quote(iid)}"
            raw, _ = fetcher.get_bytes(meta_url)
            meta = json.loads(raw.decode("utf-8"))
            md = meta.get("metadata", {})
            pdfs = [f for f in meta.get("files", []) if f.get("name", "").lower().endswith(".pdf")]
            if not pdfs:
                raise RuntimeError(f"No PDF found in Internet Archive item {iid}")
            chosen = None
            if prefer_suffix:
                chosen = next((f for f in pdfs if f["name"].endswith(prefer_suffix)), None)
            if chosen is None:
                non_bw = [f for f in pdfs if not f["name"].endswith("_bw.pdf")]
                chosen = (non_bw or pdfs)[0]
            pdf_url = f"https://archive.org/download/{urllib.parse.quote(iid)}/{urllib.parse.quote(chosen['name'])}"
            label = str(md.get("title") or iid) if len(item_ids) > 1 else ""
            items.append({"label": label, "url": pdf_url, "filename": sanitize_filename(f"{iid}.pdf")})
        return spec.get("url") or f"https://archive.org/details/{item_ids[0]}", items

    if kind == "bepress_collection":
        base = spec["collection_url"].rstrip("/")
        item_ids = [str(i) for i in spec.get("item_ids", [])]
        items = []
        for iid in item_ids:
            raw, _ = fetcher.get_bytes(f"{base}/{iid}")
            page_html = raw.decode("utf-8", errors="replace")
            pdf_m = re.search(r'<meta\s+name="bepress_citation_pdf_url"\s+content="([^"]+)"', page_html)
            title_m = re.search(r'<meta\s+name="bepress_citation_title"\s+content="([^"]+)"', page_html)
            if pdf_m:
                items.append(
                    {
                        "label": html_lib.unescape(title_m.group(1)) if title_m else f"Issue {iid}",
                        "url": html_lib.unescape(pdf_m.group(1)),
                        "filename": sanitize_filename(f"issue-{iid}.pdf"),
                    }
                )
        return base, items

    raise ValueError(f"Unsupported source kind: {kind}")


def scrape_source(
    conn: sqlite3.Connection,
    source_key: str,
    force: bool = False,
    ocr_override: str | None = None,
    log_job: bool = True,
) -> dict:
    row = conn.execute("SELECT * FROM sources WHERE key = ?", (source_key,)).fetchone()
    if not row:
        raise ValueError(f"Unknown source key: {source_key}")
    spec = json.loads(row["spec_json"]) if row["spec_json"] else dict(row)
    job_id = db.start_job(conn, "scrape", source_key, f"Scraping {row['title']}") if log_job else None
    try:
        fetcher = Fetcher()
        source_url, items = resolve_items(spec, fetcher)
        raw_dir = CACHE_DIR / source_key / "raw"
        all_pages: list[dict] = []
        local_pdf: str | None = None
        ocr_mode = ocr_override or spec.get("ocr", "never")
        offset = 0
        for item in items:
            target = raw_dir / item["filename"]
            print(f"[scrape] {source_key}: downloading {item['url']} -> {target.name}", file=sys.stderr, flush=True)
            fetcher.download(item["url"], target, force=force)
            if local_pdf is None:
                local_pdf = str(target)
            pages = extract_pdf_pages(
                target,
                source_key=source_key,
                title=row["title"],
                base_url=item["url"],
                label=item.get("label", ""),
                ocr_mode=ocr_mode,
                page_offset=offset,
            )
            offset += len(pages) if len(items) > 1 else 0
            all_pages.extend(pages)

        db.upsert_source(
            conn,
            {
                "key": source_key,
                "url": source_url,
                "local_pdf": local_pdf,
                "status": "imported",
            },
        )
        stats = db.upsert_pages(conn, source_key, all_pages)
        stats["source_key"] = source_key
        stats["local_pdf"] = local_pdf
        if job_id:
            db.finish_job(conn, job_id, "done", f"Imported {stats['total_pages']} pages", stats)
        return stats
    except Exception as exc:
        if job_id:
            db.finish_job(conn, job_id, "error", str(exc))
        raise


def ingest_local_file(
    conn: sqlite3.Connection,
    file_path: Path,
    source_key: str,
    title: str,
    place: str = "",
    state: str = "",
    years: str = "",
    url: str = "",
    publisher: str = "Local ingest",
    is_directory: bool = False,
    directory_style: str = "space",
    ocr_mode: str = "auto",
) -> dict:
    """Ingest any local PDF, TXT, MD, HTML, or JSON file (e.g., downloaded by Grok Bot)."""
    path = file_path.resolve()
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    job_id = db.start_job(conn, "ingest", source_key, f"Ingesting {path.name}")
    try:
        suffix = path.suffix.lower()
        local_pdf = None
        pages: list[dict] = []
        if suffix == ".pdf":
            local_pdf = str(path)
            pages = extract_pdf_pages(
                path,
                source_key=source_key,
                title=title,
                base_url=url,
                ocr_mode=ocr_mode,
            )
        elif suffix == ".json":
            raw = json.loads(path.read_text(encoding="utf-8"))
            items = raw if isinstance(raw, list) else raw.get("pages", [])
            for idx, entry in enumerate(items, start=1):
                text = (entry.get("text") or "").strip()
                if not text:
                    continue
                pnum = int(entry.get("page") or idx)
                pages.append(
                    {
                        "key": f"{source_key}:{pnum}",
                        "page": pnum,
                        "title": entry.get("title") or title,
                        "url": entry.get("url") or (f"{url}#page={pnum}" if url else ""),
                        "text": text,
                        "ocr_method": entry.get("ocr_method") or "imported-json",
                    }
                )
        else:
            raw_text = path.read_text(encoding="utf-8", errors="replace")
            if suffix in (".html", ".htm"):
                raw_text = re.sub(r"<script[\s\S]*?</script>", " ", raw_text, flags=re.I)
                raw_text = re.sub(r"<style[\s\S]*?</style>", " ", raw_text, flags=re.I)
                raw_text = html_lib.unescape(re.sub(r"<[^>]+>", "\n", raw_text))
                raw_text = re.sub(r"\n{3,}", "\n\n", raw_text)
            # Chunk long plain text files into ~4000-char pages for FTS & citations
            chunks = [raw_text[i : i + 4000].strip() for i in range(0, len(raw_text), 4000)]
            for idx, chunk in enumerate(chunks, start=1):
                if chunk:
                    pages.append(
                        {
                            "key": f"{source_key}:{idx}",
                            "page": idx,
                            "title": title,
                            "url": url,
                            "text": chunk,
                            "ocr_method": "text",
                        }
                    )

        coverage = " · ".join(x for x in (years, f"{place}, {state}".strip(", ")) if x)
        db.upsert_source(
            conn,
            {
                "key": source_key,
                "title": title,
                "publisher": publisher,
                "url": url,
                "kind": "local_file",
                "place": place,
                "state": state,
                "years": years,
                "coverage": coverage,
                "description": f"Ingested from {path.name}",
                "access": f"Local file ({path.name})",
                "is_directory": is_directory,
                "directory_style": directory_style,
                "local_pdf": local_pdf,
                "status": "imported",
            },
        )
        stats = db.upsert_pages(conn, source_key, pages)
        stats["source_key"] = source_key
        db.finish_job(conn, job_id, "done", f"Ingested {stats['total_pages']} pages", stats)
        return stats
    except Exception as exc:
        db.finish_job(conn, job_id, "error", str(exc))
        raise
