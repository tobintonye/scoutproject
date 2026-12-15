"""Check that Health Scout can reach everything it needs, and show what each service answers.

Examples:
    py manage.py scout_doctor
    py manage.py scout_doctor --area "Port Harcourt" --country NG --type school
    py manage.py scout_doctor --area Manchester --country GB --type dentist --site https://www.gov.uk/
"""

import asyncio
import time

import httpx
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection

from scout.services import overpass
from scout.services.checker import check_many, fetch_pagespeed
from scout.services.companies_house import BASE_URL as CH_BASE_URL
from scout.services.regions import continent_of


class Command(BaseCommand):
    help = "Test the database, map servers, website checker, PageSpeed and Companies House, and report what each answers."

    def add_arguments(self, parser):
        parser.add_argument("--area", default="Manchester", help="Place to test the map search with")
        parser.add_argument("--country", default="GB", help="Two-letter country code")
        parser.add_argument("--type", dest="preset", default="dentist", choices=sorted(overpass.PRESETS))
        parser.add_argument("--radius", type=int, default=10)
        parser.add_argument("--site", default="https://www.gov.uk/", help="Website to test the checker with")

    # -- output helpers -----------------------------------------------------
    def ok(self, text):
        self.stdout.write(self.style.SUCCESS("  PASS  ") + text)

    def warn(self, text):
        self.stdout.write(self.style.WARNING("  WARN  ") + text)

    def fail(self, text):
        self.failed += 1
        self.stdout.write(self.style.ERROR("  FAIL  ") + text)

    def info(self, text):
        self.stdout.write("        " + text)

    def section(self, title):
        self.stdout.write("\n" + self.style.MIGRATE_HEADING(title))

    # -----------------------------------------------------------------------
    def handle(self, *args, **opts):
        self.failed = 0
        cfg = settings.SCOUT
        country = opts["country"].upper()

        self.section("1. Setup")
        self._setup(cfg)

        self.section(f"2. Map servers: {overpass.PRESETS[opts['preset']][2]} in {opts['area']}, {country}")
        self._map(cfg, opts["area"], country, opts["preset"], opts["radius"])

        self.section(f"3. Website checker: {opts['site']}")
        self._checker(cfg, opts["site"])

        self.section("4. Optional services")
        self._optional(cfg, opts["site"])

        self.stdout.write("")
        if self.failed:
            self.stdout.write(self.style.ERROR(f"{self.failed} check(s) failed. Copy everything above and send it for help."))
        else:
            self.stdout.write(self.style.SUCCESS("Everything needed is working."))

    def _setup(self, cfg):
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT 1")
            self.ok(f"Database reachable ({connection.vendor})")
        except Exception as exc:
            self.fail(f"Database: {exc}")
        mode = "immediate (no worker needed)" if settings.HUEY.immediate else "background worker (run_huey must be running)"
        self.info(f"Jobs run in {mode} mode")
        if cfg["SENDER_NAME"] and cfg["SENDER_ADDRESS"]:
            self.ok("Sender name and address set")
        else:
            self.warn("SENDER_NAME or SENDER_ADDRESS is empty in .env; outreach logging will be blocked")
        self.info("Map servers in .env order: " + ", ".join(cfg["OVERPASS_URLS"]))

    def _map(self, cfg, area, country, preset, radius):
        key, value, _ = overpass.PRESETS[preset]
        endpoints, notes = overpass.resolve_endpoints(cfg["OVERPASS_URLS"], country)
        self.info(f"Country {country} is in region: {continent_of(country) or 'unknown'}")
        for note in notes:
            self.warn(note)
        if not endpoints:
            self.fail("No map server to try for this country")
            return

        place_query = (
            "[out:json][timeout:25];"
            f'area["ISO3166-1"="{country}"]["admin_level"="2"]->.c;'
            f'(node["place"]{overpass._name_filter(area)}(area.c);'
            f'relation["boundary"="administrative"]{overpass._name_filter(area)}(area.c););'
            "out tags 10;"
        )
        any_rows = any_answer = False
        with httpx.Client(timeout=90, headers={"User-Agent": cfg["USER_AGENT"]}) as client:
            for endpoint in endpoints:
                self.stdout.write(f"\n    {endpoint}")
                start = time.perf_counter()
                try:
                    resp = client.post(endpoint, data={"data": place_query})
                except httpx.HTTPError as exc:
                    self.warn(f"Could not connect: {type(exc).__name__}: {exc}")
                    continue
                secs = time.perf_counter() - start
                ctype = resp.headers.get("content-type", "?")
                self.info(f"HTTP {resp.status_code}, {ctype}, {secs:.1f}s")
                if resp.status_code != 200:
                    self.warn(f"Server refused or is busy (HTTP {resp.status_code}). The app will try the next server.")
                    snippet = " ".join(resp.text.split())[:200]
                    if snippet:
                        self.info(snippet)
                    continue
                try:
                    data = resp.json()
                except ValueError:
                    self.warn("Answer is not map data. First part of what it sent:")
                    self.info(" ".join(resp.text.split())[:300] or "(empty)")
                    continue
                if data.get("remark"):
                    self.warn(f"Server remark: {data['remark'][:200]}")
                places = data.get("elements", [])
                if places:
                    found = ", ".join(
                        f"{p['type']} {p.get('tags', {}).get('place') or 'boundary level ' + p.get('tags', {}).get('admin_level', '?')}"
                        for p in places
                    )
                    self.ok(f"'{area}' exists on the map as: {found}")
                else:
                    self.warn(f"No place or boundary named exactly '{area}' in {country}. Check the spelling on openstreetmap.org.")

                report = {}
                try:
                    rows = overpass.fetch(area, key, value, country=country, limit=50, endpoints=[endpoint],
                                          user_agent=cfg["USER_AGENT"], radius_km=radius, attempts=1, report=report)
                except overpass.OverpassError as exc:
                    self.warn(f"Business search failed: {exc}")
                    continue
                any_answer = True
                with_site = sum(1 for r in rows if r["website"])
                if rows:
                    any_rows = True
                    self.ok(f"Business search found {len(rows)} (first 50 max), {with_site} with a website")
                    for r in rows[:5]:
                        self.info(f"- {r['name']}  {r['website'] or '(no website)'}")
                else:
                    self.warn("Business search worked but found 0. The map has none of this type here; try another type or a bigger --radius.")
        if not any_answer:
            self.fail("No map server answered the business search. Send this output for help.")
        elif not any_rows:
            self.warn("No server returned businesses. If 'Manchester GB dentist' also finds none, something is wrong; send this output.")

    def _checker(self, cfg, site):
        try:
            reports = asyncio.run(check_many([(1, site)], user_agent=cfg["USER_AGENT"], timeout=cfg["CHECK_TIMEOUT"]))
        except Exception as exc:
            self.fail(f"Checker crashed: {exc}")
            return
        r = reports[1]
        if r.skipped:
            self.warn("Skipped: that site's robots.txt asks crawlers to stay out. Try another --site.")
            return
        if r.reachable:
            self.ok(f"Loaded {r.final_url} (HTTP {r.http_status}, {r.response_ms} ms, HTTPS {'yes' if r.https_ok else 'no'}, "
                    f"certificate expires {r.ssl_expires or 'unknown'})")
        else:
            self.fail(f"Could not load the site: {'; '.join(f.detail for f in r.findings) or '; '.join(r.notes)}")
        for f in r.findings:
            self.info(f"finding: {f.title} (+{f.points}) {f.detail}")
        if r.reachable and not r.findings:
            self.info("No problems found on this site.")

    def _optional(self, cfg, site):
        if cfg["PAGESPEED_ENABLED"]:
            async def run():
                async with httpx.AsyncClient() as client:
                    return await fetch_pagespeed(client, site, cfg["PAGESPEED_API_KEY"])
            score = asyncio.run(run())
            if score is None:
                self.fail("PageSpeed is enabled but returned no score. Check PAGESPEED_API_KEY.")
            else:
                self.ok(f"PageSpeed mobile score for {site}: {score}/100")
        else:
            self.info("PageSpeed: off (optional; set PAGESPEED_ENABLED=true and PAGESPEED_API_KEY)")

        key = cfg["COMPANIES_HOUSE_API_KEY"]
        if key:
            try:
                resp = httpx.get(f"{CH_BASE_URL}/search/companies", params={"q": "tesco", "items_per_page": 1},
                                 auth=(key, ""), timeout=30)
                if resp.status_code == 200:
                    self.ok("Companies House key works")
                else:
                    self.fail(f"Companies House answered HTTP {resp.status_code}. Check COMPANIES_HOUSE_API_KEY.")
            except httpx.HTTPError as exc:
                self.fail(f"Companies House unreachable: {exc}")
        else:
            self.info("Companies House: no key (optional, UK only)")
