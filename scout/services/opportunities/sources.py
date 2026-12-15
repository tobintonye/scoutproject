"""Opportunity sources. Each reads one public API or feed that permits automated access.

Every function takes (client, cfg, since, sleep) and returns a list of
RawOpportunity. `since` is the oldest posting date worth keeping.

Terms to respect (checked December 2026):
- Remotive: free API, listings delayed 24 hours, at most about 4 requests a day,
  credit Remotive and link back.
- Jobicy, Himalayas, Arbeitnow: free public APIs; credit the source, link back,
  do not pass their jobs on to other job boards or aggregators.
- Hacker News: official Algolia search API, free, no key.
- Contracts Finder, Find a Tender (UK): open government data (OGL).
- World Bank procurement notices: public API.
- SAM.gov (US) and Adzuna: free keys required.
We Work Remotely is left out on purpose: its terms forbid saving or storing
its data. LinkedIn, Indeed and Upwork are left out: their terms forbid
automated collection.

Before selling this app to other people as a service, check each source's
terms again: several allow internal use but not passing their data on.
"""

import datetime as dt
import re
from urllib.parse import quote

from .base import RawOpportunity, SourceError, clean_text, contains_any, first_line, get_json, parse_date

DEV = "dev_hiring"
MANUAL = "manual_work"
TENDER = "tender"
HELP = "help_request"

COUNTRY_NAMES = {
    "nigeria": "NG", "ghana": "GH", "kenya": "KE", "south africa": "ZA", "egypt": "EG", "ethiopia": "ET",
    "tanzania": "TZ", "uganda": "UG", "rwanda": "RW", "senegal": "SN", "cote d'ivoire": "CI", "côte d'ivoire": "CI",
    "cameroon": "CM", "zambia": "ZM", "zimbabwe": "ZW", "malawi": "MW", "mozambique": "MZ", "morocco": "MA",
    "tunisia": "TN", "sierra leone": "SL", "liberia": "LR", "benin": "BJ", "togo": "TG", "niger": "NE",
    "mali": "ML", "burkina faso": "BF", "somalia": "SO", "south sudan": "SS", "sudan": "SD", "madagascar": "MG",
    "botswana": "BW", "namibia": "NA", "lesotho": "LS", "eswatini": "SZ", "gambia, the": "GM", "the gambia": "GM",
    "democratic republic of the congo": "CD", "congo, democratic republic of": "CD", "congo, republic of": "CG",
    "united kingdom": "GB", "united states": "US", "canada": "CA", "australia": "AU", "india": "IN",
    "pakistan": "PK", "bangladesh": "BD", "indonesia": "ID", "philippines": "PH", "vietnam": "VN", "viet nam": "VN",
    "brazil": "BR", "mexico": "MX", "colombia": "CO", "peru": "PE", "argentina": "AR", "turkey": "TR",
    "turkiye": "TR", "türkiye": "TR", "ukraine": "UA", "germany": "DE", "france": "FR",
}


def _country(name):
    return COUNTRY_NAMES.get((name or "").strip().lower(), "")


def _is_remote(*texts):
    joined = " ".join(t or "" for t in texts).lower()
    return any(w in joined for w in ("remote", "anywhere", "worldwide", "work from home", "wfh"))


def _recent(posted, since):
    return posted is None or posted >= since


# ---------------------------------------------------------------------------
# Remote job boards
# ---------------------------------------------------------------------------

def remotive(client, cfg, since, sleep):
    data = get_json(client, "https://remotive.com/api/remote-jobs", {"category": "software-dev", "limit": 150})
    items = []
    for job in data.get("jobs", []):
        posted = parse_date(job.get("publication_date"))
        if not _recent(posted, since):
            continue
        items.append(RawOpportunity(
            external_id=str(job.get("id")),
            kind=DEV,
            title=str(job.get("title", ""))[:300],
            company=str(job.get("company_name", ""))[:200],
            url=job.get("url", ""),
            location=str(job.get("candidate_required_location", ""))[:200],
            remote=True,
            posted_at=posted,
            value_text=str(job.get("salary") or "")[:120],
            description=clean_text(job.get("description")),
            extra={"job_type": job.get("job_type", "")},
        ))
    return items


def jobicy(client, cfg, since, sleep):
    items, seen = [], set()
    for i, term in enumerate(cfg["DEV_SEARCH_TERMS"][:3]):
        tag = term.strip()[:50]
        if len(tag) < 3:
            continue
        data = get_json(client, "https://jobicy.com/api/v2/remote-jobs", {"count": 50, "tag": tag},
                        pause=1.0 if i else 0, sleep=sleep)
        for job in data.get("jobs", []) or []:
            ext = str(job.get("id"))
            if ext in seen:
                continue
            seen.add(ext)
            posted = parse_date(job.get("pubDate"))
            if not _recent(posted, since):
                continue
            salary = ""
            if job.get("annualSalaryMin") or job.get("annualSalaryMax"):
                salary = f"{job.get('annualSalaryMin', '')}-{job.get('annualSalaryMax', '')} {job.get('salaryCurrency', '')}".strip()
            job_type = job.get("jobType")
            items.append(RawOpportunity(
                external_id=ext,
                kind=DEV,
                title=str(job.get("jobTitle", ""))[:300],
                company=str(job.get("companyName", ""))[:200],
                url=job.get("url", ""),
                location=str(job.get("jobGeo", ""))[:200],
                remote=True,
                posted_at=posted,
                value_text=salary[:120],
                description=clean_text(job.get("jobDescription") or job.get("jobExcerpt")),
                extra={"job_type": ", ".join(job_type) if isinstance(job_type, list) else str(job_type or "")},
            ))
    return items


def himalayas(client, cfg, since, sleep):
    items, seen = [], set()
    now = dt.datetime.now(dt.timezone.utc)
    for i, term in enumerate(cfg["DEV_SEARCH_TERMS"][:3]):
        data = get_json(client, "https://himalayas.app/jobs/api/search", {"q": term, "sort": "recent"},
                        pause=1.0 if i else 0, sleep=sleep)
        for job in data.get("jobs", []) or []:
            url = job.get("applicationLink") or job.get("guid") or ""
            ext = str(job.get("guid") or url)
            if not url or ext in seen:
                continue
            seen.add(ext)
            expires = parse_date(job.get("expiryDate"))
            if expires and expires < now:
                continue  # Himalayas asks that expired jobs are not shown
            posted = parse_date(job.get("pubDate"))
            if not _recent(posted, since):
                continue
            restrictions = job.get("locationRestrictions") or []
            location = ", ".join(r if isinstance(r, str) else str(r.get("name", "")) for r in restrictions) or "Worldwide"
            salary = ""
            if job.get("minSalary") or job.get("maxSalary"):
                salary = f"{job.get('minSalary') or ''}-{job.get('maxSalary') or ''} {job.get('currency') or ''}".strip()
            items.append(RawOpportunity(
                external_id=ext[:200],
                kind=DEV,
                title=str(job.get("title", ""))[:300],
                company=str(job.get("companyName", ""))[:200],
                url=url,
                location=location[:200],
                remote=True,
                posted_at=posted,
                deadline=expires,
                value_text=salary[:120],
                description=clean_text(job.get("description") or job.get("excerpt")),
                extra={"job_type": str(job.get("employmentType") or "")},
            ))
    return items


def arbeitnow(client, cfg, since, sleep):
    """Arbeitnow (Germany/EU and a UK edition). Kept only when it matches your skills or manual-work terms."""
    items = []
    feeds = [("https://www.arbeitnow.com/api/job-board-api", "DE"), ("https://www.arbeitnow.co.uk/api/job-board-api", "GB")]
    for i, (url, country) in enumerate(feeds):
        try:
            data = get_json(client, url, pause=1.0 if i else 0, sleep=sleep)
        except SourceError:
            if i == 0:
                raise
            continue  # the UK edition is newer; skip it quietly if missing
        for job in data.get("data", []) or []:
            posted = parse_date(job.get("created_at"))
            if not _recent(posted, since):
                continue
            title = str(job.get("title", ""))
            text = title + " " + " ".join(job.get("tags") or [])
            if contains_any(text, cfg["SKILL_KEYWORDS"] + cfg["DEV_SEARCH_TERMS"]):
                kind = DEV
            elif contains_any(text, cfg["MANUAL_WORK_TERMS"]):
                kind = MANUAL
            else:
                continue
            items.append(RawOpportunity(
                external_id=str(job.get("slug") or job.get("url"))[:200],
                kind=kind,
                title=title[:300],
                company=str(job.get("company_name", ""))[:200],
                url=job.get("url", ""),
                location=str(job.get("location", ""))[:200],
                country=country,
                remote=bool(job.get("remote")),
                posted_at=posted,
                description=clean_text(job.get("description")),
                extra={"job_type": ", ".join(job.get("job_types") or [])},
            ))
    return items


def adzuna(client, cfg, since, sleep):
    """Local job markets. Searches manual-work terms (automation leads) and developer terms."""
    items, seen = [], set()
    searches = [(t, MANUAL) for t in cfg["MANUAL_WORK_TERMS"][:3]] + [(t, DEV) for t in cfg["DEV_SEARCH_TERMS"][:2]]
    calls = 0
    for cc in cfg["ADZUNA_COUNTRIES"]:
        for term, kind in searches:
            data = get_json(
                client,
                f"https://api.adzuna.com/v1/api/jobs/{cc.lower()}/search/1",
                {"app_id": cfg["ADZUNA_APP_ID"], "app_key": cfg["ADZUNA_APP_KEY"], "what": term,
                 "results_per_page": 50, "max_days_old": 7, "content-type": "application/json"},
                pause=1.0 if calls else 0, sleep=sleep,
            )
            calls += 1
            for job in data.get("results", []) or []:
                ext = str(job.get("id"))
                if ext in seen:
                    continue
                seen.add(ext)
                posted = parse_date(job.get("created"))
                if not _recent(posted, since):
                    continue
                salary = ""
                if job.get("salary_min") or job.get("salary_max"):
                    salary = f"{job.get('salary_min') or ''}-{job.get('salary_max') or ''}"
                items.append(RawOpportunity(
                    external_id=ext,
                    kind=kind,
                    title=clean_text(job.get("title"), 300),
                    company=str((job.get("company") or {}).get("display_name", ""))[:200],
                    url=job.get("redirect_url", ""),
                    location=str((job.get("location") or {}).get("display_name", ""))[:200],
                    country=cc.upper()[:2],
                    remote=_is_remote(job.get("title"), job.get("description")),
                    posted_at=posted,
                    value_text=salary,
                    description=clean_text(job.get("description")),
                    extra={"job_type": " ".join(filter(None, [job.get("contract_type"), job.get("contract_time")]))},
                ))
    return items


# ---------------------------------------------------------------------------
# Hacker News monthly threads
# ---------------------------------------------------------------------------

HN = "https://hn.algolia.com/api/v1"


def _latest_thread(client, phrase, title_words, now=None):
    """Find the newest monthly 'Ask HN' thread whose title has all title_words.

    Searched by title, not by poster: the monthly freelancer thread is no longer
    posted by the whoishiring account. Threads older than 45 days are ignored so
    an old month is never read again by mistake.
    """
    now = now or dt.datetime.now(dt.timezone.utc)
    data = get_json(client, f"{HN}/search_by_date", {"query": phrase, "tags": "story", "hitsPerPage": 20})
    for hit in data.get("hits", []):
        title = (hit.get("title") or "").lower()
        if not title.startswith("ask hn:") or not all(w in title for w in title_words):
            continue
        created = parse_date(hit.get("created_at"))
        if created and (now - created).days > 45:
            continue
        return hit
    raise SourceError("could not find this month's thread")


def _thread_comments(client, story_id, sleep):
    data = get_json(client, f"{HN}/search", {"tags": f"comment,story_{story_id}", "hitsPerPage": 1000},
                    pause=1.0, sleep=sleep)
    return [h for h in data.get("hits", []) if str(h.get("parent_id")) == str(story_id)]


def hn_hiring(client, cfg, since, sleep):
    """Ask HN: Who is hiring? Kept only when the post mentions one of your skills."""
    story = _latest_thread(client, "Who is hiring", ["who is hiring"])
    items = []
    for hit in _thread_comments(client, story["objectID"], sleep):
        text = clean_text(hit.get("comment_text"))
        if not text or not contains_any(text, cfg["SKILL_KEYWORDS"]):
            continue
        head = first_line(text, 300)
        parts = [p.strip() for p in head.split("|")]
        company = parts[0][:200] if len(parts) > 1 else ""
        items.append(RawOpportunity(
            external_id=str(hit.get("objectID")),
            kind=DEV,
            title=head[:300],
            company=company,
            url=f"https://news.ycombinator.com/item?id={hit.get('objectID')}",
            location=" | ".join(parts[2:4])[:200] if len(parts) > 2 else "",
            remote=_is_remote(head),
            posted_at=parse_date(hit.get("created_at")),
            description=text,
        ))
    return items


def hn_freelance(client, cfg, since, sleep):
    """Ask HN: Freelancer? Seeking freelancer? Only posts from people looking to hire a freelancer."""
    story = _latest_thread(client, "Seeking freelancer", ["freelancer?", "seeking freelancer"])
    items = []
    for hit in _thread_comments(client, story["objectID"], sleep):
        text = clean_text(hit.get("comment_text"))
        if not text.lower().lstrip().startswith("seeking freelancer"):
            continue
        head = first_line(text, 300)
        items.append(RawOpportunity(
            external_id=str(hit.get("objectID")),
            kind=HELP,
            title=head[:300],
            company=str(hit.get("author", ""))[:200],
            url=f"https://news.ycombinator.com/item?id={hit.get('objectID')}",
            remote=_is_remote(text),
            posted_at=parse_date(hit.get("created_at")),
            description=text,
        ))
    return items


# ---------------------------------------------------------------------------
# Tenders
# ---------------------------------------------------------------------------

def _ocds_items(releases, base_notice_url, cfg, since, id_pattern):
    items = []
    for rel in releases:
        tender = rel.get("tender") or {}
        title = str(tender.get("title") or "")
        description = clean_text(tender.get("description"))
        if not contains_any(title + " " + description, cfg["TENDER_TERMS"]):
            continue
        buyer = (rel.get("buyer") or {}).get("name", "")
        if not buyer:
            for party in rel.get("parties") or []:
                if "buyer" in (party.get("roles") or []):
                    buyer = party.get("name", "")
                    break
        value = tender.get("value") or {}
        value_text = f"{value.get('amount')} {value.get('currency', '')}".strip() if value.get("amount") else ""
        posted = parse_date(rel.get("date"))
        if not _recent(posted, since):
            continue
        rid = str(rel.get("id") or "")
        match = re.search(id_pattern, rid)
        if match:
            url = base_notice_url + match.group(0)
        else:
            docs = [d.get("url") for d in tender.get("documents") or [] if d.get("url")]
            url = docs[0] if docs else base_notice_url.rsplit("/", 1)[0]
        items.append(RawOpportunity(
            external_id=str(rel.get("ocid") or rid)[:200],
            kind=TENDER,
            title=title[:300] or "Untitled notice",
            company=str(buyer)[:200],
            url=url,
            location="United Kingdom",
            country="GB",
            posted_at=posted,
            deadline=parse_date((tender.get("tenderPeriod") or {}).get("endDate")),
            value_text=value_text[:120],
            description=description,
        ))
    return items


def _ocds_pages(client, url, params, sleep, max_pages=5):
    releases, next_url, page = [], url, 0
    while next_url and page < max_pages:
        data = get_json(client, next_url, params if page == 0 else None, pause=1.0 if page else 0, sleep=sleep)
        releases.extend(data.get("releases") or [])
        links = data.get("links") or {}
        next_url = links.get("next") if isinstance(links, dict) else None
        page += 1
    return releases


def contracts_finder(client, cfg, since, sleep):
    releases = _ocds_pages(
        client,
        "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search",
        {"publishedFrom": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "stages": "tender", "limit": 100},
        sleep,
    )
    return _ocds_items(releases, "https://www.contractsfinder.service.gov.uk/Notice/", cfg, since,
                       r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def find_a_tender(client, cfg, since, sleep):
    releases = _ocds_pages(
        client,
        "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages",
        {"updatedFrom": since.strftime("%Y-%m-%dT%H:%M:%S"), "stages": "tender", "limit": 100},
        sleep, max_pages=3,
    )
    return _ocds_items(releases, "https://www.find-tender.service.gov.uk/Notice/", cfg, since, r"\d{6}-\d{4}")


OPEN_NOTICE_WORDS = ("invitation", "request for expression", "request for proposal", "request for bids",
                     "general procurement notice", "prequalification")


def world_bank(client, cfg, since, sleep):
    """World Bank-funded tenders worldwide, including many in Nigeria and the rest of Africa."""
    items, seen = [], set()
    for i, term in enumerate(cfg["TENDER_TERMS"][:4]):
        data = get_json(client, "https://search.worldbank.org/api/v2/procnotices",
                        {"format": "json", "rows": 100, "qterm": term}, pause=1.0 if i else 0, sleep=sleep)
        notices = data.get("procnotices") or []
        if isinstance(notices, dict):
            notices = list(notices.values())
        for n in notices:
            ext = str(n.get("id") or "")
            if not ext or ext in seen:
                continue
            seen.add(ext)
            notice_type = str(n.get("notice_type") or "")
            if not any(w in notice_type.lower() for w in OPEN_NOTICE_WORDS):
                continue  # skip contract awards and other closed notices
            posted = parse_date(n.get("noticedate"))
            if not _recent(posted, since):
                continue
            title = str(n.get("bid_description") or n.get("project_name") or "World Bank notice")
            country_name = str(n.get("project_ctry_name") or "")
            items.append(RawOpportunity(
                external_id=ext,
                kind=TENDER,
                title=f"{title} ({notice_type})"[:300],
                company=str(n.get("project_name") or "")[:200],
                url=f"https://projects.worldbank.org/en/projects-operations/procurement-detail/{quote(ext)}",
                location=country_name[:200],
                country=_country(country_name),
                posted_at=posted,
                deadline=parse_date(n.get("submission_deadline_date") or n.get("submission_date")),
                description=clean_text(n.get("notice_text")),
            ))
    return items


def sam_gov(client, cfg, since, sleep):
    """US federal opportunities for custom software (NAICS 541511 and 541512)."""
    items, seen = [], set()
    now = dt.datetime.now(dt.timezone.utc)
    for i, naics in enumerate(("541511", "541512")):
        data = get_json(client, "https://api.sam.gov/opportunities/v2/search", {
            "api_key": cfg["SAM_GOV_API_KEY"], "postedFrom": since.strftime("%m/%d/%Y"),
            "postedTo": now.strftime("%m/%d/%Y"), "ncode": naics, "limit": 100,
        }, pause=1.0 if i else 0, sleep=sleep)
        for n in data.get("opportunitiesData") or []:
            ext = str(n.get("noticeId") or "")
            if not ext or ext in seen or "award" in str(n.get("type") or "").lower():
                continue
            seen.add(ext)
            office = n.get("officeAddress") or {}
            items.append(RawOpportunity(
                external_id=ext,
                kind=TENDER,
                title=str(n.get("title") or "")[:300],
                company=str(n.get("fullParentPathName") or "").split(".")[0][:200],
                url=n.get("uiLink") or f"https://sam.gov/opp/{ext}/view",
                location=", ".join(filter(None, [office.get("city"), office.get("state")])) or "United States",
                country="US",
                posted_at=parse_date(n.get("postedDate")),
                deadline=parse_date(n.get("responseDeadLine")),
                description=f"{n.get('type', '')}. NAICS {naics}. Solicitation {n.get('solicitationNumber', '')}.",
            ))
    return items
