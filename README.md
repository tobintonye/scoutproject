# Website Health Scout

Finds businesses in a city and industry, checks their websites, ranks them by
problems you can fix, and helps you contact them one at a time without
breaking outreach rules.

Built with Django 5.2, Django REST Framework, HTMX, httpx and Huey. Runs on
Windows, macOS and Linux with SQLite and no paid services.

## What it does

| Area | What you get |
|---|---|
| Find businesses | OpenStreetMap search by area and type, CSV import, and new UK companies from Companies House |
| Website checker | DNS and loading, HTTP errors, HTTPS, certificate validity and expiry, mobile viewport, old copyright year, outdated WordPress, Joomla, Drupal or jQuery, missing contact or booking path, Google PageSpeed mobile score |
| Lead score | Points per finding, capped at 100, with every point explained |
| Audit page | A private link per lead with plain-language findings, plus a PDF |
| Outreach | Templates with placeholders, an automatic footer (name, address, privacy link, opt-out), "open in my mail app", and a log of what you sent |
| Compliance guard | Blocks opted-out contacts, UK sole traders and partnerships, addresses not published on the business's own site (Canada, Australia), more than 2 follow-ups and more than 20 messages a day; warns about everything else to confirm |
| Data retention | `purge_stale` deletes old leads that never went anywhere |
| REST API | Leads, businesses, contacts, opt-outs, checks, pre-send checks and outreach logging, with token auth |

The app never sends email for you. You send from your own mailbox, then log
it. This keeps volume low and personal, which is what keeps you out of spam
folders.

## Setup on Windows

You need Python 3.11 or newer from python.org (tick "Add python.exe to PATH" when installing).

Open PowerShell in the project folder:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
notepad .env          # fill in SENDER_NAME, SENDER_ADDRESS and the rest
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

If PowerShell refuses to run `Activate.ps1`, run this once and try again:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

Then open http://127.0.0.1:8000 and log in.

### Background jobs

Website checks and discovery run as background jobs. Open a second
PowerShell window in the same folder:

```powershell
.venv\Scripts\Activate.ps1
python manage.py run_huey -k thread -w 4 -f
```

Leave it running. It also re-checks active leads every night at 02:30.
The `-f` flag clears any lock left behind if the worker was closed mid-search.

Every search and batch of checks shows under **Recent jobs** on the Find
businesses page, with its result or error. That page refreshes itself while
a job is running.

If you would rather not run a second window, set `HUEY_IMMEDIATE=true` in
`.env`. Jobs then run inside the page request, so pages wait until the
checks finish (fine for batches of 20 to 50 sites).

On macOS or Linux, use `source .venv/bin/activate` and `cp` instead of `copy`.

## Free keys worth getting

- **PageSpeed Insights** (mobile speed score): create a key in Google Cloud
  Console, enable "PageSpeed Insights API", then set `PAGESPEED_API_KEY` and
  `PAGESPEED_ENABLED=true`. No billing account needed.
- **Companies House** (confirm UK company type, find new companies): register
  at developer.company-information.service.gov.uk, create a REST key, set
  `COMPANIES_HOUSE_API_KEY`.

## Daily workflow

1. **Find businesses.** Pick one industry in one city, for example dentists in
   Manchester (GB) or schools in Port Harcourt (NG). Tick "check the websites".
   The search covers the named boundary plus a distance (default 10 km) around
   the place's centre point, so cities spread over several boundaries are covered.
2. **Review leads** with the highest score first. Open each one and check the
   findings yourself before you trust them.
3. **UK leads:** click "Confirm on Companies House". Only limited companies and
   LLPs can receive cold B2B email without prior consent.
4. **Add a contact by hand** from the business's own contact page. Prefer
   generic inboxes (info@, hello@). Record the page you found it on.
5. **Write the message.** Pick a template, edit it so it reads like you wrote it
   for them, and read the pre-send checks.
6. **Send from your own mailbox,** then click "Log as sent". A follow-up date
   is set for 7 days later.
7. **Replies and opt-outs:** click "They replied" or "They opted out". Opt-outs
   go on the suppression list and are blocked forever.

### Command line

```powershell
python manage.py discover --area Manchester --country GB --type dentist --limit 100 --check
python manage.py discover --area "Port Harcourt" --country NG --type school --radius 15 --check
python manage.py import_csv leads.csv --check
python manage.py new_companies --days 14 --group dental --check
python manage.py check_sites --older-than 14
python manage.py purge_stale --months 6 --dry-run
python manage.py seed_templates
```

`discover --help` lists every business type preset.

## REST API

Get a token:

```powershell
curl -X POST http://127.0.0.1:8000/api/token/ -d "username=you&password=yourpassword"
```

Then send `Authorization: Token <token>` with each request.

| Method and path | What it does |
|---|---|
| `GET /api/leads/?status=audited&country=GB&min_score=40` | Leads, highest score first, with the latest findings |
| `PATCH /api/leads/{id}/` | Update `status`, `notes`, `next_follow_up` |
| `POST /api/leads/{id}/check/` | Re-check the website |
| `GET /api/leads/{id}/compliance/?contact={id}&channel=email` | Pre-send checks |
| `POST /api/leads/{id}/outreach/` | Log a sent message (409 if a check blocks it) |
| `/api/businesses/`, `/api/contacts/`, `/api/suppressions/` | Standard create, read, update, delete |

The browsable API is at http://127.0.0.1:8000/api/ when you are logged in.

## Tests

```powershell
python manage.py test scout
```

80 tests cover the checker (with simulated websites, no internet needed),
scoring, discovery parsing, CSV import, Companies House matching, compliance
rules, message rendering, pages, the audit PDF and the API.

## Tuning

- **Points per finding:** `scout/services/findings.py`
- **What counts as outdated:** `MIN_CMS_MAJOR` and `MIN_JQUERY_MAJOR` in
  `scout/services/checker.py`. Raise them as new versions ship.
- **Country rules:** `scout/services/compliance.py`. This is a safety net,
  not legal advice; check the official guidance for each country you target.
- **Business type presets:** `scout/services/overpass.py`

## Rules the app follows, and you should too

- It reads `robots.txt` and skips sites that ask crawlers to stay out.
- It fetches only the homepage, with a User-Agent that says who you are.
- It does not collect email addresses automatically. Harvested lists are
  illegal in Australia and risky elsewhere.
- It stores no Google Maps content. OpenStreetMap data is credited on every
  page (ODbL).
- OpenStreetMap searches go to overpass.private.coffee first, then
  ovp.dresel.systems (set `OVERPASS_URLS` to change them). Searches run one
  at a time; a busy server (429, 502, 503, 504) is retried twice with a pause
  before the next one is tried. The main overpass-api.de server is left out
  on purpose: its policy reserves it for OSM community use and discourages
  apps like this one. Tell private.coffee before any large-scale use.
- Audit pages are marked `noindex` and disappear when a lead opts out.

## Sharing audit links

On your laptop, audit links (http://127.0.0.1:8000/audit/...) only work for
you. Until you host the app, download the PDF from the lead page and attach it
only when someone asks for it, or paste the findings into your email. When you
host it, set `SITE_BASE_URL`, `DEBUG=false`, a real `SECRET_KEY` and
`ALLOWED_HOSTS`, run `python manage.py collectstatic`, and serve it with a WSGI
server such as Waitress (Windows) or Gunicorn (Linux).

## Project layout

```
config/                 Django settings and root URLs
scout/
  models.py             Business, CheckRun, Finding, Lead, Contact, MessageTemplate, OutreachMessage, Suppression
  services/
    checker.py          Website checks (async, polite)
    runner.py           Runs checks and saves results
    findings.py         Finding catalogue: points and plain-language text
    scoring.py          Lead score
    overpass.py         OpenStreetMap discovery
    companies_house.py  UK company lookups and new companies
    importer.py         Upserts businesses, parses CSV
    compliance.py       Pre-send checks by country
    outreach.py         Templates, footer, mailto links
    pdf.py              Audit PDF
  api/                  REST API
  tasks.py              Background jobs and the nightly re-check
  management/commands/  discover, import_csv, new_companies, check_sites, purge_stale, seed_templates
  templates/, static/   Pages and styles
  tests/                Test suite
```
