import datetime as dt

import httpx
from django.test import TestCase

from scout.models import Business
from scout.services import companies_house as ch
from scout.services import overpass
from scout.services.importer import parse_csv, upsert_businesses

OVERPASS_JSON = {
    "elements": [
        {"type": "node", "id": 1, "tags": {
            "name": "Bright Smile Dental", "amenity": "dentist", "website": "brightsmile.example",
            "phone": "0161 000 0000;0161 000 0001", "addr:housenumber": "1", "addr:street": "High St",
            "addr:postcode": "M1 1AA", "addr:city": "Manchester"}},
        {"type": "way", "id": 2, "tags": {"name": "No Site Dental", "amenity": "dentist"}},
        {"type": "node", "id": 3, "tags": {"amenity": "dentist"}},
    ]
}


class OverpassTests(TestCase):
    def setUp(self):
        overpass._cooldown.clear()

    def test_clean_place_name(self):
        self.assertEqual(overpass.clean_place_name("port harcourt"), "Port Harcourt")
        self.assertEqual(overpass.clean_place_name("LAGOS"), "Lagos")
        self.assertEqual(overpass.clean_place_name("obio/akpor"), "Obio/Akpor")
        self.assertEqual(overpass.clean_place_name(" McAllen "), "McAllen")

    def test_overpass_error_page_moves_on_without_retrying(self):
        page = (
            '<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Strict//EN" '
            '"http://www.w3.org/TR/xhtml1/DTD/xhtml1-strict.dtd"><html><head><title>OSM3S Response</title></head>'
            '<body><p>The data included in this document is from www.openstreetmap.org.</p>'
            '<p><strong style="color:#FF0000">Error</strong>: line 3: parse error: Unknown query clause</p></body></html>'
        )
        calls = []

        def handler(request):
            calls.append(request.url.host)
            if request.url.host == "broken.test":
                return httpx.Response(200, text=page)
            return httpx.Response(200, json=OVERPASS_JSON)

        report = {}
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with self.assertLogs("scout.overpass", level="WARNING"):
            overpass.fetch("X", "amenity", "dentist", endpoints=["https://broken.test/api", "https://ok.test/api"],
                           user_agent="t", client=client, sleep=lambda s: None, report=report)
        self.assertEqual(calls, ["broken.test", "ok.test"])
        self.assertIn("Error: line 3: parse error: Unknown query clause", report["failures"][0])

        # The broken server is now tried last for a while.
        calls.clear()
        overpass.fetch("X", "amenity", "dentist", endpoints=["https://broken.test/api", "https://ok.test/api"],
                       user_agent="t", client=client, sleep=lambda s: None)
        self.assertEqual(calls, ["ok.test"])

    def test_rate_limit_page_is_retried_on_same_server(self):
        page = "<html><body><p><strong>Error</strong>: runtime error: open64: 0 Success /osm3s_osm_base Dispatcher_Client::request_read_and_idx::rate_limited. Please check /api/status</p></body></html>"
        answers = [httpx.Response(200, text=page), httpx.Response(200, json=OVERPASS_JSON)]
        client = httpx.Client(transport=httpx.MockTransport(lambda r: answers.pop(0)))
        with self.assertLogs("scout.overpass", level="WARNING"):
            rows = overpass.fetch("X", "amenity", "dentist", endpoints=["https://one.test/api"],
                                  user_agent="t", client=client, sleep=lambda s: None)
        self.assertEqual(len(rows), 2)
    def test_build_query(self):
        q = overpass.build_query('Manchester "City"', "amenity", "dentist", "gb", 50)
        self.assertIn('area["ISO3166-1"="GB"]', q)
        self.assertIn('area["name"="Manchester \\"City\\""]', q)
        self.assertIn('nwr["amenity"="dentist"]["name"](area.a)(area.c);', q)
        self.assertIn("out center tags 50;", q)
        self.assertIn('node["place"~', q)
        self.assertIn('nwr["amenity"="dentist"]["name"](around.p:10000);', q)
        self.assertLess(q.index("->.p;"), q.index("\n(\n"))  # place lookup sits outside the union
        no_radius = overpass.build_query("Leeds", "amenity", "dentist", "GB", 50, radius_km=0)
        self.assertNotIn("around", no_radius)

    def test_parse_elements(self):
        rows = overpass.parse_elements(OVERPASS_JSON, country="gb", area="Manchester", category="dentist")
        self.assertEqual(len(rows), 2)
        first = rows[0]
        self.assertEqual(first["website"], "https://brightsmile.example/")
        self.assertEqual(first["phone"], "0161 000 0000")
        self.assertEqual(first["address"], "1 High St, M1 1AA")
        self.assertEqual(first["source_ref"], "node/1")
        self.assertEqual(rows[1]["website"], "")
        self.assertEqual(rows[1]["city"], "Manchester")

    def test_fetch_posts_query(self):
        seen = {}

        def handler(request):
            seen["body"] = request.content.decode()
            return httpx.Response(200, json=OVERPASS_JSON)

        client = httpx.Client(transport=httpx.MockTransport(handler))
        rows = overpass.fetch("Manchester", "amenity", "dentist", country="GB", endpoints="https://overpass.test/api",
                              user_agent="t", client=client)
        self.assertEqual(len(rows), 2)
        self.assertIn("dentist", seen["body"])

    def test_retries_busy_server_then_moves_to_next(self):
        calls = []

        def handler(request):
            calls.append(request.url.host)
            if request.url.host == "busy.test":
                return httpx.Response(502)
            return httpx.Response(200, json=OVERPASS_JSON)

        pauses = []
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with self.assertLogs("scout.overpass", level="WARNING"):
            rows = overpass.fetch("Manchester", "amenity", "dentist", country="GB",
                                  endpoints=["https://busy.test/api", "https://spare.test/api"],
                                  user_agent="t", client=client, sleep=pauses.append)
        self.assertEqual(len(rows), 2)
        self.assertEqual(calls, ["busy.test"] * 3 + ["spare.test"])
        self.assertEqual(pauses, [5, 10])

    def test_error_page_and_failed_query_are_retried_elsewhere(self):
        calls = []

        def handler(request):
            calls.append(request.url.host)
            if request.url.host == "html.test":
                return httpx.Response(200, text="<html><body>Rate limit exceeded</body></html>")
            if request.url.host == "remark.test":
                return httpx.Response(200, json={"elements": [], "remark": "runtime error: Query timed out"})
            return httpx.Response(200, json=OVERPASS_JSON)

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with self.assertLogs("scout.overpass", level="WARNING") as logs:
            rows = overpass.fetch("X", "amenity", "dentist",
                                  endpoints=["https://html.test/api", "https://remark.test/api", "https://ok.test/api"],
                                  user_agent="t", client=client, sleep=lambda s: None, attempts=2)
        self.assertEqual(len(rows), 2)
        self.assertEqual(calls, ["html.test", "html.test", "remark.test", "remark.test", "ok.test"])
        self.assertIn("Rate limit exceeded", "\n".join(logs.output))

    def test_empty_result_is_not_an_error(self):
        client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"elements": []})))
        rows = overpass.fetch("Nowhere", "amenity", "dentist", endpoints=["https://ok.test/api"],
                              user_agent="t", client=client, sleep=lambda s: None)
        self.assertEqual(rows, [])

    def test_all_servers_fail(self):
        def handler(request):
            if request.url.host == "bad.test":
                return httpx.Response(400, text="syntax error")
            raise httpx.ConnectTimeout("timed out", request=request)

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with self.assertRaises(overpass.OverpassError) as ctx, self.assertLogs("scout.overpass", level="WARNING"):
            overpass.fetch("X", "amenity", "dentist", endpoints=["https://bad.test/api", "https://slow.test/api"],
                           user_agent="t", client=client, sleep=lambda s: None)
        message = str(ctx.exception)
        self.assertIn("bad.test: HTTP 400", message)
        self.assertIn("slow.test: no answer in time", message)


class ImporterTests(TestCase):
    def test_create_then_update_without_blanking(self):
        rows = overpass.parse_elements(OVERPASS_JSON, country="GB", area="Manchester", category="dentist")
        created, updated, ids = upsert_businesses(rows, Business.Source.OSM)
        self.assertEqual((created, updated, len(ids)), (2, 0, 2))
        self.assertTrue(all(hasattr(Business.objects.get(pk=i), "lead") for i in ids))

        rows[1]["phone"] = "0161 999 9999"
        rows[0]["phone"] = ""
        created, updated, ids = upsert_businesses(rows, Business.Source.OSM)
        self.assertEqual((created, updated), (0, 1))
        self.assertEqual(Business.objects.get(source_ref="node/1").phone, "0161 000 0000")
        self.assertEqual(Business.objects.get(source_ref="way/2").phone, "0161 999 9999")

    def test_dedupe_by_domain_across_sources(self):
        upsert_businesses([{"name": "Bright Smile", "country": "GB", "website": "https://www.brightsmile.example"}], Business.Source.CSV)
        created, updated, _ = upsert_businesses(
            [{"name": "Bright Smile Dental Ltd", "country": "gb", "website": "brightsmile.example", "city": "Manchester"}],
            Business.Source.CSV,
        )
        self.assertEqual((created, updated), (0, 1))
        self.assertEqual(Business.objects.count(), 1)

    def test_parse_csv(self):
        text = "﻿Name,Country,Website\nA Ltd,gb,a.example\n,GB,x\nB,Nigeria,\nC,NG,\n"
        rows, errors = parse_csv(text)
        self.assertEqual([r["name"] for r in rows], ["A Ltd", "C"])
        self.assertEqual(rows[0]["country"], "GB")
        self.assertEqual(len(errors), 2)

    def test_parse_csv_missing_column(self):
        rows, errors = parse_csv("name,website\nA,a.com\n")
        self.assertEqual(rows, [])
        self.assertIn("country", errors[0])


class CompaniesHouseTests(TestCase):
    def test_map_company_type(self):
        self.assertEqual(ch.map_company_type("ltd"), "limited")
        self.assertEqual(ch.map_company_type("private-limited-guarant-nsc"), "limited")
        self.assertEqual(ch.map_company_type("llp"), "llp")
        self.assertEqual(ch.map_company_type("charitable-incorporated-organisation"), "other")
        self.assertEqual(ch.map_company_type(""), "unknown")

    def test_normalize_name(self):
        self.assertEqual(ch.normalize_name("Bright Smile Dental Ltd."), "bright smile dental")
        self.assertEqual(ch.normalize_name("The Smith & Sons Limited"), "smith and sons")

    def _api(self, items):
        def handler(request):
            if request.url.path == "/search/companies":
                return httpx.Response(200, json={"items": items})
            return httpx.Response(200, json={"items": [
                {"company_name": "NEW CLINIC LTD", "company_number": "15000001", "company_type": "ltd",
                 "registered_office_address": {"address_line_1": "2 Road", "locality": "Leeds", "postal_code": "LS1 1AA"},
                 "sic_codes": ["86230"]}]})

        return ch.CompaniesHouse("key", client=httpx.Client(base_url="https://ch.test", transport=httpx.MockTransport(handler)))

    def test_confirm_business(self):
        b = Business.objects.create(name="Bright Smile Dental", country="GB", address="1 High St, M1 1AA")
        api = self._api([
            {"title": "BRIGHT SMILE DENTAL LTD", "company_number": "111", "company_type": "ltd", "company_status": "dissolved", "address_snippet": "Elsewhere"},
            {"title": "BRIGHT SMILE DENTAL LIMITED", "company_number": "222", "company_type": "ltd", "company_status": "active", "address_snippet": "1 High St, Manchester, M1 1AA"},
            {"title": "BRIGHT SMILES CO", "company_number": "333", "company_type": "ltd", "company_status": "active"},
        ])
        match = ch.confirm_business(b, api)
        b.refresh_from_db()
        self.assertEqual(match["company_number"], "222")
        self.assertEqual(b.company_type, "limited")
        self.assertEqual(b.company_number, "222")

    def test_no_match_leaves_unknown(self):
        b = Business.objects.create(name="Someone Plumbing", country="GB")
        self.assertIsNone(ch.confirm_business(b, self._api([{"title": "OTHER LTD"}])))
        b.refresh_from_db()
        self.assertEqual(b.company_type, "unknown")

    def test_new_companies_rows(self):
        api = self._api([])
        items = api.new_companies(dt.date(2026, 12, 1), dt.date(2026, 12, 11), "86230")
        rows = ch.rows_from_new_companies(items, "Dental practices")
        self.assertEqual(rows[0]["name"], "NEW CLINIC LTD")
        self.assertEqual(rows[0]["company_type"], "limited")
        self.assertEqual(rows[0]["city"], "Leeds")
        self.assertEqual(rows[0]["source_ref"], "15000001")
