from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

from urllib.parse import quote_plus

from db import (
    BASE_DIR,
    get_conn,
    get_stats,
    init_db,
    load_config,
    now_ist,
    record_excel_path,
)

REPORTS_DIR = BASE_DIR / "reports"

COLUMNS = [
    ("Date Found", "date_found", 12),
    ("Posted Date", "posted_date", 12),
    ("Match Score", "match_score", 12),
    ("Fit", "match_label", 9),
    ("Tier", "tier", 25),
    ("Source", "source", 17),
    ("Type", "job_type", 12),
    ("Role Title", "role_title", 30),
    ("Company", "company", 24),
    ("Location", "location", 20),
    ("Mode", "mode", 11),
    ("Eligibility / Exp", "eligibility", 22),
    ("Stipend / CTC", "stipend_ctc", 18),
    ("Public Email", "public_email", 28),
    ("Apply Link", "apply_link", 34),
    ("Deadline", "deadline", 12),
    ("Status", "status", 11),
    ("Match Reasons", "match_reasons", 34),
    ("Outreach Draft", "outreach_draft", 46),
    ("Notes", "notes", 24),
]

HEADER_FILL = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=10, name="Calibri")
SUB_FILL = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
HIGH_FILL = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
MED_FILL = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
LOW_FILL = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
LINK_FONT = Font(color="1D4ED8", underline="single", size=9.5, name="Calibri")
BODY_FONT = Font(color="1E293B", size=9.5, name="Calibri")
THIN_SIDE = Side(style="thin", color="CBD5E1")
BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)


def _populate_job_sheet(ws, rows: list[dict[str, Any]]) -> None:
    ws.views.sheetView[0].showGridLines = True
    for col_idx, (title, _, width) in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx, value=title)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER
        ws.column_dimensions[get_column_letter(col_idx)].width = width
    ws.row_dimensions[1].height = 28

    for row_idx, item in enumerate(rows, start=2):
        for col_idx, (_, key, _) in enumerate(COLUMNS, start=1):
            val = item.get(key, "")
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.font = BODY_FONT
            cell.border = BORDER
            cell.alignment = Alignment(vertical="top", wrap_text=True)

            if key == "match_label":
                cell.alignment = Alignment(horizontal="center", vertical="center")
                if val == "High":
                    cell.fill = HIGH_FILL
                    cell.font = Font(color="166534", bold=True, size=9.5, name="Calibri")
                elif val == "Medium":
                    cell.fill = MED_FILL
                    cell.font = Font(color="92400E", bold=True, size=9.5, name="Calibri")
                else:
                    cell.fill = LOW_FILL
            elif key == "match_score":
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif key == "apply_link" and isinstance(val, str) and val.startswith("http"):
                cell.hyperlink = val
                cell.font = LINK_FONT
            elif key == "public_email" and isinstance(val, str) and "@" in val:
                first_email = val.split(",")[0].strip()
                cell.hyperlink = f"mailto:{first_email}"
                cell.font = LINK_FONT
        ws.row_dimensions[row_idx].height = 36

    ws.freeze_panes = "A2"
    last_col = get_column_letter(len(COLUMNS))
    last_row = max(2, len(rows) + 1)
    ws.auto_filter.ref = f"A1:{last_col}{last_row}"


def _populate_summary_sheet(ws, cfg: dict[str, Any], stats: dict[str, Any], new_count: int, generated_at: str) -> None:
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 58

    ws.merge_cells("A1:B1")
    title_cell = ws.cell(row=1, column=1, value="Maharashtra Fresher & Internship Digest")
    title_cell.fill = HEADER_FILL
    title_cell.font = Font(color="FFFFFF", bold=True, size=14, name="Calibri")
    title_cell.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 32

    cand = cfg.get("candidate", {})
    email_cfg = cfg.get("email", {})
    meta_rows = [
        ("Generated At (IST)", generated_at),
        ("Candidate", f"{cand.get('name', '')} — {cand.get('degree', '')} ({cand.get('batch', '')}, CGPA {cand.get('cgpa', '')})"),
        ("Home Location", f"{cand.get('home_city', '')}, {cand.get('state', '')}"),
        ("Recipients", ", ".join(email_cfg.get("recipients", []))),
        ("New Openings (This Run)", new_count),
        ("Total Tracked Openings", stats.get("total", 0)),
        ("Listings With Public Email", stats.get("with_email", 0)),
    ]

    r = 3
    for label, value in meta_rows:
        c1 = ws.cell(row=r, column=1, value=label)
        c2 = ws.cell(row=r, column=2, value=value)
        c1.fill = SUB_FILL
        c1.font = Font(bold=True, size=10, color="0F172A", name="Calibri")
        c2.font = BODY_FONT
        c1.border = BORDER
        c2.border = BORDER
        c2.alignment = Alignment(wrap_text=True, vertical="center")
        ws.row_dimensions[r].height = 22
        r += 1

    def add_breakdown(heading: str, mapping: dict[str, int]) -> None:
        nonlocal r
        r += 1
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        h = ws.cell(row=r, column=1, value=heading)
        h.fill = HEADER_FILL
        h.font = HEADER_FONT
        r += 1
        if not mapping:
            ws.cell(row=r, column=1, value="No records yet").border = BORDER
            ws.cell(row=r, column=2, value=0).border = BORDER
            r += 1
            return
        for k, v in sorted(mapping.items(), key=lambda x: (-x[1], str(x[0]))):
            c1 = ws.cell(row=r, column=1, value=str(k))
            c2 = ws.cell(row=r, column=2, value=int(v))
            c1.border = BORDER
            c2.border = BORDER
            c1.font = BODY_FONT
            c2.font = BODY_FONT
            r += 1

    add_breakdown("By Match Quality", stats.get("by_match", {}))
    add_breakdown("By Role Tier", stats.get("by_tier", {}))
    add_breakdown("By Source", stats.get("by_source", {}))
    add_breakdown("By Status", stats.get("by_status", {}))


def _populate_hashtag_sheet(ws, cfg: dict[str, Any]) -> None:
    ws.views.sheetView[0].showGridLines = True
    headers = [
        ("Hashtag", 26),
        ("Category", 26),
        ("Past 24h Hiring Posts (#tag + hiring)", 64),
        ("Past 24h All Posts (#tag only)", 58),
        ("Hashtag Feed Link", 44),
    ]
    for idx, (title, width) in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=idx, value=title)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = BORDER
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.row_dimensions[1].height = 26

    hashtags = cfg.get("linkedin_hashtags", [])
    for r_idx, raw_tag in enumerate(hashtags, start=2):
        tag = raw_tag.lstrip("#").strip()
        low = tag.lower()
        if any(k in low for k in ("agentforce", "salesforce")):
            cat = "Tier 2 - Salesforce Agentforce"
        elif any(k in low for k in ("react", "next", "fullstack", "webdev", "frontend", "backend", "software", "sde", "pythondev")):
            cat = "Tier 3 - Web & Software"
        elif any(k in low for k in ("aiintern", "agenticai", "genai", "ml", "machinelearning", "datascience", "dataanalyst", "llm", "pythonintern")):
            cat = "Tier 1 - AI/ML & Data"
        elif any(k in low for k in ("pune", "mumbai", "nashik", "bengaluru", "bangalore", "hyderabad", "india", "startup", "wfh", "remote")):
            cat = "Location & Startup Hubs"
        else:
            cat = "Basics & Batch 2027"

        posts_hiring_url = (
            "https://www.linkedin.com/search/results/content/"
            f"?keywords={quote_plus('#' + tag + ' hiring')}&datePosted=%22past-24h%22&sortBy=%22date_posted%22"
        )
        posts_raw_url = (
            "https://www.linkedin.com/search/results/content/"
            f"?keywords={quote_plus('#' + tag)}&datePosted=%22past-24h%22&sortBy=%22date_posted%22"
        )
        feed_url = f"https://www.linkedin.com/feed/hashtag/{tag}/"

        c1 = ws.cell(row=r_idx, column=1, value=f"#{tag}")
        c2 = ws.cell(row=r_idx, column=2, value=cat)
        c3 = ws.cell(row=r_idx, column=3, value=posts_hiring_url)
        c4 = ws.cell(row=r_idx, column=4, value=posts_raw_url)
        c5 = ws.cell(row=r_idx, column=5, value=feed_url)
        for c in (c1, c2, c3, c4, c5):
            c.border = BORDER
            c.font = BODY_FONT
            c.alignment = Alignment(vertical="center")
        c3.hyperlink = posts_hiring_url
        c3.font = LINK_FONT
        c4.hyperlink = posts_raw_url
        c4.font = LINK_FONT
        c5.hyperlink = feed_url
        c5.font = LINK_FONT
        ws.row_dimensions[r_idx].height = 22

    ws.freeze_panes = "A2"


def _populate_tactics_sheet(ws) -> None:
    ws.views.sheetView[0].showGridLines = True
    headers = [
        ("Tactic / Channel", 32),
        ("Why It Works", 42),
        ("1-Click Search Link", 76),
    ]
    for idx, (title, width) in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=idx, value=title)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = BORDER
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.row_dimensions[1].height = 26

    tactics = [
        (
            "LinkedIn Posts: Direct HR Email X-Ray (Past 24h)",
            "Finds founders/HRs sharing @gmail.com or 'send resume' directly on LinkedIn.",
            "https://www.linkedin.com/search/results/content/?keywords=%28%22hiring%22%20OR%20%22looking%20for%22%29%20%28%22intern%22%20OR%20%22fresher%22%20OR%20%222027%22%29%20%28%22AI%22%20OR%20%22ML%22%20OR%20%22Python%22%20OR%20%22Data%22%20OR%20%22React%22%29%20%28%22gmail.com%22%20OR%20%22resume%22%29&datePosted=%22past-24h%22&sortBy=%22date_posted%22",
        ),
        (
            "LinkedIn Posts: Batch 2027 Off-Campus Hiring (24h)",
            "Targets Indian startups & recruiters hiring 2027 passouts before portals list them.",
            "https://www.linkedin.com/search/results/content/?keywords=%28%222027%20batch%22%20OR%20%22batch%202027%22%20OR%20%222027%20graduates%22%29%20%28%22intern%22%20OR%20%22hiring%22%29&datePosted=%22past-24h%22&sortBy=%22date_posted%22",
        ),
        (
            "LinkedIn Jobs: Paid Internships + Less Applicants (24h)",
            "Filters directly for Internship job-type posted in past 24h across India.",
            "https://www.linkedin.com/jobs/search/?keywords=AI%20OR%20ML%20OR%20Data%20OR%20Python%20OR%20React&location=India&f_TPR=r86400&f_JT=I&sortBy=DD",
        ),
        (
            "LinkedIn Jobs: Salesforce / Agentforce India (24h)",
            "Leverages your Salesforce Agentforce certification (much lower competition).",
            "https://www.linkedin.com/jobs/search/?keywords=Salesforce%20OR%20Agentforce%20OR%20Apex%20OR%20LWC&location=India&f_TPR=r86400&f_E=1%2C2&sortBy=DD",
        ),
        (
            "Google X-Ray: Greenhouse Career Boards (Last Week)",
            "Finds hidden official company career pages missed by job aggregators.",
            "https://www.google.com/search?q=site:boards.greenhouse.io+%22India%22+(%22intern%22+OR+%22fresher%22+OR+%222027%22)+(%22AI%22+OR+%22ML%22+OR+%22Data%22+OR+%22Software%22)&tbs=qdr:w",
        ),
        (
            "Google X-Ray: Lever & Ashby Startups (Last Week)",
            "Surfaces fast-moving startups using Lever/Ashby ATS in India & Remote.",
            "https://www.google.com/search?q=(site:jobs.lever.co+OR+site:jobs.ashbyhq.com)+(%22India%22+OR+%22Remote%22)+%22intern%22+(%22AI%22+OR+%22Python%22+OR+%22Data%22+OR+%22Software%22)&tbs=qdr:w",
        ),
        (
            "Wellfound (AngelList): India Tech Interns",
            "Early-stage funded Indian startups often post on Wellfound before LinkedIn.",
            "https://wellfound.com/role/l/software-engineer-intern/india",
        ),
        (
            "Cuvette Tech: Guaranteed Tech Internships (India)",
            "Dedicated Indian fresher/intern platform for Python, Data & Web roles.",
            "https://cuvette.tech/app/student/jobs/internships",
        ),
        (
            "AICTE National Internship Portal",
            "Verified corporate & government technical internships for B.E. students.",
            "https://internship.aicte-india.org/",
        ),
    ]

    for r_idx, (tactic, why, url) in enumerate(tactics, start=2):
        c1 = ws.cell(row=r_idx, column=1, value=tactic)
        c2 = ws.cell(row=r_idx, column=2, value=why)
        c3 = ws.cell(row=r_idx, column=3, value=url)
        for c in (c1, c2, c3):
            c.border = BORDER
            c.font = BODY_FONT
            c.alignment = Alignment(vertical="center", wrap_text=True)
        c1.font = Font(color="0F172A", bold=True, size=9.5, name="Calibri")
        c3.hyperlink = url
        c3.font = LINK_FONT
        ws.row_dimensions[r_idx].height = 28

    ws.freeze_panes = "A2"


def _populate_naukri_sheet(ws) -> None:
    ws.views.sheetView[0].showGridLines = True
    headers = [
        ("Role / Skill Search", 34),
        ("Tier", 28),
        ("Naukri Direct Link (0 Yr Exp · Last 24h · All India)", 74),
    ]
    for idx, (title, width) in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=idx, value=title)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = BORDER
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.row_dimensions[1].height = 26

    searches = [
        ("AI / ML Intern (0 Yr, 24h)", "Tier 1 - AI/ML & Data", "https://www.naukri.com/ai-ml-intern-jobs?experience=0&jobAge=1"),
        ("Machine Learning Fresher (0 Yr, 24h)", "Tier 1 - AI/ML & Data", "https://www.naukri.com/machine-learning-fresher-jobs?experience=0&jobAge=1"),
        ("Data Science Intern / Fresher (0 Yr, 24h)", "Tier 1 - AI/ML & Data", "https://www.naukri.com/data-science-fresher-jobs?experience=0&jobAge=1"),
        ("Data Analyst Intern / Fresher (0 Yr, 24h)", "Tier 1 - AI/ML & Data", "https://www.naukri.com/data-analyst-fresher-jobs?experience=0&jobAge=1"),
        ("Python Developer Fresher (0 Yr, 24h)", "Tier 1 - AI/ML & Data", "https://www.naukri.com/python-developer-fresher-jobs?experience=0&jobAge=1"),
        ("GenAI / LLM Intern (0 Yr, 24h)", "Tier 1 - AI/ML & Data", "https://www.naukri.com/generative-ai-intern-jobs?experience=0&jobAge=1"),
        ("Salesforce Agentforce / AI (0 Yr, 24h)", "Tier 2 - Salesforce Agentforce", "https://www.naukri.com/salesforce-agentforce-jobs?experience=0&jobAge=1"),
        ("Salesforce Developer Fresher (0 Yr, 24h)", "Tier 2 - Salesforce Agentforce", "https://www.naukri.com/salesforce-developer-fresher-jobs?experience=0&jobAge=1"),
        ("React / Next.js Fresher (0 Yr, 24h)", "Tier 3 - Web & Software", "https://www.naukri.com/react-js-fresher-jobs?experience=0&jobAge=1"),
        ("Full Stack Developer Fresher (0 Yr, 24h)", "Tier 3 - Web & Software", "https://www.naukri.com/full-stack-developer-fresher-jobs?experience=0&jobAge=1"),
    ]
    for r_idx, (label, tier, url) in enumerate(searches, start=2):
        c1 = ws.cell(row=r_idx, column=1, value=label)
        c2 = ws.cell(row=r_idx, column=2, value=tier)
        c3 = ws.cell(row=r_idx, column=3, value=url)
        for c in (c1, c2, c3):
            c.border = BORDER
            c.font = BODY_FONT
            c.alignment = Alignment(vertical="center")
        c3.hyperlink = url
        c3.font = LINK_FONT
        ws.row_dimensions[r_idx].height = 22

    ws.freeze_panes = "A2"


def _write_email_markdown(
    cfg: dict[str, Any],
    excel_path: Path,
    new_rows: list[dict[str, Any]],
    stats: dict[str, Any],
    generated_at: str,
) -> Path:
    md_path = REPORTS_DIR / "latest_email_body.md"
    top_rows = sorted(new_rows, key=lambda x: (-int(x.get("match_score", 0)), x.get("company", "")))[:12]
    email_count = sum(1 for r in new_rows if r.get("public_email") and r.get("public_email") != "Apply via portal")

    lines = [
        f"Hi,",
        "",
        f"Here is your **Maharashtra Fresher & Internship Digest** generated on **{generated_at}**.",
        "",
        f"- **New openings in this run:** {len(new_rows)}",
        f"- **New listings with a public HR/contact email:** {email_count}",
        f"- **Total tracked openings (all runs):** {stats.get('total', 0)}",
        f"- **Attached Excel file:** `{excel_path.name}` (tabs: Summary, New Openings, All Tracked, LinkedIn Hashtags, Naukri 24h Links, Tactics & X-Ray)",
        "",
    ]

    if top_rows:
        lines.append("### Top New Matches")
        lines.append("")
        for item in top_rows:
            email_note = (
                f"Email: `{item['public_email']}`"
                if item.get("public_email") and item["public_email"] != "Apply via portal"
                else "Apply via portal"
            )
            lines.append(
                f"- **[{item['match_label']} · {item['match_score']}] {item['role_title']}** — "
                f"{item['company']} ({item['location']} · {item['mode'] or 'Mode N/A'}) | "
                f"{item['source']} | {email_note} | [Apply]({item['apply_link']})"
            )
    else:
        lines.append("No brand-new openings were added since the last run. The full tracked sheet is still attached for review.")

    lines.extend([
        "",
        "---",
        "*Generated automatically by your Maharashtra Job Finder MCP system.*",
    ])
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path


def export_excel(only_latest_run: bool = False) -> dict[str, Any]:
    init_db()
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    ts = now_ist()
    stamp = ts.strftime("%Y-%m-%d_%H%M")
    generated_at = ts.strftime("%Y-%m-%d %H:%M IST")

    with get_conn() as conn:
        last_run = conn.execute("SELECT id FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        latest_run_id = last_run["id"] if last_run else None
        if latest_run_id:
            new_rows = [
                dict(r) for r in conn.execute(
                    "SELECT * FROM jobs WHERE run_id = ? ORDER BY match_score DESC, company ASC",
                    (latest_run_id,),
                ).fetchall()
            ]
        else:
            new_rows = []
        all_rows = [
            dict(r) for r in conn.execute(
                "SELECT * FROM jobs WHERE status != 'Ignored' ORDER BY date_found DESC, match_score DESC"
            ).fetchall()
        ]

    if only_latest_run:
        all_rows = new_rows

    stats = get_stats()
    wb = Workbook()

    ws_sum = wb.active
    ws_sum.title = "Summary"
    _populate_summary_sheet(ws_sum, cfg, stats, len(new_rows), generated_at)

    ws_new = wb.create_sheet("New Openings")
    _populate_job_sheet(ws_new, new_rows)

    ws_all = wb.create_sheet("All Tracked")
    _populate_job_sheet(ws_all, all_rows)

    ws_tags = wb.create_sheet("LinkedIn Hashtags")
    _populate_hashtag_sheet(ws_tags, cfg)

    ws_naukri = wb.create_sheet("Naukri 24h Links")
    _populate_naukri_sheet(ws_naukri)

    ws_tactics = wb.create_sheet("Tactics & X-Ray")
    _populate_tactics_sheet(ws_tactics)

    excel_path = REPORTS_DIR / f"maharashtra_fresher_jobs_{stamp}.xlsx"
    wb.save(str(excel_path))

    # Also update a stable latest copy for easy browsing
    latest_copy = REPORTS_DIR / "latest_maharashtra_fresher_jobs.xlsx"
    wb.save(str(latest_copy))

    md_path = _write_email_markdown(cfg, excel_path, new_rows, stats, generated_at)
    record_excel_path(latest_run_id, str(excel_path))

    recipients = cfg.get("email", {}).get("recipients", [])
    subject_prefix = cfg.get("email", {}).get("subject_prefix", "[MH Fresher Jobs]")
    subject = f"{subject_prefix} {len(new_rows)} New Openings - {ts.strftime('%d %b %Y %I:%M %p IST')}"

    return {
        "excel_path": str(excel_path),
        "latest_copy_path": str(latest_copy),
        "email_body_path": str(md_path),
        "subject": subject,
        "recipients": recipients,
        "new_count": len(new_rows),
        "total_count": len(all_rows),
        "generated_at": generated_at,
    }
