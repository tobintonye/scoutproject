import io
from unittest import mock

import httpx
from django.core.management import call_command
from django.test import TestCase

from scout.services import overpass
from scout.services.checker import SiteReport
from scout.services.regions import continent_of

from .test_sources import OVERPASS_JSON

DEFAULTS = ["https://overpass.private.coffee/api/interpreter", "https://ovp.dresel.systems/api/interpreter"]


class RegionTests(TestCase):
    def setUp(self):
        overpass._cooldown.clear()
    def test_continents(self):
        self.assertEqual(continent_of("ng"), "africa")
        self.assertEqual(continent_of("GB"), "europe")
        self.assertEqual(continent_of("US"), "north_america")
        self.assertEqual(continent_of("IN"), "asia")
        self.assertIsNone(continent_of("ZZ"))

    def test_dresel_goes_to_the_right_continent(self):
        ng, _ = overpass.resolve_endpoints(DEFAULTS, "NG")
        self.assertEqual(ng, ["https://overpass.private.coffee/api/interpreter", "https://ovp.dresel.systems/api-af/interpreter"])
        gb, _ = overpass.resolve_endpoints(",".join(DEFAULTS), "GB")
        self.assertEqual(gb[1], "https://ovp.dresel.systems/api/interpreter")
        us, _ = overpass.resolve_endpoints(["https://ovp.dresel.systems/api-oc/interpreter"], "US")
        self.assertEqual(us, ["https://ovp.dresel.systems/api-na/interpreter"])

    def test_unknown_country_skips_regional_server(self):
        endpoints, notes = overpass.resolve_endpoints(DEFAULTS, "")
        self.assertEqual(endpoints, [DEFAULTS[0]])
        self.assertIn("skipped", notes[0])

    def test_report_names_server_and_failures(self):
        def handler(request):
            if request.url.host == "overpass.private.coffee":
                return httpx.Response(200, text="<html>Checking your browser</html>")
            self.assertEqual(request.url.path, "/api-af/interpreter")
            return httpx.Response(200, json=OVERPASS_JSON)

        report = {}
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with self.assertLogs("scout.overpass", level="WARNING"):
            rows = overpass.fetch("Port Harcourt", "amenity", "school", country="NG", endpoints=DEFAULTS,
                                  user_agent="t", client=client, sleep=lambda s: None, report=report)
        self.assertEqual(len(rows), 2)
        self.assertEqual(report["server"], "ovp.dresel.systems/api-af")
        self.assertIn("Checking your browser", report["failures"][0])


class DoctorTests(TestCase):
    def setUp(self):
        overpass._cooldown.clear()
    def test_doctor_reports_each_service(self):
        def handler(request):
            from urllib.parse import parse_qs
            body = parse_qs(request.content.decode()).get("data", [""])[0]
            if request.url.host == "overpass.private.coffee":
                return httpx.Response(502)
            if 'node["place"]' in body and "out tags 10" in body:
                return httpx.Response(200, json={"elements": [{"type": "node", "tags": {"place": "city"}}]})
            return httpx.Response(200, json=OVERPASS_JSON)

        real_client = httpx.Client

        def fake_client(*args, **kwargs):
            kwargs.pop("transport", None)
            return real_client(*args, transport=httpx.MockTransport(handler), **kwargs)

        async def fake_check_many(items, **kwargs):
            return {1: SiteReport(checked_url="https://x/", final_url="https://x/", http_status=200,
                                  reachable=True, https_ok=True, response_ms=120)}

        out = io.StringIO()
        with mock.patch("httpx.Client", side_effect=fake_client), \
                mock.patch("scout.management.commands.scout_doctor.check_many", fake_check_many), \
                mock.patch("scout.services.overpass.time.sleep"):
            call_command("scout_doctor", "--area", "Port Harcourt", "--country", "NG", "--type", "school", stdout=out)
        text = out.getvalue()
        self.assertIn("region: africa", text)
        self.assertIn("ovp.dresel.systems/api-af/interpreter", text)
        self.assertIn("exists on the map as: node city", text)
        self.assertIn("Business search found 2", text)
        self.assertIn("HTTP 502", text)
        self.assertIn("busy", text)
        self.assertIn("Loaded https://x/", text)
        self.assertIn("Everything needed is working.", text)
