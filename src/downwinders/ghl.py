"""GoHighLevel API v2 integration (contact upsert + citation note)."""

from __future__ import annotations

import json
import sqlite3
import urllib.error
import urllib.request

from . import db

GHL_API_BASE = "https://services.leadconnectorhq.com"
GHL_API_VERSION = "2021-07-28"


def get_config() -> dict:
    env = db.load_env()
    token = env.get("GHL_API_KEY", "").strip()
    location_id = env.get("GHL_LOCATION_ID", "").strip()
    return {
        "configured": bool(token and location_id),
        "token": token,
        "location_id": location_id,
        "tag": env.get("GHL_TAG", "downwinders-research-lead").strip() or "downwinders-research-lead",
        "source": env.get("GHL_SOURCE", "Downwinders Research").strip() or "Downwinders Research",
        "cf_place_period": env.get("GHL_CF_PLACE_PERIOD", "").strip(),
        "cf_strength_basis": env.get("GHL_CF_STRENGTH_BASIS", "").strip(),
        "cf_evidence_summary": env.get("GHL_CF_EVIDENCE_SUMMARY", "").strip(),
    }


def status_summary() -> dict:
    cfg = get_config()
    return {"configured": cfg["configured"], "location_id": cfg["location_id"] or None, "tag": cfg["tag"], "source": cfg["source"]}


def _ghl_request(method: str, path: str, token: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}", "Version": GHL_API_VERSION, "Accept": "application/json", "User-Agent": "DownwindersToolkit/1.0"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{GHL_API_BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        msg = raw[:300]
        try:
            parsed = json.loads(raw)
            m = parsed.get("message") or parsed.get("error")
            msg = "; ".join(str(x) for x in m) if isinstance(m, list) else (str(m) if m else msg)
        except Exception:
            pass
        raise RuntimeError(f"GHL {method} {path} failed (HTTP {err.code}): {msg.replace(token, '[redacted]')}") from err


def test_connection() -> dict:
    cfg = get_config()
    if not cfg["configured"]:
        return {"ok": False, "error": "Set GHL_API_KEY and GHL_LOCATION_ID in .env"}
    try:
        res = _ghl_request("GET", f"/locations/{cfg['location_id']}", cfg["token"])
        loc = res.get("location") or res
        return {"ok": True, "location_id": cfg["location_id"], "location_name": loc.get("name") or loc.get("companyName") or cfg["location_id"]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def build_note(lead: dict) -> str:
    lines = [
        "Downwinders Research Lead", "",
        f"Contact: {lead['contact']}" + (f" ({lead['relationship']})" if lead.get("relationship") and lead["relationship"] != "Self" else ""),
        *([f"Claim concerns: {lead['subject']}"] if lead.get("subject") and lead["subject"] != lead["contact"] else []),
        f"Place & period: {lead['place_period'] or '(not set)'}",
        f"Clues & strength: {lead['strength_basis'] or '(not set)'}",
    ]
    if lead.get("source"):
        lines.append(f"Source: {lead['source']}")
    if lead.get("notes"):
        lines.extend(["", "Notes:", lead["notes"]])
    lines.extend(["", "Evidence citations:"])
    evidence = lead.get("evidence") or []
    if not evidence:
        lines.append("No passages attached yet.")
    for idx, ev in enumerate(evidence, start=1):
        pg = f" (PDF page {ev['page']})" if ev.get("page") else ""
        lines.append(f"\n{idx}. {ev.get('source_title') or ev.get('document_key') or 'Source'}{pg}")
        if ev.get("url"):
            lines.append(f"   URL: {ev['url']}")
        lines.append(f'   Line: "{ev["excerpt"]}"')
        if ev.get("note"):
            lines.append(f"   Context: {ev['note']}")
    return "\n".join(lines)


def _contact_payload(lead: dict, cfg: dict, is_update: bool) -> dict:
    full = lead["contact"].strip() or "Historical Research Lead"
    if full.startswith("Family of "):
        # Placeholder until a specific survivor is named; keep it readable in GHL's contact list.
        payload: dict = {"name": full, "firstName": "Family of", "lastName": full[len("Family of "):], "source": cfg["source"]}
    else:
        parts = full.split()
        payload = {"name": full, "firstName": parts[0], "source": cfg["source"]}
        if len(parts) > 1:
            payload["lastName"] = " ".join(parts[1:])
    if not is_update:
        payload["locationId"] = cfg["location_id"]
        payload["tags"] = [cfg["tag"]]
    for field in ("email", "phone"):
        if lead.get(field):
            payload[field] = lead[field]
    custom_fields = []
    if cfg["cf_place_period"] and lead["place_period"]:
        custom_fields.append({"id": cfg["cf_place_period"], "field_value": lead["place_period"]})
    if cfg["cf_strength_basis"] and lead["strength_basis"]:
        custom_fields.append({"id": cfg["cf_strength_basis"], "field_value": lead["strength_basis"]})
    if cfg["cf_evidence_summary"] and lead.get("evidence"):
        summary = " | ".join(f"{e.get('source_title', '')} p.{e.get('page', '')}: {e.get('url', '')}" for e in lead["evidence"][:5])
        custom_fields.append({"id": cfg["cf_evidence_summary"], "field_value": summary[:1000]})
    if custom_fields:
        payload["customFields"] = custom_fields
    return payload


# Leads reach GHL only after a human approves them in the dashboard (stage "Ready").
# "Sent to GHL" stays pushable so an already-approved lead can be re-synced.
PUSHABLE_STAGES = ("Ready", "Sent to GHL")


def push_lead(conn: sqlite3.Connection, lead_id: str) -> dict:
    cfg = get_config()
    if not cfg["configured"]:
        raise RuntimeError("GHL is not configured. Add GHL_API_KEY and GHL_LOCATION_ID to .env")
    lead = db.get_lead(conn, lead_id)
    if not lead:
        raise ValueError(f"Lead not found: {lead_id}")
    if lead["stage"] not in PUSHABLE_STAGES:
        raise ValueError(f"Lead {lead_id} is '{lead['stage']}'. Only leads approved in the dashboard (stage 'Ready') can be pushed.")

    try:
        contact_id = lead.get("ghl_contact_id")
        if contact_id:
            _ghl_request("PUT", f"/contacts/{contact_id}", cfg["token"], _contact_payload(lead, cfg, is_update=True))
        else:
            res = _ghl_request("POST", "/contacts/upsert", cfg["token"], _contact_payload(lead, cfg, is_update=False))
            contact_id = (res.get("contact") or res).get("id")
            if not contact_id:
                raise RuntimeError("GHL did not return a contact id")

        note_id = lead.get("ghl_note_id")
        note_body = {"body": build_note(lead)}
        if note_id:
            _ghl_request("PUT", f"/contacts/{contact_id}/notes/{note_id}", cfg["token"], note_body)
        else:
            nres = _ghl_request("POST", f"/contacts/{contact_id}/notes", cfg["token"], note_body)
            note_id = (nres.get("note") or nres).get("id")

        updated = db.update_lead(conn, lead_id, {
            "stage": "Sent to GHL", "ghl_contact_id": contact_id, "ghl_note_id": note_id,
            "ghl_pushed_at": db.utc_now(), "ghl_error": "",
        })
        return {"ok": True, "lead": updated, "contact_id": contact_id, "note_id": note_id}
    except Exception as exc:
        db.update_lead(conn, lead_id, {"ghl_error": str(exc)})
        raise


def push_ready_leads(conn: sqlite3.Connection) -> dict:
    leads = db.list_leads(conn, stage="Ready")
    sent, failed = 0, []
    for lead in leads:
        try:
            push_lead(conn, lead["id"])
            sent += 1
        except Exception as exc:
            failed.append({"lead_id": lead["id"], "contact": lead["contact"], "error": str(exc)})
    return {"attempted": len(leads), "sent": sent, "failed": failed}
