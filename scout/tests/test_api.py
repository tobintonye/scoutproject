import datetime as dt
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from scout.models import Business, Lead, OutreachMessage
from scout.services.runner import run_checks

from .helpers import OLD_HTML, SENDER, make_business, make_contact, scout_settings, site_transport


def fake_run_checks(ids, **kw):
    return run_checks(ids, transport=site_transport({"old.example": OLD_HTML}), cert_lookup=None, today=dt.date(2026, 12, 11))


@scout_settings(**SENDER)
class ApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("tonye", password="pw-12345-long")
        self.api = APIClient()
        token = Token.objects.create(user=self.user)
        self.api.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        self.business = make_business(website="https://old.example/", company_type=Business.CompanyType.LIMITED)
        fake_run_checks([self.business.pk])
        self.lead = Lead.objects.get(business=self.business)
        self._was_immediate = settings.HUEY.immediate
        settings.HUEY.immediate = True

    def tearDown(self):
        settings.HUEY.immediate = self._was_immediate

    def test_auth_required(self):
        self.assertIn(APIClient().get("/api/leads/").status_code, (401, 403))

    def test_token_endpoint(self):
        response = APIClient().post("/api/token/", {"username": "tonye", "password": "pw-12345-long"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("token", response.json())

    def test_list_leads_with_findings(self):
        make_business(name="Quiet", country="NG", website="")
        data = self.api.get("/api/leads/", {"country": "GB", "min_score": 10}).json()
        self.assertEqual(data["count"], 1)
        lead = data["results"][0]
        self.assertEqual(lead["score"], 50)
        self.assertEqual(len(lead["latest_run"]["findings"]), 4)
        self.assertTrue(lead["audit_url"].endswith(f"/audit/{self.lead.audit_token}/"))

    def test_patch_status(self):
        response = self.api.patch(f"/api/leads/{self.lead.pk}/", {"status": "lost", "notes": "Not now"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, "lost")

    def test_create_business_and_contact(self):
        response = self.api.post("/api/businesses/", {"name": "API Biz", "country": "ng", "website": "https://api.example/"}, format="json")
        self.assertEqual(response.status_code, 201)
        biz = Business.objects.get(name="API Biz")
        self.assertEqual(biz.country, "NG")
        self.assertEqual(biz.source, "manual")
        bad = self.api.post("/api/contacts/", {"business": biz.pk, "kind": "email", "value": "not-an-email",
                                               "source_url": "https://api.example/contact"}, format="json")
        self.assertEqual(bad.status_code, 400)

    def test_compliance_and_outreach(self):
        contact = make_contact(self.business, value="info@old.example", source_url="https://old.example/contact")
        data = self.api.get(f"/api/leads/{self.lead.pk}/compliance/", {"contact": contact.pk}).json()
        self.assertTrue(data["can_send"])

        response = self.api.post(f"/api/leads/{self.lead.pk}/outreach/",
                                 {"contact": contact.pk, "channel": "email", "subject": "Hi", "body": "Body"}, format="json")
        self.assertEqual(response.status_code, 201)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, Lead.Status.CONTACTED)

        response = self.api.post(f"/api/leads/{self.lead.pk}/outreach/",
                                 {"contact": contact.pk, "channel": "email", "is_follow_up": True}, format="json")
        self.assertEqual(response.status_code, 201)

        self.business.company_type = Business.CompanyType.SOLE_TRADER
        self.business.save()
        response = self.api.post(f"/api/leads/{self.lead.pk}/outreach/",
                                 {"contact": contact.pk, "channel": "email", "is_follow_up": True}, format="json")
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json()["can_send"])
        self.assertEqual(OutreachMessage.objects.count(), 2)

    @mock.patch("scout.tasks.run_checks", side_effect=fake_run_checks)
    def test_check_action(self, patched):
        response = self.api.post(f"/api/leads/{self.lead.pk}/check/")
        self.assertEqual(response.status_code, 200)
        patched.assert_called_once()

    def test_suppressions(self):
        response = self.api.post("/api/suppressions/", {"value": "Opted@Out.example", "reason": "asked"}, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["value"], "opted@out.example")
