from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "jobs.db"
IST = timezone(timedelta(hours=5, minutes=30))

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,12}\b")
BAD_EMAIL_PARTS = (
    "example.com", "domain.com", "email.com", "sentry.io", "wixpress.com",
    "googleusercontent.com", "schema.org", "w3.org", "noreply@", "no-reply@",
    "donotreply@", "do-not-reply@", "support@internshala", "support@unstop",
    "privacy@", "legal@", "abuse@", ".png", ".jpg", ".jpeg", ".svg", ".webp",
    ".css", ".js",
)


def now_ist() -> datetime:
    return datetime.now(IST)


def load_config() -> dict[str, Any]:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_config(cfg: dict[str, Any]) -> dict[str, Any]:
    with CONFIG_PATH.open("w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    return cfg


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                source_summary TEXT DEFAULT '{}',
                total_seen INTEGER DEFAULT 0,
                new_added INTEGER DEFAULT 0,
                skipped_existing INTEGER DEFAULT 0,
                skipped_excluded INTEGER DEFAULT 0,
                excel_path TEXT DEFAULT '',
                notes TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS jobs (
                job_key TEXT PRIMARY KEY,
                run_id INTEGER,
                date_found TEXT NOT NULL,
                posted_date TEXT DEFAULT '',
                source TEXT NOT NULL,
                job_type TEXT DEFAULT 'Internship',
                tier TEXT DEFAULT 'Tier 3 - Web & Software',
                role_title TEXT NOT NULL,
                company TEXT NOT NULL,
                location TEXT DEFAULT '',
                mode TEXT DEFAULT '',
                eligibility TEXT DEFAULT '',
                stipend_ctc TEXT DEFAULT '',
                public_email TEXT DEFAULT 'Apply via portal',
                apply_link TEXT NOT NULL,
                deadline TEXT DEFAULT '',
                match_score INTEGER DEFAULT 0,
                match_label TEXT DEFAULT 'Low',
                match_reasons TEXT DEFAULT '',
                outreach_draft TEXT DEFAULT '',
                status TEXT DEFAULT 'New',
                notes TEXT DEFAULT '',
                updated_at TEXT NOT NULL,
                FOREIGN KEY (run_id) REFERENCES runs(id)
            );
            """
        )


def normalize_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        clean = parsed._replace(query="", fragment="")
        return urlunparse(clean).rstrip("/").lower()
    except Exception:
        return raw.lower().rstrip("/")


def make_job_key(company: str, role_title: str, apply_link: str) -> str:
    c = re.sub(r"\s+", " ", (company or "").strip().lower())
    r = re.sub(r"\s+", " ", (role_title or "").strip().lower())
    u = normalize_url(apply_link)
    digest_input = f"{c}|{r}|{u}"
    return hashlib.sha1(digest_input.encode("utf-8")).hexdigest()[:16]


def extract_public_emails(text: str) -> list[str]:
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for match in EMAIL_RE.findall(text):
        e = match.strip().strip(".,;:()[]<>\"'").lower()
        if any(bad in e for bad in BAD_EMAIL_PARTS):
            continue
        if e not in seen:
            seen.add(e)
            found.append(e)
    return found


def sanitize_email(raw_email: str) -> str:
    cleaned = (raw_email or "").strip()
    if not cleaned or cleaned.lower() in ("none", "n/a", "na", "-", "not listed", "apply via portal"):
        return "Apply via portal"
    extracted = extract_public_emails(cleaned)
    if extracted:
        return ", ".join(extracted[:2])
    return "Apply via portal"


def is_excluded(job: dict[str, Any], cfg: dict[str, Any]) -> bool:
    hay = " ".join([
        str(job.get("role_title", "")),
        str(job.get("eligibility", "")),
        str(job.get("notes", "")),
        str(job.get("stipend_ctc", "")),
    ]).lower()
    for bad in cfg.get("filters", {}).get("exclude_keywords", []):
        if bad.lower() in hay:
            return True
    if not cfg.get("filters", {}).get("include_unpaid", True):
        if "unpaid" in str(job.get("stipend_ctc", "")).lower():
            return True
    return False


def classify_and_score(job: dict[str, Any], cfg: dict[str, Any]) -> tuple[str, int, str, str]:
    title = str(job.get("role_title", "")).lower()
    location = str(job.get("location", "")).lower()
    mode = str(job.get("mode", "")).lower()
    extra = " ".join([
        str(job.get("eligibility", "")),
        str(job.get("notes", "")),
        str(job.get("skills", "")),
    ]).lower()
    combined = f"{title} {extra}"

    reasons: list[str] = []
    score = 20

    # Tier matching
    tier_matched = "Tier 3 - Web & Software"
    tier_weights = {
        "Tier 1 - AI/ML & Data": 40,
        "Tier 2 - Salesforce Agentforce": 35,
        "Tier 3 - Web & Software": 22,
    }
    best_tier_hit = 0
    for tier_name, kw_list in cfg.get("role_tiers", {}).items():
        title_hits = [k for k in kw_list if k.lower() in title]
        body_hits = [k for k in kw_list if k.lower() in extra]
        weighted = len(title_hits) * 3 + len(body_hits)
        if weighted > best_tier_hit:
            best_tier_hit = weighted
            tier_matched = tier_name
            if title_hits:
                reasons.append(f"Role match: {', '.join(title_hits[:3])}")
    score += tier_weights.get(tier_matched, 15) if best_tier_hit > 0 else 5

    # Skill overlap bonus (up to +18)
    skill_hits = [s for s in cfg.get("skill_keywords", []) if s.lower() in combined]
    if skill_hits:
        score += min(18, len(skill_hits) * 4)
        reasons.append(f"Skills: {', '.join(skill_hits[:4])}")

    # Location priority (up to +15)
    locs = cfg.get("filters", {}).get("locations", {})
    if any(c.lower() in location for c in locs.get("tier_a", [])):
        score += 15
        reasons.append("Priority MH hub")
    elif any(c.lower() in location for c in locs.get("tier_b", [])):
        score += 11
        reasons.append("Major tech hub / Remote")
    elif "remote" in mode or "work from home" in location or "remote" in location:
        score += 10
        reasons.append("Remote mode")
    elif any(c.lower() in location for c in locs.get("tier_c", [])):
        score += 7
        reasons.append("India")

    # Public HR email bonus
    if sanitize_email(str(job.get("public_email", ""))) != "Apply via portal":
        score += 7
        reasons.append("Public email listed")

    # Fresher/2027 batch bonus
    if any(k in combined for k in ("fresher", "intern", "2027", "trainee", "0-1")):
        score += 5

    score = max(0, min(100, score))
    if score >= 75:
        label = "High"
    elif score >= 52:
        label = "Medium"
    else:
        label = "Low"
    return tier_matched, score, label, "; ".join(reasons)


def build_outreach_draft(company: str, role_title: str, public_email: str, cfg: dict[str, Any]) -> str:
    if public_email == "Apply via portal":
        return ""
    cand = cfg.get("candidate", {})
    name = cand.get("name", "Pranit Sandeep Deore")
    return (
        f"Subject: Application for {role_title} - {name} (BE AI&DS 2027, CGPA {cand.get('cgpa', 8.45)}) | "
        f"Hi {company} Hiring Team, I'm a final-year B.E. AI & Data Science student (CGPA {cand.get('cgpa', 8.45)}) "
        f"with ML internship experience at R3 Systems and Salesforce Agentforce certification. "
        f"I'd love to be considered for the {role_title} opening — happy to share my resume. "
        f"Regards, {name} ({cand.get('phone', '')})"
    )


def upsert_jobs(items: list[dict[str, Any]], source_note: str = "") -> dict[str, Any]:
    init_db()
    cfg = load_config()
    ts = now_ist().strftime("%Y-%m-%d %H:%M IST")
    date_today = now_ist().strftime("%Y-%m-%d")

    new_added = 0
    skipped_existing = 0
    skipped_excluded = 0
    source_counts: dict[str, int] = {}

    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO runs (started_at, total_seen, notes) VALUES (?, ?, ?)",
            (ts, len(items), source_note),
        )
        run_id = cur.lastrowid

        for raw in items:
            role_title = str(raw.get("role_title", "")).strip()
            company = str(raw.get("company", "")).strip()
            apply_link = str(raw.get("apply_link", "")).strip()
            source = str(raw.get("source", "Company Career Page")).strip() or "Company Career Page"
            if not role_title or not company or not apply_link:
                skipped_excluded += 1
                continue

            if is_excluded(raw, cfg):
                skipped_excluded += 1
                continue

            key = make_job_key(company, role_title, apply_link)
            existing = conn.execute("SELECT job_key, public_email FROM jobs WHERE job_key = ?", (key,)).fetchone()
            pub_email = sanitize_email(str(raw.get("public_email", "")))

            if existing:
                # Backfill public email if newly discovered
                if existing["public_email"] == "Apply via portal" and pub_email != "Apply via portal":
                    draft = build_outreach_draft(company, role_title, pub_email, cfg)
                    conn.execute(
                        "UPDATE jobs SET public_email = ?, outreach_draft = ?, updated_at = ? WHERE job_key = ?",
                        (pub_email, draft, ts, key),
                    )
                skipped_existing += 1
                continue

            tier, score, label, reasons = classify_and_score(raw, cfg)
            draft = build_outreach_draft(company, role_title, pub_email, cfg)
            source_counts[source] = source_counts.get(source, 0) + 1

            conn.execute(
                """
                INSERT INTO jobs (
                    job_key, run_id, date_found, posted_date, source, job_type, tier,
                    role_title, company, location, mode, eligibility, stipend_ctc,
                    public_email, apply_link, deadline, match_score, match_label,
                    match_reasons, outreach_draft, status, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    key,
                    run_id,
                    date_today,
                    str(raw.get("posted_date", "")).strip(),
                    source,
                    str(raw.get("job_type", "Internship")).strip() or "Internship",
                    tier,
                    role_title,
                    company,
                    str(raw.get("location", "Maharashtra")).strip(),
                    str(raw.get("mode", "")).strip(),
                    str(raw.get("eligibility", "")).strip(),
                    str(raw.get("stipend_ctc", "")).strip(),
                    pub_email,
                    apply_link,
                    str(raw.get("deadline", "")).strip(),
                    score,
                    label,
                    reasons,
                    draft,
                    "New",
                    str(raw.get("notes", "")).strip(),
                    ts,
                ),
            )
            new_added += 1

        conn.execute(
            """
            UPDATE runs
            SET source_summary = ?, new_added = ?, skipped_existing = ?, skipped_excluded = ?
            WHERE id = ?
            """,
            (json.dumps(source_counts), new_added, skipped_existing, skipped_excluded, run_id),
        )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    return {
        "run_id": run_id,
        "timestamp": ts,
        "total_seen": len(items),
        "new_added": new_added,
        "skipped_existing": skipped_existing,
        "skipped_excluded": skipped_excluded,
        "by_source": source_counts,
    }


def list_jobs(
    status: str = "",
    tier: str = "",
    source: str = "",
    search: str = "",
    has_email: bool = False,
    limit: int = 300,
) -> list[dict[str, Any]]:
    init_db()
    clauses: list[str] = []
    params: list[Any] = []
    if status and status != "All":
        clauses.append("status = ?")
        params.append(status)
    if tier and tier != "All":
        clauses.append("tier = ?")
        params.append(tier)
    if source and source != "All":
        clauses.append("source = ?")
        params.append(source)
    if has_email:
        clauses.append("public_email != 'Apply via portal'")
    if search:
        like = f"%{search.strip()}%"
        clauses.append("(role_title LIKE ? OR company LIKE ? OR location LIKE ? OR match_reasons LIKE ? OR notes LIKE ?)")
        params.extend([like, like, like, like, like])

    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT * FROM jobs {where} ORDER BY date_found DESC, match_score DESC LIMIT ?"
    params.append(int(limit))
    with get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def update_job_status(job_key: str, status: str, notes: str | None = None) -> dict[str, Any]:
    init_db()
    allowed = {"New", "Saved", "Applied", "Ignored"}
    if status not in allowed:
        raise ValueError(f"Invalid status '{status}'. Must be one of {sorted(allowed)}")
    ts = now_ist().strftime("%Y-%m-%d %H:%M IST")
    with get_conn() as conn:
        if notes is not None:
            conn.execute(
                "UPDATE jobs SET status = ?, notes = ?, updated_at = ? WHERE job_key = ?",
                (status, notes, ts, job_key),
            )
        else:
            conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE job_key = ?",
                (status, ts, job_key),
            )
        row = conn.execute("SELECT * FROM jobs WHERE job_key = ?", (job_key,)).fetchone()
    if not row:
        raise ValueError(f"Job '{job_key}' not found")
    return dict(row)


def get_stats() -> dict[str, Any]:
    init_db()
    with get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        with_email = conn.execute("SELECT COUNT(*) FROM jobs WHERE public_email != 'Apply via portal'").fetchone()[0]
        by_status = dict(conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall())
        by_tier = dict(conn.execute("SELECT tier, COUNT(*) FROM jobs GROUP BY tier").fetchall())
        by_source = dict(conn.execute("SELECT source, COUNT(*) FROM jobs GROUP BY source").fetchall())
        by_label = dict(conn.execute("SELECT match_label, COUNT(*) FROM jobs GROUP BY match_label").fetchall())
        last_run = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    return {
        "total": total,
        "with_email": with_email,
        "by_status": by_status,
        "by_tier": by_tier,
        "by_source": by_source,
        "by_match": by_label,
        "last_run": dict(last_run) if last_run else None,
    }


def record_excel_path(run_id: int | None, excel_path: str) -> None:
    init_db()
    with get_conn() as conn:
        if run_id:
            conn.execute("UPDATE runs SET excel_path = ? WHERE id = ?", (excel_path, run_id))
        else:
            conn.execute(
                "UPDATE runs SET excel_path = ? WHERE id = (SELECT id FROM runs ORDER BY id DESC LIMIT 1)",
                (excel_path,),
            )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
