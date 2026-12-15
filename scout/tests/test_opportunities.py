import datetime as dt
from unittest import mock

import httpx
from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from scout.models import (
    Business, DigestLog, Job, Lead, LeadEvent, Opportunity, OutreachMessage, Person, SourceState,
)
from scout.services import digest, funnel, leads
from scout.services.opportunities import collector, sources
from scout.services.opportunities.base import RawOpportunity, clean_text, parse_date
from scout.services.opportunities.registry import SOURCES
from scout.services.opportunities.scoring import score

from .helpers import SENDER, make_business, scout_settings

NOW = timezone.now()
RECENT = (NOW - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")
OLD = (NOW - dt.timedelta(days=40)).strftime("%Y-%m-%dT%H:%M:%S")
FUTURE = (NOW + dt.timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
SINCE = NOW - dt.timedelta(days=14)

FIXTURES = {
    ("remotive.com", "/api/remote-jobs"): {"jobs": [
        {"id": 1, "url": "https://remotive.com/job/1", "title": "Senior Django Developer (Contract)", "company_name": "Acme",
         "publication_date": RECENT, "candidate_required_location": "Worldwide", "salary": "$60/h",
         "job_type": "contract", "description": "<p>We use <b>Python</b> and Django REST framework.</p>"},
        {"id": 2, "url": "https://remotive.com/job/2", "title": "Ruby Developer", "company_name": "Gem Co",
         "publication_date": RECENT, "candidate_required_location": "USA only", "description": "Rails"},
        {"id": 3, "url": "https://remotive.com/job/3", "title": "Python Developer", "company_name": "Old Co",
         "publication_date": OLD, "candidate_required_location": "Worldwide", "description": "Python"},
    ]},
    ("jobicy.com", "/api/v2/remote-jobs"): {"jobs": [
        {"id": 10, "url": "https://jobicy.com/jobs/10", "jobTitle": "Kotlin Backend Engineer", "companyName": "Kt Ltd",
         "jobGeo": "Anywhere", "jobType": ["full-time"], "pubDate": RECENT.replace("T", " "),
         "jobExcerpt": "Kotlin and Spring Boot", "jobDescription": "<p>Kotlin, Spring Boot, PostgreSQL</p>"},
    ]},
    ("himalayas.app", "/jobs/api/search"): {"jobs": [
        {"title": "Java Spring Boot Developer", "companyName": "Hima", "applicationLink": "https://himalayas.app/j/1",
         "guid": "https://himalayas.app/j/1", "pubDate": int((NOW - dt.timedelta(days=2)).timestamp()),
         "expiryDate": int((NOW + dt.timedelta(days=10)).timestamp()), "locationRestrictions": [],
         "description": "Java and Spring Boot backend", "employmentType": "Contractor"},
        {"title": "Expired Python job", "companyName": "Gone", "applicationLink": "https://himalayas.app/j/2",
         "guid": "https://himalayas.app/j/2", "pubDate": int(NOW.timestamp()),
         "expiryDate": int((NOW - dt.timedelta(days=1)).timestamp()), "description": "Python"},
    ]},
    ("www.arbeitnow.com", "/api/job-board-api"): {"data": [
        {"slug": "python-dev-berlin", "company_name": "Berlin GmbH", "title": "Python Developer", "tags": ["python"],
         "url": "https://www.arbeitnow.com/jobs/python-dev-berlin", "remote": True, "location": "Berlin",
         "created_at": int((NOW - dt.timedelta(days=1)).timestamp()), "description": "Django APIs", "job_types": ["full time"]},
        {"slug": "data-entry-munich", "company_name": "Paper AG", "title": "Data Entry Clerk", "tags": [],
         "url": "https://www.arbeitnow.com/jobs/data-entry-munich", "remote": False, "location": "Munich",
         "created_at": int((NOW - dt.timedelta(days=1)).timestamp()),
         "description": "Typing invoices into Excel spreadsheets all day."},
        {"slug": "chef", "company_name": "Food", "title": "Chef", "tags": [], "url": "https://x/chef",
         "created_at": int(NOW.timestamp()), "description": "Cooking"},
    ]},
    ("contracts", "cf"): {"releases": [
        {"ocid": "ocds-b5fd17-1", "id": "3f2504e0-4f89-11d3-9a0c-0305e82c3301-1", "date": RECENT + "Z",
         "buyer": {"name": "Leeds City Council"},
         "tender": {"title": "Case management software system", "description": "A web application and database",
                    "value": {"amount": 85000, "currency": "GBP"}, "tenderPeriod": {"endDate": FUTURE}}},
        {"ocid": "ocds-b5fd17-2", "id": "x", "date": RECENT + "Z", "buyer": {"name": "Parks"},
         "tender": {"title": "Grass cutting", "description": "Mowing services"}},
    ], "links": {"next": "https://www.contractsfinder.service.gov.uk/next-page"}},
    ("contracts", "cf2"): {"releases": [
        {"ocid": "ocds-b5fd17-3", "id": "y", "date": RECENT + "Z", "parties": [{"name": "NHS Trust", "roles": ["buyer"]}],
         "tender": {"title": "Digital platform for appointments", "description": "Portal and API",
                    "documents": [{"url": "https://docs.example/3"}]}},
    ]},
    ("www.find-tender.service.gov.uk", "/api/1.0/ocdsReleasePackages"): {"releases": [
        {"ocid": "ocds-h6vhtk-0001", "id": "012345-2026", "date": RECENT + "Z", "buyer": {"name": "Ministry"},
         "tender": {"title": "Information system replacement", "description": "Software",
                    "tenderPeriod": {"endDate": FUTURE}}},
    ]},
    ("search.worldbank.org", "/api/v2/procnotices"): {"procnotices": [
        {"id": "OP1", "notice_type": "Request for Expression of Interest", "noticedate": NOW.strftime("%d-%b-%Y"),
         "project_ctry_name": "Nigeria", "project_name": "Nigeria Digital Identification", "bid_description":
         "Consultancy for management information system software", "notice_text": "<p>Design a database</p>"},
        {"id": "OP2", "notice_type": "Contract Award", "noticedate": NOW.strftime("%d-%b-%Y"),
         "project_ctry_name": "Kenya", "bid_description": "Accounting software"},
    ]},
    ("api.sam.gov", "/opportunities/v2/search"): {"opportunitiesData": [
        {"noticeId": "abc", "title": "Custom software development", "fullParentPathName": "DEPT OF X.SUB",
         "postedDate": NOW.strftime("%Y-%m-%d"), "responseDeadLine": FUTURE, "type": "Solicitation",
         "uiLink": "https://sam.gov/opp/abc/view", "officeAddress": {"city": "Austin", "state": "TX"}},
        {"noticeId": "def", "title": "Award", "type": "Award Notice"},
    ]},
}

HN_HIRING = {"hits": [
    {"objectID": "401", "parent_id": 400, "created_at": RECENT + "Z", "author": "a",
     "comment_text": "Acme Health | Backend Engineer | London | REMOTE (EMEA) | Contract<p>Python, Django, PostgreSQL."},
    {"objectID": "402", "parent_id": 400, "created_at": RECENT + "Z", "author": "b",
     "comment_text": "Shiny | iOS Engineer | SF | ONSITE<p>Swift only."},
    {"objectID": "403", "parent_id": 401, "created_at": RECENT + "Z", "author": "c", "comment_text": "Reply about Python"},
]}
HN_FREELANCE = {"hits": [
    {"objectID": "501", "parent_id": 500, "created_at": RECENT + "Z", "author": "founder1",
     "comment_text": "SEEKING FREELANCER | Remote | Django developer to build a booking API<p>Budget $5k."},
    {"objectID": "502", "parent_id": 500, "created_at": RECENT + "Z", "author": "dev1",
     "comment_text": "SEEKING WORK | Remote | Python"},
]}


HN_STORIES = {
    "Who is hiring": {"hits": [
        {"objectID": "399", "title": "Show HN: who is hiring tracker", "author": "someone", "created_at": RECENT + "Z"},
        {"objectID": "400", "title": "Ask HN: Who is hiring? (December 2026)", "author": "whoishiring",
         "created_at": RECENT + "Z"},
    ]},
    # The freelancer thread is posted by a person, not the whoishiring account.
    "Seeking freelancer": {"hits": [
        {"objectID": "500", "title": "Ask HN: Freelancer? Seeking freelancer? (December 2026)", "author": "jon_north",
         "created_at": RECENT + "Z"},
        {"objectID": "300", "title": "Ask HN: Freelancer? Seeking freelancer? (June 2026)", "author": "jon_north",
         "created_at": "2026-06-01T15:34:02Z"},
    ]},
}


def handler(request):
    host, path = request.url.host, request.url.path
    if host == "hn.algolia.com" and path == "/api/v1/search_by_date":
        return httpx.Response(200, json=HN_STORIES.get(request.url.params.get("query"), {"hits": []}))
    if host == "hn.algolia.com" and path == "/api/v1/search":
        tags = request.url.params.get("tags", "")
        return httpx.Response(200, json=HN_HIRING if "story_400" in tags else HN_FREELANCE)
    if host == "www.contractsfinder.service.gov.uk":
        key = ("contracts", "cf2" if path == "/next-page" else "cf")
        return httpx.Response(200, json=FIXTURES[key])
    if host == "www.arbeitnow.co.uk":
        return httpx.Response(404)
    if host == "api.adzuna.com":
        what = request.url.params.get("what", "")
        return httpx.Response(200, json={"results": [{
            "id": f"az-{what}", "title": f"{what.title()} needed", "company": {"display_name": "Lagos Logistics Ltd"},
            "location": {"display_name": "London"}, "created": RECENT + "Z", "redirect_url": f"https://adzuna.example/{what}",
            "description": "Daily spreadsheets, invoices and manual reports in Excel. Python welcome.",
            "contract_type": "contract"}]})
    data = FIXTURES.get((host, path))
    if data is None:
        return httpx.Response(404)
    return httpx.Response(200, json=data)


def client():
    return httpx.Client(transport=httpx.MockTransport(handler))


def cfg(**overrides):
    values = dict(settings.SCOUT, ADZUNA_APP_ID="id", ADZUNA_APP_KEY="key", SAM_GOV_API_KEY="sam",
                  ADZUNA_COUNTRIES=["gb"])
    values.update(overrides)
    return values


def no_sleep(_):
    return None


class BaseHelperTests(TestCase):
    def test_clean_text(self):
        self.assertEqual(clean_text("<p>Hello <b>there</b>, friend.</p><p>Two</p><ul><li>a</li><li>b</li></ul>"),
                         "Hello there, friend.\n\nTwo\n\na\n\nb")
        self.assertEqual(clean_text("Plain   text\n\n\n\nhere"), "Plain text\n\nhere")
        self.assertEqual(clean_text(None), "")

    def test_parse_date_epoch_and_formats(self):
        self.assertEqual(parse_date("20-Oct-2026").date(), dt.date(2026, 10, 20))
        self.assertEqual(parse_date(1765700000).year, 2025)
        self.assertIsNone(parse_date("nonsense"))


class SourceParserTests(TestCase):
    def run_source(self, key, **overrides):
        return SOURCES[key].fetch(client(), cfg(**overrides), SINCE, no_sleep)

    def test_remotive(self):
        items = self.run_source("remotive")
        self.assertEqual([i.external_id for i in items], ["1", "2"])  # the 40-day-old post is dropped
        self.assertIn("Django REST framework", items[0].description)
        self.assertTrue(items[0].remote)

    def test_jobicy(self):
        items = self.run_source("jobicy", DEV_SEARCH_TERMS=["kotlin"])
        self.assertEqual(items[0].company, "Kt Ltd")
        self.assertEqual(items[0].extra["job_type"], "full-time")

    def test_himalayas_drops_expired(self):
        items = self.run_source("himalayas", DEV_SEARCH_TERMS=["java"])
        self.assertEqual([i.company for i in items], ["Hima"])
        self.assertEqual(items[0].location, "Worldwide")

    def test_arbeitnow_classifies_and_skips_missing_uk_feed(self):
        items = {i.title: i for i in self.run_source("arbeitnow")}
        self.assertEqual(items["Python Developer"].kind, sources.DEV)
        self.assertEqual(items["Data Entry Clerk"].kind, sources.MANUAL)
        self.assertNotIn("Chef", items)

    def test_adzuna(self):
        items = self.run_source("adzuna")
        kinds = {i.kind for i in items}
        self.assertEqual(kinds, {sources.MANUAL, sources.DEV})
        self.assertEqual(items[0].country, "GB")

    def test_hn_hiring_keeps_top_level_posts_matching_skills(self):
        items = self.run_source("hn_hiring")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].company, "Acme Health")
        self.assertEqual(items[0].title, "Acme Health | Backend Engineer | London | REMOTE (EMEA) | Contract")
        self.assertTrue(items[0].remote)
        self.assertEqual(items[0].url, "https://news.ycombinator.com/item?id=401")

    def test_hn_freelance_only_seeking_freelancer(self):
        items = self.run_source("hn_freelance")
        self.assertEqual([i.external_id for i in items], ["501"])
        self.assertEqual(items[0].kind, sources.HELP)

    def test_hn_thread_found_by_title_whoever_posts_it(self):
        client = httpx.Client(transport=httpx.MockTransport(handler))
        story = sources._latest_thread(client, "Seeking freelancer", ["freelancer?", "seeking freelancer"])
        self.assertEqual(story["objectID"], "500")
        story = sources._latest_thread(client, "Who is hiring", ["who is hiring"])
        self.assertEqual(story["objectID"], "400")

    def test_hn_old_thread_is_not_used(self):
        old = {"hits": [{"objectID": "300", "title": "Ask HN: Freelancer? Seeking freelancer? (June 2026)",
                         "created_at": "2026-06-01T15:34:02Z"}]}
        client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=old)))
        with self.assertRaises(sources.SourceError):
            sources._latest_thread(client, "Seeking freelancer", ["seeking freelancer"],
                                   now=dt.datetime(2026, 12, 15, tzinfo=dt.timezone.utc))

    def test_contracts_finder_follows_pages_and_filters(self):
        items = self.run_source("contracts_finder")
        titles = [i.title for i in items]
        self.assertEqual(titles, ["Case management software system", "Digital platform for appointments"])
        self.assertEqual(items[0].url, "https://www.contractsfinder.service.gov.uk/Notice/3f2504e0-4f89-11d3-9a0c-0305e82c3301")
        self.assertEqual(items[0].value_text, "85000 GBP")
        self.assertEqual(items[1].company, "NHS Trust")
        self.assertEqual(items[1].url, "https://docs.example/3")

    def test_find_a_tender(self):
        items = self.run_source("find_a_tender")
        self.assertEqual(items[0].url, "https://www.find-tender.service.gov.uk/Notice/012345-2026")

    def test_world_bank_skips_awards_and_maps_country(self):
        items = self.run_source("world_bank", TENDER_TERMS=["software"])
        self.assertEqual([i.external_id for i in items], ["OP1"])
        self.assertEqual(items[0].country, "NG")
        self.assertIn("Request for Expression of Interest", items[0].title)

    def test_sam_gov_skips_awards(self):
        items = self.run_source("sam_gov")
        self.assertEqual([i.external_id for i in items], ["abc"])
        self.assertEqual(items[0].company, "DEPT OF X")
        self.assertEqual(items[0].location, "Austin, TX")

    def test_errors_are_readable(self):
        def refuse(request):
            return httpx.Response(429)

        with self.assertRaises(sources.SourceError) as ctx:
            SOURCES["remotive"].fetch(httpx.Client(transport=httpx.MockTransport(refuse)), cfg(), SINCE, no_sleep)
        self.assertIn("rate limited", str(ctx.exception))


class ScoringTests(TestCase):
    def raw(self, **kw):
        base = dict(external_id="1", kind="dev_hiring", title="Django Developer", url="https://x", posted_at=NOW)
        base.update(kw)
        return RawOpportunity(**base)

    def test_dev_without_skills_is_dropped(self):
        self.assertFalse(score(self.raw(title="Ruby Developer", description="Rails"), cfg())[4])

    def test_contract_remote_bonus(self):
        value, matched, reasons, offer, keep = score(self.raw(title="Django Developer (Contract)", location="Worldwide"), cfg())
        self.assertTrue(keep)
        self.assertIn("django", matched)
        self.assertTrue(any("contract" in r for r in reasons))
        self.assertTrue(any("remote" in r for r in reasons))
        self.assertIn("contract", offer)

    def test_country_restriction_penalty(self):
        free = score(self.raw(location="Worldwide"), cfg())[0]
        limited = score(self.raw(location="USA only"), cfg())[0]
        self.assertLess(limited, free)

    def test_manual_work(self):
        value, matched, *_ = score(self.raw(kind="manual_work", title="Data Entry Clerk",
                                            description="Typing invoices into Excel"), cfg())
        self.assertIn("data entry", matched)
        self.assertIn("excel", matched)
        self.assertGreaterEqual(value, 50)

    def test_tender_needs_software_scope(self):
        self.assertFalse(score(self.raw(kind="tender", title="Grass cutting", description="mowing"), cfg())[4])
        self.assertTrue(score(self.raw(kind="tender", title="Database and portal", description=""), cfg())[4])

    def test_old_or_closed_dropped(self):
        self.assertFalse(score(self.raw(posted_at=NOW - dt.timedelta(days=30)), cfg())[4])
        self.assertFalse(score(self.raw(deadline=NOW - dt.timedelta(days=1)), cfg())[4])

    def test_internship_penalty(self):
        normal = score(self.raw(), cfg())[0]
        intern = score(self.raw(title="Django Developer Internship"), cfg())[0]
        self.assertLess(intern, normal)


@override_settings(SCOUT=cfg(OPPORTUNITY_SOURCES=list(SOURCES)))
class CollectorTests(TestCase):
    def test_collect_all_sources(self):
        results = collector.collect(client=client(), sleep=no_sleep)
        by_source = {r["source"]: r for r in results}
        self.assertTrue(all(r["ok"] for r in results), results)
        self.assertGreater(Opportunity.objects.count(), 8)
        self.assertEqual(by_source["world_bank"]["new"], 1)
        state = SourceState.objects.get(source="remotive")
        self.assertTrue(state.last_ok)
        self.assertIn("kept", state.last_message)
        self.assertTrue(Opportunity.objects.filter(kind="tender", country="NG").exists())

    def test_intervals_respected_and_status_kept(self):
        collector.collect(keys=["remotive"], client=client(), sleep=no_sleep)
        opp = Opportunity.objects.get(source="remotive", external_id="1")
        opp.status = Opportunity.Status.INTERESTED
        opp.save()
        second = collector.collect(keys=["remotive"], client=client(), sleep=no_sleep)
        self.assertTrue(second[0]["skipped"])
        collector.collect(keys=["remotive"], client=client(), sleep=no_sleep, respect_intervals=False)
        opp.refresh_from_db()
        self.assertEqual(opp.status, Opportunity.Status.INTERESTED)
        self.assertEqual(Opportunity.objects.filter(source="remotive").count(), 1)

    @override_settings(SCOUT=cfg(SAM_GOV_API_KEY=""))
    def test_missing_key_is_explained(self):
        results = collector.collect(keys=["sam_gov"], client=client(), sleep=no_sleep)
        self.assertTrue(results[0]["skipped"])
        self.assertIn("SAM_GOV_API_KEY", results[0]["message"])

    def test_one_broken_source_does_not_stop_others(self):
        with mock.patch.dict(SOURCES, {"remotive": SOURCES["remotive"].__class__(
                "remotive", "Remotive", "https://remotive.com", lambda *a: 1 / 0, ("dev_hiring",))}):
            with self.assertLogs("scout.opportunities", level="ERROR"):
                results = collector.collect(keys=["remotive", "jobicy"], client=client(), sleep=no_sleep)
        self.assertFalse(results[0]["ok"])
        self.assertIn("ZeroDivisionError", results[0]["message"])
        self.assertTrue(results[1]["ok"])

    def test_failed_source_retries_after_an_hour_not_full_interval(self):
        broken = SOURCES["hn_freelance"].__class__(
            "hn_freelance", "HN freelance", "https://news.ycombinator.com",
            lambda *a: (_ for _ in ()).throw(sources.SourceError("could not find this month's thread")), ("help",),
            min_hours=12)
        now = timezone.now()
        with mock.patch.dict(SOURCES, {"hn_freelance": broken}):
            first = collector.collect(keys=["hn_freelance"], client=client(), sleep=no_sleep, now=now)
            self.assertFalse(first[0]["ok"])
            soon = collector.collect(keys=["hn_freelance"], client=client(), sleep=no_sleep,
                                     now=now + dt.timedelta(minutes=10))
            self.assertTrue(soon[0]["skipped"])
            self.assertIn("Failed last time", soon[0]["message"])
        later = collector.collect(keys=["hn_freelance"], client=client(), sleep=no_sleep,
                                  now=now + dt.timedelta(minutes=61))
        self.assertFalse(later[0]["skipped"])
        self.assertTrue(later[0]["ok"], later)

    def test_cross_source_duplicate_skipped(self):
        Opportunity.objects.create(source="jobicy", external_id="z", kind="dev_hiring", url="https://x",
                                   title="Senior Django Developer (Contract)", company="Acme")
        collector.collect(keys=["remotive"], client=client(), sleep=no_sleep)
        self.assertFalse(Opportunity.objects.filter(source="remotive", external_id="1").exists())

    def test_purge(self):
        old = Opportunity.objects.create(source="s", external_id="1", kind="dev_hiring", url="https://x", title="t",
                                         first_seen_at=NOW - dt.timedelta(days=90))
        kept = Opportunity.objects.create(source="s", external_id="2", kind="dev_hiring", url="https://x", title="t",
                                          first_seen_at=NOW - dt.timedelta(days=90), status="interested")
        expired = Opportunity.objects.create(source="s", external_id="3", kind="tender", url="https://x", title="t",
                                             deadline=NOW - dt.timedelta(days=3))
        self.assertEqual(collector.purge(), 2)
        self.assertTrue(Opportunity.objects.filter(pk=kept.pk).exists())
        self.assertFalse(Opportunity.objects.filter(pk__in=[old.pk, expired.pk]).exists())


@scout_settings(**SENDER)
class FunnelTests(TestCase):
    """Funnel steps are recorded by scout.services.leads, never by saving a model."""

    def _counts(self):
        return funnel.counts_for_week(funnel.week_start())

    def test_steps_recorded_once_per_lead(self):
        business = make_business(website="")
        lead = business.lead
        funnel.record_research(lead)
        funnel.record_research(lead)
        leads.add_person(Person(business=business, name="Ada Obi", role="CEO", source_url="https://x/team"))
        leads.log_message(lead, OutreachMessage())
        leads.log_message(lead, OutreachMessage(is_follow_up=True))
        leads.set_status(lead, Lead.Status.WON)
        counts = self._counts()
        self.assertEqual(counts[LeadEvent.Kind.RESEARCHED], 1)
        self.assertEqual(counts[LeadEvent.Kind.DECISION_MAKER], 1)
        self.assertEqual(counts[LeadEvent.Kind.MESSAGE], 1)
        self.assertEqual(counts[LeadEvent.Kind.FOLLOW_UP], 1)
        self.assertEqual(counts[LeadEvent.Kind.WON], 1)
        self.assertEqual(counts[LeadEvent.Kind.PROPOSAL], 1)  # implied by winning
        self.assertEqual(counts[LeadEvent.Kind.DISCOVERY], 1)

    def test_bulk_imports_do_not_count_as_research(self):
        for i in range(5):
            make_business(name=f"Map {i}", website="")
        self.assertEqual(self._counts()[LeadEvent.Kind.RESEARCHED], 0)

    def test_week_report_percent(self):
        lead = make_business(website="").lead
        leads.set_status(lead, Lead.Status.CALL_BOOKED)
        row = next(r for r in funnel.week_report()["rows"] if r["key"] == "discovery")
        self.assertEqual(row["done"], 1)
        self.assertEqual(row["percent"], 33)

    def test_plain_saves_record_nothing(self):
        """No hidden side effects: saving models directly never touches the funnel."""
        business = make_business(website="")
        lead = business.lead
        Person.objects.create(business=business, name="Ada Obi")
        OutreachMessage.objects.create(lead=lead)
        lead.status = Lead.Status.WON
        lead.save()
        self.assertFalse(LeadEvent.objects.exists())

    def test_same_status_again_is_not_counted_twice(self):
        lead = make_business(website="").lead
        leads.set_status(lead, Lead.Status.CALL_BOOKED)
        leads.set_status(lead, Lead.Status.CALL_BOOKED)
        self.assertEqual(self._counts()[LeadEvent.Kind.DISCOVERY], 1)

    def test_log_message_sets_contacted_and_follow_up_date(self):
        lead = make_business(website="").lead
        leads.log_message(lead, OutreachMessage())
        lead.refresh_from_db()
        self.assertEqual(lead.status, Lead.Status.CONTACTED)
        self.assertIsNotNone(lead.next_follow_up)

    def test_person_without_lead_is_saved(self):
        business = make_business(website="")
        Lead.objects.filter(business=business).delete()
        business.refresh_from_db()
        person = leads.add_person(Person(business=business, name="No Lead"))
        self.assertIsNotNone(person.pk)
        self.assertFalse(LeadEvent.objects.exists())


@scout_settings(**SENDER, DIGEST_TO="me@example.com", DIGEST_HOUR=7, SITE_BASE_URL="https://scout.test")
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class DigestTests(TestCase):
    def test_send_marks_opportunities_and_logs(self):
        Opportunity.objects.create(source="s", external_id="1", kind="tender", url="https://x", title="Portal build",
                                   score=80, suggested_offer="Bid")
        Opportunity.objects.create(source="s", external_id="2", kind="tender", url="https://x", title="Low", score=5)
        log = digest.send()
        self.assertTrue(log.ok)
        self.assertEqual(log.opportunities, 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Portal build", mail.outbox[0].body)
        self.assertIn("https://scout.test/opportunities/", mail.outbox[0].body)
        self.assertIn("Portal build", mail.outbox[0].alternatives[0][0])
        self.assertIsNotNone(Opportunity.objects.get(external_id="1").digested_at)
        self.assertEqual(digest.send().opportunities, 0)  # not repeated next time

    def test_due(self):
        morning = timezone.localtime().replace(hour=8, minute=0)
        early = morning.replace(hour=5)
        self.assertTrue(digest.due(morning))
        self.assertFalse(digest.due(early))
        DigestLog.objects.create(recipient="me@example.com", ok=True, sent_at=morning)
        self.assertFalse(digest.due(morning.replace(hour=9)))

    @scout_settings(DIGEST_TO="")
    def test_no_recipient(self):
        log = digest.send()
        self.assertFalse(log.ok)
        self.assertIn("DIGEST_TO", log.error)

    def test_send_failure_is_logged(self):
        with mock.patch("scout.services.digest.EmailMultiAlternatives.send", side_effect=OSError("smtp down")), \
                self.assertLogs("scout.digest", level="ERROR"):
            log = digest.send()
        self.assertFalse(log.ok)
        self.assertIn("smtp down", log.error)


@scout_settings(**SENDER, DIGEST_TO="me@example.com")
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class OpportunityPageTests(TestCase):
    def setUp(self):
        self._was = settings.HUEY.immediate
        settings.HUEY.immediate = True
        self.client.force_login(User.objects.create_user("tonye", password="pw-12345-long"))
        self.opp = Opportunity.objects.create(
            source="remotive", external_id="1", kind="dev_hiring", url="https://remotive.com/job/1",
            title="Senior Django Developer", company="Acme", location="Worldwide", remote=True, score=72,
            reasons=["+20 dev hiring signal"], suggested_offer="Offer to start on contract", posted_at=NOW,
            description="We need Django help.")

    def tearDown(self):
        settings.HUEY.immediate = self._was

    def test_pages_render(self):
        for name in ["opportunity_list", "sources", "funnel", "dashboard"]:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(f"scout:{name}")).status_code, 200)
        page = self.client.get(reverse("scout:opportunity_list"))
        self.assertContains(page, "Senior Django Developer")
        detail = self.client.get(self.opp.get_absolute_url())
        self.assertContains(detail, "We need Django help.")
        self.assertEqual(detail.context["form"].initial["city"], "")  # remote: no city guessed

    def test_filters(self):
        Opportunity.objects.create(source="world_bank", external_id="t", kind="tender", url="https://x",
                                   title="Portal tender", score=40)
        page = self.client.get(reverse("scout:opportunity_list"), {"kind": "tender"})
        self.assertContains(page, "Portal tender")
        self.assertNotContains(page, "Senior Django Developer")

    def test_interested_ignore_and_research_count(self):
        url = reverse("scout:opportunity_action", args=[self.opp.pk])
        self.client.post(url, {"action": "interested", "next": "https://evil.example/"})
        self.opp.refresh_from_db()
        self.assertEqual(self.opp.status, "interested")
        self.client.post(url, {"action": "ignore"})
        self.opp.refresh_from_db()
        self.assertEqual(self.opp.status, "ignored")
        self.assertEqual(funnel.counts_for_week(funnel.week_start())[LeadEvent.Kind.RESEARCHED], 1)
        hidden = self.client.get(reverse("scout:opportunity_list"))
        self.assertNotContains(hidden, "Senior Django Developer")

    def test_open_redirect_blocked(self):
        response = self.client.post(reverse("scout:opportunity_action", args=[self.opp.pk]),
                                    {"action": "interested", "next": "https://evil.example/"})
        self.assertEqual(response["Location"], reverse("scout:opportunity_list"))

    @mock.patch("scout.tasks.run_checks", return_value=1)
    def test_convert_to_lead(self, checks):
        response = self.client.post(reverse("scout:opportunity_convert", args=[self.opp.pk]), {
            "company": "Acme", "website": "acme.example", "country": "gb", "city": "", "check_website": "on"})
        self.opp.refresh_from_db()
        lead = self.opp.lead
        self.assertRedirects(response, lead.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(self.opp.status, "converted")
        self.assertEqual(lead.business.website, "https://acme.example/")
        self.assertEqual(lead.score, 72)
        self.assertIn("remotive.com/job/1", lead.notes)
        checks.assert_called_once()
        counts = funnel.counts_for_week(funnel.week_start())
        self.assertEqual(counts[LeadEvent.Kind.PROBLEM], 1)
        page = self.client.get(lead.get_absolute_url())
        self.assertContains(page, "The problem they posted")
        self.assertContains(page, "Decision-makers")
        self.assertContains(page, "linkedin.com/search/results/people/?keywords=Acme")

    def test_convert_needs_country(self):
        response = self.client.post(reverse("scout:opportunity_convert", args=[self.opp.pk]), {"company": "Acme", "country": ""})
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "required", status_code=400)

    def test_add_person_and_deal(self):
        lead = make_business(website="").lead
        url = lead.get_absolute_url()
        self.client.post(url, {"action": "add_person", "name": "Ada Obi", "role": "CTO",
                               "profile_url": "", "source_url": "https://acme.example/team", "notes": ""})
        self.assertEqual(lead.business.people.get().role, "CTO")
        bad = self.client.post(url, {"action": "update", "status": "call_booked", "notes": "", "deal_currency": "usd"})
        self.assertContains(bad, "Add the date and time of the call.")
        self.client.post(url, {"action": "update", "status": "call_booked", "notes": "", "deal_currency": "usd",
                               "deal_value": "1500", "discovery_call_at": "2026-12-20T10:30"})
        lead.refresh_from_db()
        self.assertEqual(lead.status, "call_booked")
        self.assertEqual(lead.deal_currency, "USD")
        funnel_page = self.client.get(reverse("scout:funnel"))
        self.assertContains(funnel_page, lead.business.name)

    @mock.patch("scout.tasks.collector.collect", return_value=[{"source": "remotive", "ok": True, "skipped": False,
                                                                "message": "Read 3, kept 1 that fit, 1 new.", "new": 1}])
    def test_collect_now(self, collect):
        response = self.client.post(reverse("scout:collect_now"), follow=True)
        self.assertContains(response, "1 new opportunity")
        self.assertEqual(Job.objects.get(kind="collect").status, "done")

    def test_send_digest_now(self):
        response = self.client.post(reverse("scout:send_digest_now"), follow=True)
        self.assertContains(response, "printed in the server window")
        self.assertEqual(DigestLog.objects.get().opportunities, 1)

    def test_api(self):
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION="Token " + Token.objects.create(user=User.objects.get()).key)
        data = api.get("/api/opportunities/", {"kind": "dev_hiring"}).json()
        self.assertEqual(data["count"], 1)
        self.assertEqual(api.patch(f"/api/opportunities/{self.opp.pk}/", {"status": "converted"}, format="json").status_code, 400)
        self.assertEqual(api.patch(f"/api/opportunities/{self.opp.pk}/", {"status": "interested"}, format="json").status_code, 200)
        week = api.get("/api/funnel/").json()
        self.assertEqual(week["steps"][0]["done"], 1)
        self.assertEqual(week["steps"][0]["target"], 40)


class SourceWarningTests(TestCase):
    """The pages say why nothing was read and let you retry, without the terminal."""

    def setUp(self):
        self._was = settings.HUEY.immediate
        settings.HUEY.immediate = True
        self.client.force_login(User.objects.create_user("tonye", password="pw-12345-long"))

    def tearDown(self):
        settings.HUEY.immediate = self._was

    def _state(self, key, minutes_ago, ok=True, message="Read 5, kept 2 that fit, 2 new."):
        SourceState.objects.update_or_create(source=key, defaults={
            "last_run_at": timezone.now() - dt.timedelta(minutes=minutes_ago), "last_ok": ok, "last_message": message})

    def test_manual_read_waits_an_hour_but_strict_source_waits_full_interval(self):
        now = timezone.now()
        self._state("jobicy", 30)
        self._state("remotive", 90)
        jobicy = SourceState.objects.get(source="jobicy")
        remotive = SourceState.objects.get(source="remotive")
        self.assertIsNotNone(collector.next_allowed(SOURCES["jobicy"], jobicy, now, manual=True))
        self.assertIsNone(collector.next_allowed(SOURCES["jobicy"], jobicy, now + dt.timedelta(minutes=31), manual=True))
        self.assertIsNotNone(collector.next_allowed(SOURCES["jobicy"], jobicy, now + dt.timedelta(minutes=31)))
        self.assertIsNotNone(collector.next_allowed(SOURCES["remotive"], remotive, now, manual=True))

    def test_failed_source_warning_on_opportunities_page(self):
        self._state("hn_freelance", 70, ok=False, message="Failed: could not find this month's thread")
        page = self.client.get(reverse("scout:opportunity_list"))
        self.assertContains(page, "Hacker News: Seeking freelancer failed last time.")
        self.assertContains(page, "Try again now")
        self.assertContains(page, reverse("scout:read_source_now", args=["hn_freelance"]))

    def test_failed_source_shows_retry_time_when_too_soon(self):
        self._state("hn_freelance", 10, ok=False, message="Failed: could not find this month's thread")
        page = self.client.get(reverse("scout:opportunity_list"))
        self.assertContains(page, "It will try again by itself after")
        self.assertNotContains(page, "Try again now")

    @override_settings(SCOUT=cfg(OPPORTUNITY_SOURCES=["jobicy", "remotive"]))
    def test_all_read_recently_explained(self):
        self._state("jobicy", 10)
        self._state("remotive", 10)
        page = self.client.get(reverse("scout:opportunity_list"))
        self.assertContains(page, "Every source was read recently")

    def test_read_now_button_reads_one_source(self):
        self._state("hn_freelance", 70, ok=False, message="Failed")
        with mock.patch("scout.tasks.collector.collect",
                        return_value=[{"source": "hn_freelance", "ok": True, "skipped": False,
                                       "message": "Read 4, kept 2 that fit, 2 new.", "new": 2}]) as run:
            response = self.client.post(reverse("scout:read_source_now", args=["hn_freelance"]), follow=True)
        run.assert_called_once_with(keys=["hn_freelance"], manual=True)
        self.assertContains(response, "Finished. 2 new opportunities.")
        self.assertEqual(Job.objects.get().label, "Hacker News: Seeking freelancer: read by you")

    def test_sources_page_shows_next_read_and_buttons(self):
        self._state("jobicy", 10)
        page = self.client.get(reverse("scout:sources"))
        self.assertContains(page, "Next read")
        self.assertContains(page, "Read now after")
        self.assertContains(page, reverse("scout:read_source_now", args=["himalayas"]))

    def test_unknown_source(self):
        response = self.client.post(reverse("scout:read_source_now", args=["nope"]), follow=True)
        self.assertContains(response, "Unknown source.")

    def test_summary_when_nothing_read(self):
        wait = timezone.now() + dt.timedelta(hours=2)
        text = collector.summary([{"source": "jobicy", "ok": True, "skipped": True, "message": "", "wait_until": wait}])
        self.assertIn("Nothing was read", text)
        self.assertIn(timezone.localtime(wait).strftime("%H:%M"), text)


@scout_settings(**SENDER, DIGEST_TO="me@example.com", DIGEST_HOUR=0)
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class HourlyTickTests(TestCase):
    def test_tick_collects_and_sends_digest_once(self):
        from scout import tasks

        ran = [{"source": "remotive", "ok": True, "skipped": False, "message": "Read 1, kept 1 that fit, 1 new.", "new": 1}]
        with mock.patch("scout.tasks.collector.collect", return_value=ran):
            tasks.hourly_tick.call_local()
            tasks.hourly_tick.call_local()
        self.assertEqual(Job.objects.filter(kind="collect").count(), 2)
        self.assertEqual(len(mail.outbox), 1)  # one digest per day

    def test_tick_without_runs_leaves_no_job(self):
        from scout import tasks

        skipped = [{"source": "remotive", "ok": True, "skipped": True, "message": "Read recently"}]
        with mock.patch("scout.tasks.collector.collect", return_value=skipped):
            tasks.hourly_tick.call_local()
        self.assertFalse(Job.objects.filter(kind="collect").exists())
