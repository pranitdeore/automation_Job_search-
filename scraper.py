from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote_plus, urljoin

import requests
from bs4 import BeautifulSoup

from db import IST, extract_public_emails, load_config, upsert_jobs

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# All-India queries (last 24 hours enforced via f_TPR=r86400 + date verification)
# Tuple: (keyword, location, filter_param)
LINKEDIN_QUERIES = [
    ("AI ML Intern", "India", "f_E=1%2C2"),
    ("Generative AI Intern", "India", "f_JT=I"),
    ("AI Intern", "India", "f_JT=I"),
    ("Machine Learning Intern", "India", "f_E=1%2C2"),
    ("Data Science Intern", "India", "f_E=1%2C2"),
    ("Data Science Fresher", "India", "f_E=1%2C2"),
    ("Data Analyst Intern", "India", "f_E=1%2C2"),
    ("Data Analyst Fresher", "India", "f_E=1%2C2"),
    ("Python Developer Intern", "India", "f_JT=I"),
    ("Software Engineer Intern", "India", "f_JT=I"),
    ("Software Intern", "India", "f_JT=I"),
    ("Software Developer Fresher", "India", "f_E=1%2C2"),
    ("Backend Intern", "India", "f_JT=I"),
    ("Frontend Intern", "India", "f_JT=I"),
    ("React Intern", "India", "f_JT=I"),
    ("Next.js Intern", "India", "f_E=1%2C2"),
    ("Full Stack Intern", "India", "f_JT=I"),
    ("Salesforce Agentforce", "India", "f_E=1%2C2"),
    ("Salesforce Intern", "India", "f_E=1%2C2"),
    ("Graduate Engineer Trainee", "India", "f_E=1%2C2"),
    ("Intern", "Pune", "f_JT=I"),
    ("Intern", "Mumbai", "f_JT=I"),
    ("Intern", "Bengaluru", "f_JT=I"),
]

# All-India Internshala pages (filtered strictly to <=24h posted badges)
INTERNSHALA_URLS = [
    "https://internshala.com/internships/computer-science-internship/",
    "https://internshala.com/internships/data-science,machine-learning,python-django,artificial-intelligence-internship/",
    "https://internshala.com/internships/software-development,backend-development-internship/",
    "https://internshala.com/internships/analytics,business-analytics-internship/",
    "https://internshala.com/internships/work-from-home-data-science,machine-learning,artificial-intelligence,python-django-internships/",
    "https://internshala.com/internships/work-from-home-web-development,full-stack-development,software-development-internships/",
    "https://internshala.com/internships/front-end-development,web-development,full-stack-development-internship/",
    "https://internshala.com/jobs/fresher-data-science,machine-learning,python-developer-jobs/",
    "https://internshala.com/jobs/fresher-software-development,web-development,full-stack-development-jobs/",
]

# All-India Unstop public API queries (filtered strictly to <=24h start_date/updated_at)
UNSTOP_QUERIES = [
    ("internships", "machine learning"),
    ("internships", "data science"),
    ("internships", "artificial intelligence"),
    ("internships", "generative ai"),
    ("internships", "data analytics"),
    ("internships", "python"),
    ("internships", "software"),
    ("internships", "web development"),
    ("internships", "react"),
    ("internships", "salesforce"),
    ("jobs", "data analyst"),
    ("jobs", "python"),
    ("jobs", "software developer"),
]

REMOTIVE_CATEGORIES = ["data", "software-dev"]

JOBICY_TAGS = ["python", "data", "ai", "machine-learning", "react"]

HIMALAYAS_TECH_KEYWORDS = (
    "intern", "junior", "entry", "graduate", "trainee", "python",
    "ai", "ml", "machine learning", "data", "analytics", "react",
    "next", "frontend", "backend", "full stack", "fullstack",
    "salesforce", "agentic", "llm", "software", "developer",
)

FRESHERSWORLD_URLS = [
    "https://www.freshersworld.com/jobs/jobsearch/python-jobs-for-freshers",
    "https://www.freshersworld.com/jobs/jobsearch/data-science-jobs-for-freshers",
    "https://www.freshersworld.com/jobs/jobsearch/machine-learning-jobs-for-freshers",
    "https://www.freshersworld.com/jobs/jobsearch/artificial-intelligence-jobs-for-freshers",
    "https://www.freshersworld.com/jobs/jobsearch/react-js-jobs-for-freshers",
]


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _is_within_24h_date(date_str: str) -> bool:
    """Return True if an ISO date or datetime string is within the last 24h (or same IST day/yesterday for date-only)."""
    raw = (date_str or "").strip()
    if not raw:
        return False
    now_ist = datetime.now(IST)
    try:
        if len(raw) == 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
            d = datetime.strptime(raw, "%Y-%m-%d").date()
            return (now_ist.date() - d).days <= 1 and d <= now_ist.date()
        normalized = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_hours = (_now_utc() - dt.astimezone(timezone.utc)).total_seconds() / 3600.0
        return -1 <= age_hours <= 24.5
    except Exception:
        return False


def _is_within_24h_text(label: str) -> bool:
    """Return True if a relative posted badge like 'Today', 'Just now', '3 hours ago', '1 day ago' is <=24h."""
    t = (label or "").strip().lower()
    if not t:
        return False
    # Reject anything explicitly 2+ days or weeks/months old
    if any(bad in t for bad in ("week", "month", "year")):
        return False
    m_days = re.search(r"(\d+)\s*day", t)
    if m_days:
        return int(m_days.group(1)) <= 1
    if any(ok in t for ok in ("today", "just now", "few hour", "hour", "minute", "few second", "active", "posted today")):
        return True
    return False


def _infer_mode(text: str) -> str:
    t = (text or "").lower()
    if "work from home" in t or "remote" in t or "wfh" in t:
        return "Remote"
    if "hybrid" in t:
        return "Hybrid"
    return "On-site"


def _infer_job_type(title: str, default: str = "Internship") -> str:
    t = (title or "").lower()
    if "intern" in t:
        return "Internship"
    if "trainee" in t or "apprentice" in t:
        return "Trainee"
    return default


def _fetch_linkedin_detail(job_id: str) -> tuple[str, str]:
    """Fetch public LinkedIn guest job detail for public HR emails and snippet."""
    url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return "Apply via portal", ""
        soup = BeautifulSoup(r.text, "html.parser")
        desc_el = soup.select_one(".show-more-less-html__markup, .description__text")
        desc_text = desc_el.get_text(" ", strip=True) if desc_el else ""
        emails = extract_public_emails(desc_text)
        pub_email = ", ".join(emails[:2]) if emails else "Apply via portal"
        return pub_email, desc_text[:280]
    except Exception:
        return "Apply via portal", ""


def scrape_linkedin(max_per_query: int = 15, fetch_details: bool = True) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    status_info: dict[str, Any] = {"fetched": 0, "skipped_older_24h": 0, "blocked_queries": 0}
    session = requests.Session()

    for kw, loc, filt in LINKEDIN_QUERIES:
        # f_TPR=r86400 = strictly last 24 hours on LinkedIn Jobs
        url = (
            "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
            f"?keywords={quote_plus(kw)}&location={quote_plus(loc)}&f_TPR=r86400&{filt}"
        )
        try:
            r = session.get(url, headers=HEADERS, timeout=15)
            if r.status_code == 429:
                time.sleep(2.5)
                r = session.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                status_info["blocked_queries"] += 1
                time.sleep(0.8)
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            cards = soup.select("li")[:max_per_query]
            for card in cards:
                link_el = card.select_one("a.base-card__full-link")
                title_el = card.select_one(".base-search-card__title")
                comp_el = card.select_one(".base-search-card__subtitle")
                loc_el = card.select_one(".job-search-card__location")
                time_el = card.select_one("time")

                if not (link_el and title_el and comp_el):
                    continue
                posted = time_el.get("datetime", "") if time_el else ""
                posted_label = time_el.get_text(" ", strip=True) if time_el else ""
                if posted and not _is_within_24h_date(posted):
                    status_info["skipped_older_24h"] += 1
                    continue
                if not posted and not _is_within_24h_text(posted_label):
                    status_info["skipped_older_24h"] += 1
                    continue

                href = (link_el.get("href") or "").split("?")[0].strip()
                m = re.search(r"-(\d{6,})(?:/|$)", href) or re.search(r"/view/(\d{6,})", href)
                job_id = m.group(1) if m else ""
                if not job_id or job_id in seen_ids:
                    continue
                seen_ids.add(job_id)

                role_title = title_el.get_text(strip=True)
                company = comp_el.get_text(strip=True)
                location = loc_el.get_text(strip=True) if loc_el else loc
                canonical = f"https://www.linkedin.com/jobs/view/{job_id}/"

                pub_email = "Apply via portal"
                snippet = ""
                if fetch_details and len(jobs) < 70:
                    pub_email, snippet = _fetch_linkedin_detail(job_id)
                    time.sleep(0.28)

                mode = _infer_mode(f"{location} {role_title} {snippet}")
                jobs.append({
                    "role_title": role_title,
                    "company": company,
                    "source": "LinkedIn Jobs",
                    "job_type": _infer_job_type(role_title, "Internship" if "f_JT=I" in filt else "Job"),
                    "location": location,
                    "mode": mode,
                    "eligibility": "Entry-level / Intern (<=24h)",
                    "stipend_ctc": "",
                    "posted_date": posted or posted_label,
                    "deadline": "",
                    "public_email": pub_email,
                    "apply_link": canonical,
                    "notes": snippet[:180] if snippet else f"LinkedIn 24h query: {kw} ({loc})",
                })
        except Exception:
            status_info["blocked_queries"] += 1
        time.sleep(0.75)

    status_info["fetched"] = len(jobs)
    return jobs, status_info


def scrape_internshala(max_per_url: int = 45) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    status_info: dict[str, Any] = {"fetched": 0, "skipped_older_24h": 0, "blocked_urls": 0}

    for url in INTERNSHALA_URLS:
        is_job_page = "/jobs/" in url
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                status_info["blocked_urls"] += 1
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            cards = soup.select(".individual_internship")[:max_per_url]
            for card in cards:
                title_el = card.select_one("a.job-title-href, .job-internship-name a, h3 a, .job-internship-name")
                comp_el = card.select_one(".company-name, .company_name a, p.company-name")
                if not title_el or not comp_el:
                    continue

                posted_el = card.select_one(".status-success, .status-inactive, .detail-row-2 .status-info, .status-li")
                posted_label = posted_el.get_text(" ", strip=True) if posted_el else ""
                # Strictly keep only <=24h badges (Today / Few hours ago / Just now / 1 day ago)
                if not _is_within_24h_text(posted_label):
                    status_info["skipped_older_24h"] += 1
                    continue

                href = ""
                if title_el.name == "a":
                    href = title_el.get("href", "")
                else:
                    a_tag = card.select_one("a.job-title-href, h3 a, a[href*='/detail/']")
                    if a_tag:
                        href = a_tag.get("href", "")
                if not href:
                    continue
                full_url = urljoin("https://internshala.com", href).split("?")[0]
                if full_url in seen_urls:
                    continue
                seen_urls.add(full_url)

                role_title = title_el.get_text(" ", strip=True)
                company = comp_el.get_text(" ", strip=True)
                loc_el = card.select_one(".locations, .location_link")
                location = loc_el.get_text(" ", strip=True) if loc_el else ("Remote (India)" if "work-from-home" in url else "India")
                stipend_el = card.select_one(".stipend")
                stipend = stipend_el.get_text(" ", strip=True) if stipend_el else ""
                mode = "Remote" if ("work from home" in location.lower() or "work-from-home" in url) else _infer_mode(location)

                jobs.append({
                    "role_title": role_title,
                    "company": company,
                    "source": "Internshala",
                    "job_type": "Job" if is_job_page else "Internship",
                    "location": location,
                    "mode": mode,
                    "eligibility": "Fresher / Students (<=24h)",
                    "stipend_ctc": stipend,
                    "posted_date": posted_label,
                    "deadline": "",
                    "public_email": "Apply via portal",
                    "apply_link": full_url,
                    "notes": f"Internshala <=24h ({mode})",
                })
        except Exception:
            status_info["blocked_urls"] += 1
        time.sleep(0.25)

    status_info["fetched"] = len(jobs)
    return jobs, status_info


def scrape_unstop(max_per_query: int = 20) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    status_info: dict[str, Any] = {"fetched": 0, "skipped_older_24h": 0, "blocked_queries": 0}

    for opp_type, term in UNSTOP_QUERIES:
        url = (
            f"https://unstop.com/api/public/opportunity/search-result"
            f"?opportunity={opp_type}&per_page={max_per_query}&oppstatus=open&searchTerm={quote_plus(term)}"
        )
        try:
            r = requests.get(url, headers={**HEADERS, "Accept": "application/json"}, timeout=15)
            if r.status_code != 200:
                status_info["blocked_queries"] += 1
                continue
            payload = r.json()
            items = payload.get("data", {}).get("data", []) if isinstance(payload, dict) else []
            for item in items:
                raw_date = str(item.get("start_date") or item.get("updated_at") or "").strip()
                if not _is_within_24h_date(raw_date):
                    status_info["skipped_older_24h"] += 1
                    continue

                title = str(item.get("title", "")).strip()
                org = item.get("organisation") or {}
                company = str(org.get("name", "")).strip() or "See Unstop"
                public_url = str(item.get("public_url", "")).strip()
                if not title or not public_url:
                    continue
                full_url = f"https://unstop.com/{public_url.lstrip('/')}"
                if full_url in seen_urls:
                    continue
                seen_urls.add(full_url)

                jd = item.get("jobDetail") or {}
                locs = jd.get("locations") or []
                loc_str = ", ".join(str(x) for x in locs if x) if isinstance(locs, list) else str(locs)
                if not loc_str:
                    loc_str = "Remote / India"
                mode_raw = str(jd.get("work_type") or jd.get("type") or "").lower()
                mode = (
                    "Remote"
                    if "wfh" in mode_raw or "remote" in mode_raw or "remote" in loc_str.lower()
                    else ("Hybrid" if "hybrid" in mode_raw else "On-site")
                )

                min_s = jd.get("min_salary") or jd.get("min_stipend")
                max_s = jd.get("max_salary") or jd.get("max_stipend")
                stipend = f"₹{min_s or '?'} - ₹{max_s or '?'}" if (min_s or max_s) else ""
                regn = item.get("regnRequirements") or {}
                deadline = str(regn.get("end_regn_dt") or "")[:10]

                jobs.append({
                    "role_title": title,
                    "company": company,
                    "source": "Unstop",
                    "job_type": "Internship" if opp_type == "internships" else "Job",
                    "location": loc_str,
                    "mode": mode,
                    "eligibility": "Students / Freshers (<=24h)",
                    "stipend_ctc": stipend,
                    "posted_date": raw_date[:10],
                    "deadline": deadline,
                    "public_email": "Apply via portal",
                    "apply_link": full_url,
                    "notes": f"Unstop <=24h query: {term}",
                })
        except Exception:
            status_info["blocked_queries"] += 1
        time.sleep(0.25)

    status_info["fetched"] = len(jobs)
    return jobs, status_info


def scrape_remotive() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    info = {"fetched": 0, "skipped_older_24h": 0, "blocked": 0}
    tech_kw = (
        "ai", "ml", "machine learning", "data", "python", "analytics",
        "react", "next", "typescript", "full stack", "fullstack", "frontend",
        "salesforce", "agentforce", "software", "intern", "junior", "graduate",
    )

    for cat in REMOTIVE_CATEGORIES:
        url = f"https://remotive.com/api/remote-jobs?category={cat}&limit=40"
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                info["blocked"] += 1
                continue
            for item in r.json().get("jobs", []):
                pub = str(item.get("publication_date") or "").strip()
                if not _is_within_24h_date(pub):
                    info["skipped_older_24h"] += 1
                    continue
                loc = str(item.get("candidate_required_location") or "").strip()
                loc_low = loc.lower()
                if not any(ok in loc_low for ok in ("india", "worldwide", "anywhere", "apac", "global")):
                    continue
                title = str(item.get("title") or "").strip()
                if not any(k in title.lower() for k in tech_kw):
                    continue
                link = str(item.get("url") or "").strip()
                if not link or link in seen_urls:
                    continue
                seen_urls.add(link)
                desc = BeautifulSoup(str(item.get("description") or ""), "html.parser").get_text(" ", strip=True)
                emails = extract_public_emails(desc)
                jobs.append({
                    "role_title": title,
                    "company": str(item.get("company_name") or "").strip(),
                    "source": "Remotive",
                    "job_type": _infer_job_type(title, str(item.get("job_type") or "Job")),
                    "location": f"Remote ({loc})",
                    "mode": "Remote",
                    "eligibility": "Remote / Check listing (<=24h)",
                    "stipend_ctc": str(item.get("salary") or "").strip(),
                    "posted_date": pub[:10],
                    "deadline": "",
                    "public_email": ", ".join(emails[:2]) if emails else "Apply via portal",
                    "apply_link": link,
                    "notes": f"Remotive <=24h ({cat})",
                })
        except Exception:
            info["blocked"] += 1
        time.sleep(0.25)

    info["fetched"] = len(jobs)
    return jobs, info


def scrape_jobicy() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    info = {"fetched": 0, "skipped_older_24h": 0, "blocked": 0}

    for tag in JOBICY_TAGS:
        url = f"https://jobicy.com/api/v2/remote-jobs?count=25&tag={quote_plus(tag)}"
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                info["blocked"] += 1
                continue
            for item in r.json().get("jobs", []):
                pub = str(item.get("pubDate") or "").strip()
                if not _is_within_24h_date(pub):
                    info["skipped_older_24h"] += 1
                    continue
                geo = str(item.get("jobGeo") or "").strip()
                geo_low = geo.lower()
                if geo_low and not any(ok in geo_low for ok in ("india", "worldwide", "anywhere", "apac", "global")):
                    continue
                title = str(item.get("jobTitle") or "").strip()
                link = str(item.get("url") or "").strip()
                if not title or not link or link in seen_urls:
                    continue
                seen_urls.add(link)
                desc = BeautifulSoup(str(item.get("jobDescription") or ""), "html.parser").get_text(" ", strip=True)
                emails = extract_public_emails(desc)
                lvl = str(item.get("jobLevel") or "Entry/Remote").strip()
                jobs.append({
                    "role_title": title,
                    "company": str(item.get("companyName") or "").strip(),
                    "source": "Jobicy",
                    "job_type": _infer_job_type(title, "Job"),
                    "location": f"Remote ({geo or 'Anywhere'})",
                    "mode": "Remote",
                    "eligibility": f"{lvl} (<=24h)",
                    "stipend_ctc": "",
                    "posted_date": pub[:10],
                    "deadline": str(item.get("expiryDate") or "")[:10],
                    "public_email": ", ".join(emails[:2]) if emails else "Apply via portal",
                    "apply_link": link,
                    "notes": f"Jobicy <=24h tag: {tag}",
                })
        except Exception:
            info["blocked"] += 1
        time.sleep(0.25)

    info["fetched"] = len(jobs)
    return jobs, info


def scrape_himalayas() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    info = {"fetched": 0, "skipped_older_24h": 0, "blocked": 0}
    now_ts = _now_utc().timestamp()

    try:
        r = requests.get("https://himalayas.app/jobs/api?limit=50", headers=HEADERS, timeout=15)
        if r.status_code != 200:
            info["blocked"] += 1
            return jobs, info
        for item in r.json().get("jobs", []):
            pub_raw = item.get("pubDate")
            try:
                pub_ts = float(pub_raw)
                if (now_ts - pub_ts) / 3600.0 > 24.5:
                    info["skipped_older_24h"] += 1
                    continue
                pub_str = datetime.fromtimestamp(pub_ts, tz=IST).strftime("%Y-%m-%d")
            except Exception:
                info["skipped_older_24h"] += 1
                continue

            locs = item.get("locationRestrictions") or []
            loc_str = ", ".join(str(x) for x in locs if x)
            if loc_str and not any(ok in loc_str.lower() for ok in ("india", "worldwide", "anywhere", "apac", "asia", "global")):
                continue

            title = str(item.get("title") or "").strip()
            if not any(k in title.lower() for k in HIMALAYAS_TECH_KEYWORDS):
                continue

            link = str(item.get("applicationLink") or item.get("guid") or "").strip()
            if not link or link in seen_urls:
                continue
            seen_urls.add(link)

            desc = BeautifulSoup(str(item.get("description") or ""), "html.parser").get_text(" ", strip=True)
            emails = extract_public_emails(desc)
            sen_list = item.get("seniority") or []
            sen = ", ".join(str(s) for s in sen_list if s) or "Check listing"
            min_s, max_s, curr = item.get("minSalary"), item.get("maxSalary"), item.get("currency") or ""
            sal = f"{curr} {min_s or ''}-{max_s or ''}".strip() if (min_s or max_s) else ""

            jobs.append({
                "role_title": title,
                "company": str(item.get("companyName") or "").strip(),
                "source": "Himalayas",
                "job_type": _infer_job_type(title, str(item.get("employmentType") or "Job")),
                "location": f"Remote ({loc_str or 'Worldwide'})",
                "mode": "Remote",
                "eligibility": f"{sen} (<=24h)",
                "stipend_ctc": sal,
                "posted_date": pub_str,
                "deadline": "",
                "public_email": ", ".join(emails[:2]) if emails else "Apply via portal",
                "apply_link": link,
                "notes": "Himalayas <=24h remote feed",
            })
    except Exception:
        info["blocked"] += 1

    info["fetched"] = len(jobs)
    return jobs, info


def scrape_freshersworld() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    jobs: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    info = {"fetched": 0, "skipped_older_24h": 0, "blocked": 0}

    for url in FRESHERSWORLD_URLS:
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200:
                info["blocked"] += 1
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            for card in soup.select(".job-container")[:25]:
                ago_el = card.select_one(".ago-text")
                ago_txt = ago_el.get_text(" ", strip=True) if ago_el else ""
                if not _is_within_24h_text(ago_txt):
                    info["skipped_older_24h"] += 1
                    continue
                a_el = card.select_one("a[href*='/jobs/']")
                comp_el = card.select_one(".company-name")
                loc_el = card.select_one(".job-location")
                if not a_el:
                    continue
                link = (a_el.get("href") or "").split("?")[0].strip()
                if not link or link in seen_urls:
                    continue
                seen_urls.add(link)
                raw_parts = [p.strip() for p in card.get_text("|", strip=True).split("|") if p.strip()]
                skip_badges = {"FEATURED JOB", "PREMIUM", "NEW", "HOT"}
                title = next((p for p in raw_parts if p.upper() not in skip_badges), "Fresher Opening")[:90]
                company = comp_el.get_text(" ", strip=True) if comp_el else "See Freshersworld"
                location = loc_el.get_text(" ", strip=True) if loc_el else "India"
                jobs.append({
                    "role_title": title,
                    "company": company,
                    "source": "Freshersworld",
                    "job_type": _infer_job_type(title, "Job"),
                    "location": location,
                    "mode": _infer_mode(f"{title} {location}"),
                    "eligibility": "Fresher (Freshersworld <=24h)",
                    "stipend_ctc": "",
                    "posted_date": ago_txt,
                    "deadline": "",
                    "public_email": "Apply via portal",
                    "apply_link": link,
                    "notes": "Freshersworld <=24h fresher job",
                })
        except Exception:
            info["blocked"] += 1
        time.sleep(0.25)

    info["fetched"] = len(jobs)
    return jobs, info


def scrape_custom_companies() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cfg = load_config()
    urls = cfg.get("custom_company_urls", [])
    jobs: list[dict[str, Any]] = []
    info = {"checked": 0, "emails_found": 0}
    for url in urls:
        info["checked"] += 1
        try:
            r = requests.get(url, headers=HEADERS, timeout=12)
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            text = soup.get_text(" ", strip=True)
            emails = extract_public_emails(text)
            if emails:
                info["emails_found"] += len(emails)
                title = (soup.title.string.strip() if soup.title and soup.title.string else url)[:60]
                jobs.append({
                    "role_title": f"Careers Inquiry — {title}",
                    "company": title.split("|")[0].split("-")[0].strip(),
                    "source": "Company Career Page",
                    "job_type": "Job",
                    "location": "India",
                    "mode": _infer_mode(text[:1000]),
                    "eligibility": "Check career page",
                    "stipend_ctc": "",
                    "public_email": ", ".join(emails[:2]),
                    "apply_link": url,
                    "notes": "Public contact email found on configured company career page.",
                })
        except Exception:
            continue
    return jobs, info


def run_all_scrapers(fetch_linkedin_details: bool = True) -> dict[str, Any]:
    """All-India, strictly <=24h scrape across LinkedIn Jobs, Internshala, Unstop, Remotive, Jobicy, Himalayas, Freshersworld, and custom URLs."""
    li_jobs, li_info = scrape_linkedin(fetch_details=fetch_linkedin_details)
    is_jobs, is_info = scrape_internshala()
    un_jobs, un_info = scrape_unstop()
    rm_jobs, rm_info = scrape_remotive()
    jb_jobs, jb_info = scrape_jobicy()
    hm_jobs, hm_info = scrape_himalayas()
    fw_jobs, fw_info = scrape_freshersworld()
    co_jobs, co_info = scrape_custom_companies()

    combined = li_jobs + is_jobs + un_jobs + rm_jobs + jb_jobs + hm_jobs + fw_jobs + co_jobs
    upsert_res = upsert_jobs(combined, source_note="all-india-24h-multiplatform")
    return {
        "scope": "All India (<=24h)",
        "sources": {
            "LinkedIn Jobs": li_info,
            "Internshala": is_info,
            "Unstop": un_info,
            "Remotive": rm_info,
            "Jobicy": jb_info,
            "Himalayas": hm_info,
            "Freshersworld": fw_info,
            "Company Career Page": co_info,
        },
        "total_scraped": len(combined),
        "upsert": upsert_res,
    }
