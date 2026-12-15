"""Business development CRM, real website analyzer, and outreach draft manager."""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any

import httpx

from app.db import get_conn

PIPELINE_STAGES = ["new", "researched", "qualified", "proposal_sent", "replied", "won", "lost"]


def list_leads(stage: str = "", query: str = "") -> list[dict[str, Any]]:
    sql = "SELECT * FROM leads WHERE 1=1"
    params: list[Any] = []
    if stage:
        sql += " AND stage = ?"
        params.append(stage)
    if query:
        q = f"%{query.strip()}%"
        sql += " AND (company LIKE ? OR contact_name LIKE ? OR email LIKE ? OR website LIKE ? OR industry LIKE ?)"
        params.extend([q, q, q, q, q])
    sql += " ORDER BY updated_at DESC LIMIT 300"
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        try:
            item["analysis"] = json.loads(item.get("analysis_json") or "{}")
        except Exception:
            item["analysis"] = {}
        out.append(item)
    return out


def create_lead(data: dict[str, Any]) -> dict[str, Any]:
    lead_id = uuid.uuid4().hex[:12]
    now = time.time()
    stage = data.get("stage", "new")
    if stage not in PIPELINE_STAGES:
        stage = "new"
    score = max(0, min(100, int(data.get("score", 50))))
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO leads (
                id, company, contact_name, email, phone, website, industry,
                stage, score, notes, analysis_json, follow_up_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lead_id,
                str(data.get("company", "Unnamed Company")).strip(),
                str(data.get("contact_name", "")).strip(),
                str(data.get("email", "")).strip(),
                str(data.get("phone", "")).strip(),
                str(data.get("website", "")).strip(),
                str(data.get("industry", "")).strip(),
                stage,
                score,
                str(data.get("notes", "")).strip(),
                json.dumps(data.get("analysis", {})),
                str(data.get("follow_up_at", "")).strip(),
                now,
                now,
            ),
        )
    return get_lead(lead_id) or {}


def get_lead(lead_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    try:
        item["analysis"] = json.loads(item.get("analysis_json") or "{}")
    except Exception:
        item["analysis"] = {}
    return item


def update_lead(lead_id: str, data: dict[str, Any]) -> dict[str, Any] | None:
    existing = get_lead(lead_id)
    if not existing:
        return None
    stage = str(data.get("stage", existing["stage"]))
    if stage not in PIPELINE_STAGES:
        stage = existing["stage"]
    score = max(0, min(100, int(data.get("score", existing["score"]))))
    analysis_json = json.dumps(data["analysis"]) if "analysis" in data else existing["analysis_json"]
    now = time.time()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE leads SET
                company = ?, contact_name = ?, email = ?, phone = ?, website = ?,
                industry = ?, stage = ?, score = ?, notes = ?, analysis_json = ?,
                follow_up_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                str(data.get("company", existing["company"])).strip(),
                str(data.get("contact_name", existing["contact_name"])).strip(),
                str(data.get("email", existing["email"])).strip(),
                str(data.get("phone", existing["phone"])).strip(),
                str(data.get("website", existing["website"])).strip(),
                str(data.get("industry", existing["industry"])).strip(),
                stage,
                score,
                str(data.get("notes", existing["notes"])).strip(),
                analysis_json,
                str(data.get("follow_up_at", existing["follow_up_at"])).strip(),
                now,
                lead_id,
            ),
        )
    return get_lead(lead_id)


def delete_lead(lead_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
    return cur.rowcount > 0


def analyze_public_website(url: str) -> dict[str, Any]:
    """Fetch a public website and extract real technical, UX, and contact signals."""
    target = url.strip()
    if not target.startswith(("http://", "https://")):
        target = "https://" + target
    try:
        start = time.monotonic()
        with httpx.Client(timeout=12.0, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as client:
            resp = client.get(target)
        elapsed_ms = int((time.monotonic() - start) * 1000)
    except Exception as exc:
        return {"ok": False, "url": target, "error": str(exc)}

    html = resp.text[:250_000]
    title_m = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    desc_m = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', html, re.IGNORECASE)
    has_viewport = bool(re.search(r'<meta[^>]+name=["\']viewport["\']', html, re.IGNORECASE))
    emails = sorted(set(re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", html)))[:10]
    h1_count = len(re.findall(r"<h1\b", html, re.IGNORECASE))
    img_count = len(re.findall(r"<img\b", html, re.IGNORECASE))
    img_no_alt = len(re.findall(r"<img(?![^>]*\balt=)[^>]*>", html, re.IGNORECASE))

    opportunities = []
    if not str(resp.url).startswith("https://"):
        opportunities.append("Site is not enforcing HTTPS.")
    if not has_viewport:
        opportunities.append("Missing mobile viewport meta tag (poor mobile responsiveness).")
    if not desc_m:
        opportunities.append("Missing meta description (SEO gap).")
    if h1_count == 0:
        opportunities.append("No H1 heading detected (weak content hierarchy).")
    if img_no_alt > 0:
        opportunities.append(f"{img_no_alt} of {img_count} images lack alt attributes.")
    if elapsed_ms > 2000:
        opportunities.append(f"Slow initial page response ({elapsed_ms} ms).")

    return {
        "ok": resp.status_code < 400,
        "status_code": resp.status_code,
        "final_url": str(resp.url),
        "response_ms": elapsed_ms,
        "title": re.sub(r"\s+", " ", title_m.group(1)).strip() if title_m else "",
        "meta_description": desc_m.group(1).strip() if desc_m else "",
        "has_mobile_viewport": has_viewport,
        "public_emails": emails,
        "h1_count": h1_count,
        "opportunities": opportunities,
    }


def create_outreach_draft(to_email: str, subject: str, body: str, lead_id: str = "") -> dict[str, Any]:
    draft_id = uuid.uuid4().hex[:12]
    now = time.time()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO outreach_drafts (id, lead_id, to_email, subject, body, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'draft', ?)
            """,
            (draft_id, lead_id, to_email.strip(), subject.strip(), body, now),
        )
    return get_draft(draft_id) or {}


def get_draft(draft_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM outreach_drafts WHERE id = ?", (draft_id,)).fetchone()
    return dict(row) if row else None


def list_drafts() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM outreach_drafts ORDER BY created_at DESC LIMIT 200").fetchall()
    return [dict(r) for r in rows]


def mark_draft_sent(draft_id: str, status: str = "sent", gmail_id: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE outreach_drafts SET status = ?, gmail_draft_id = ?, sent_at = ? WHERE id = ?",
            (status, gmail_id, time.time(), draft_id),
        )


def crm_analytics() -> dict[str, Any]:
    leads = list_leads()
    drafts = list_drafts()
    counts = {s: 0 for s in PIPELINE_STAGES}
    for l in leads:
        counts[l["stage"]] = counts.get(l["stage"], 0) + 1
    avg_score = round(sum(l["score"] for l in leads) / len(leads), 1) if leads else 0
    won = counts.get("won", 0)
    total = len(leads)
    return {
        "total_leads": total,
        "total_drafts": len(drafts),
        "avg_score": avg_score,
        "conversion_rate": round((won / total) * 100, 1) if total else 0.0,
        "stage_counts": counts,
    }
