from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent

from db import (
    BASE_DIR,
    get_stats,
    init_db,
    list_jobs as db_list_jobs,
    load_config,
    save_config,
    update_job_status as db_update_job_status,
    upsert_jobs as db_upsert_jobs,
)
from email_send import send_via_smtp
from excel_export import export_excel as do_export_excel

init_db()

mcp = MCPServer("mh-job-finder")

APP_URI = "ui://job-tracker/app.html"
DEFAULT_HTML_PATH = BASE_DIR / "ui" / "dist" / "app.html"

INLINE_META = {"ui": {"resourceUri": APP_URI}}
PANE_META = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "MH Job Finder"},
            {"type": "global", "title": "MH Job Finder"},
        ]
    },
}
APP_ONLY_META = {"ui": {"visibility": ["app"]}}


def _dashboard_payload(limit: int = 300) -> dict[str, Any]:
    return {
        "jobs": db_list_jobs(limit=limit),
        "stats": get_stats(),
        "config": load_config(),
    }


def _ui_result(summary: str, payload: dict[str, Any]) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=summary)],
        structuredContent=payload,
    )


@mcp.resource(
    APP_URI,
    name="MH Job Finder App",
    description="Interactive dashboard for Maharashtra fresher & internship openings",
    mime_type="text/html;profile=mcp-app",
    meta={"ui": {"prefersBorder": False}},
)
def app_html() -> str:
    html_path = Path(os.environ.get("JOB_MCP_APP_HTML", str(DEFAULT_HTML_PATH)))
    if not html_path.exists():
        return (
            "<!doctype html><html><body style='font-family:system-ui;padding:24px'>"
            "<h3>MH Job Finder UI not built yet</h3>"
            "<p>Run <code>npm run build</code> inside <code>d:\\A_JOB_MCP\\ui</code>.</p>"
            "</body></html>"
        )
    return html_path.read_text(encoding="utf-8")


@mcp.tool(
    name="open_job_tracker",
    title="MH Job Finder",
    description="Open the interactive MH Job Finder dashboard to browse, filter, track, and export Maharashtra fresher & internship openings.",
    meta=PANE_META,
)
def open_job_tracker(status: str = "All", tier: str = "All") -> CallToolResult:
    payload = _dashboard_payload()
    stats = payload["stats"]
    summary = (
        f"MH Job Finder ready — {stats['total']} tracked openings "
        f"({stats['with_email']} with public email, "
        f"{stats.get('by_match', {}).get('High', 0)} high match)."
    )
    return _ui_result(summary, payload)


@mcp.tool(
    name="get_search_config",
    title="Get Search Config",
    description="Return the current candidate profile, tiered roles, Maharashtra locations, search URLs, recipients, and schedule.",
)
def get_search_config() -> str:
    return json.dumps(load_config(), indent=2)


@mcp.tool(
    name="list_jobs",
    title="List Tracked Jobs",
    description="Filter and list tracked Maharashtra fresher and internship openings from the local SQLite database.",
    meta=INLINE_META,
)
def list_jobs(
    status: str = "All",
    tier: str = "All",
    source: str = "All",
    search: str = "",
    has_email: bool = False,
    limit: int = 100,
) -> CallToolResult:
    jobs = db_list_jobs(status=status, tier=tier, source=source, search=search, has_email=has_email, limit=limit)
    payload = {
        "jobs": jobs,
        "stats": get_stats(),
        "config": load_config(),
    }
    return _ui_result(f"Found {len(jobs)} matching openings.", payload)


@mcp.tool(
    name="upsert_jobs",
    title="Upsert Discovered Jobs",
    description="Score, deduplicate, and save newly discovered job/internship openings. Each item needs role_title, company, apply_link, source.",
)
def upsert_jobs(jobs: list[dict[str, Any]], source_note: str = "mcp-scan") -> str:
    return json.dumps(db_upsert_jobs(jobs, source_note=source_note), indent=2)


@mcp.tool(
    name="update_job_status",
    title="Update Job Status",
    description="Update an opening's status (New, Saved, Applied, Ignored) and optional notes.",
)
def update_job_status(job_key: str, status: str, notes: str = "") -> str:
    row = db_update_job_status(job_key, status, notes=notes if notes else None)
    return json.dumps(row, indent=2)


@mcp.tool(
    name="export_excel",
    title="Export Excel Digest",
    description="Generate a formatted .xlsx workbook (Summary, New Openings, All Tracked) and email body markdown in d:\\A_JOB_MCP\\reports.",
)
def export_excel(only_latest_run: bool = False) -> str:
    return json.dumps(do_export_excel(only_latest_run=only_latest_run), indent=2)


@mcp.tool(
    name="get_stats",
    title="Get Job Stats",
    description="Return counts by match quality, tier, source, status, public emails, and last run details.",
)
def get_stats_tool() -> str:
    return json.dumps(get_stats(), indent=2)


@mcp.tool(
    name="send_excel_smtp",
    title="Send Excel via SMTP",
    description="Optionally send the exported Excel report via SMTP if SMTP_USER and SMTP_APP_PASSWORD are set in d:\\A_JOB_MCP\\.env.",
)
def send_excel_smtp(excel_path: str, body_md_path: str, subject: str) -> str:
    return json.dumps(send_via_smtp(excel_path, body_md_path, subject), indent=2)


# --- App-only tools (callable only by the MCP App UI) ---

@mcp.tool(name="app_get_dashboard", meta=APP_ONLY_META)
def app_get_dashboard() -> CallToolResult:
    payload = _dashboard_payload()
    return _ui_result("Dashboard data loaded.", payload)


@mcp.tool(name="app_update_status", meta=APP_ONLY_META)
def app_update_status(job_key: str, status: str, notes: str = "") -> CallToolResult:
    row = db_update_job_status(job_key, status, notes=notes if notes else None)
    return _ui_result(f"Updated {job_key} to {status}.", {"job": row})


@mcp.tool(name="app_save_config", meta=APP_ONLY_META)
def app_save_config(
    recipients: list[str] | None = None,
    custom_company_urls: list[str] | None = None,
    include_unpaid: bool | None = None,
    sender_mode: str | None = None,
    freshness_hours: int | None = None,
) -> CallToolResult:
    cfg = load_config()
    if recipients is not None:
        cfg.setdefault("email", {})["recipients"] = [r.strip() for r in recipients if r.strip()]
    if sender_mode in ("gmail_draft", "smtp_auto"):
        cfg.setdefault("email", {})["sender_mode"] = sender_mode
    if custom_company_urls is not None:
        cfg["custom_company_urls"] = [u.strip() for u in custom_company_urls if u.strip()]
    if include_unpaid is not None:
        cfg.setdefault("filters", {})["include_unpaid"] = bool(include_unpaid)
    if freshness_hours is not None and freshness_hours > 0:
        cfg.setdefault("filters", {})["freshness_hours"] = int(freshness_hours)
    save_config(cfg)
    return _ui_result("Configuration saved.", _dashboard_payload())


@mcp.tool(name="app_export_excel", meta=APP_ONLY_META)
def app_export_excel() -> CallToolResult:
    res = do_export_excel()
    return _ui_result(f"Exported {res['excel_path']}", res)


if __name__ == "__main__":
    mcp.run(transport="stdio")
