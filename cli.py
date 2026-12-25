from __future__ import annotations

import argparse
import json
from pathlib import Path

from db import get_stats, init_db, list_jobs, load_config, upsert_jobs
from email_send import send_via_smtp
from excel_export import export_excel


def main() -> None:
    parser = argparse.ArgumentParser(description="Maharashtra Fresher Job Finder CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="Initialize database")
    sub.add_parser("stats", help="Print database statistics as JSON")
    sub.add_parser("config", help="Print current search config")

    p_list = sub.add_parser("list", help="List tracked jobs")
    p_list.add_argument("--status", default="")
    p_list.add_argument("--tier", default="")
    p_list.add_argument("--limit", type=int, default=50)

    p_upsert = sub.add_parser("upsert", help="Insert/dedupe jobs from a JSON file")
    p_upsert.add_argument("--file", required=True, help="Path to JSON array of job objects")
    p_upsert.add_argument("--note", default="scheduled-scan")

    p_export = sub.add_parser("export", help="Generate formatted Excel workbook + email body")
    p_export.add_argument("--only-latest", action="store_true")

    p_scrape = sub.add_parser("scrape", help="Live scrape public LinkedIn Jobs, Internshala, Unstop, and custom company URLs")
    p_scrape.add_argument("--no-details", action="store_true", help="Skip fetching LinkedIn job detail pages for emails")

    p_smtp = sub.add_parser("send-smtp", help="Send latest Excel via SMTP if .env is configured")
    p_smtp.add_argument("--excel", required=True)
    p_smtp.add_argument("--body", required=True)
    p_smtp.add_argument("--subject", required=True)

    p_digest = sub.add_parser("run-digest", help="Scrape (<=24h All-India), export Excel, and send via SMTP")
    p_digest.add_argument("--all-tracked", action="store_true", help="Include all tracked rows instead of only latest run")
    p_digest.add_argument("--skip-email", action="store_true", help="Run scrape + export without sending email")

    args = parser.parse_args()

    if args.cmd == "init":
        init_db()
        print(json.dumps({"ok": True}))
    elif args.cmd == "stats":
        print(json.dumps(get_stats(), indent=2))
    elif args.cmd == "config":
        print(json.dumps(load_config(), indent=2))
    elif args.cmd == "list":
        print(json.dumps(list_jobs(status=args.status, tier=args.tier, limit=args.limit), indent=2))
    elif args.cmd == "upsert":
        raw = json.loads(Path(args.file).read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "jobs" in raw:
            raw = raw["jobs"]
        res = upsert_jobs(raw, source_note=args.note)
        print(json.dumps(res, indent=2))
    elif args.cmd == "export":
        print(json.dumps(export_excel(only_latest_run=args.only_latest), indent=2))
    elif args.cmd == "scrape":
        from scraper import run_all_scrapers
        print(json.dumps(run_all_scrapers(fetch_linkedin_details=not args.no_details), indent=2))
    elif args.cmd == "send-smtp":
        print(json.dumps(send_via_smtp(args.excel, args.body, args.subject), indent=2))
    elif args.cmd == "run-digest":
        from scraper import run_all_scrapers
        scrape_res = run_all_scrapers()
        export_res = export_excel(only_latest_run=not args.all_tracked)
        if args.skip_email:
            email_res = {"sent": False, "reason": "Skipped (--skip-email)"}
        else:
            email_res = send_via_smtp(
                export_res["excel_path"],
                export_res["email_body_path"],
                export_res["subject"],
            )
            if not email_res.get("sent"):
                print(json.dumps({"scrape": scrape_res, "export": export_res, "email": email_res}, indent=2))
                raise SystemExit(1)
        print(json.dumps({"scrape": scrape_res, "export": export_res, "email": email_res}, indent=2))


if __name__ == "__main__":
    main()
