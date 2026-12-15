"""Every way of working a lead (web page, API, admin) records its funnel step.

These replace the old Django signals: each entry point calls scout.services.leads.
"""

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from scout.models import Lead, LeadEvent, OutreachMessage, Person
from scout.services import funnel

from .helpers import SENDER, make_business, make_contact, scout_settings


def counts():
    return funnel.counts_for_week(funnel.week_start())


@scout_settings(**SENDER)
class LeadActionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser("tonye", "t@example.com", "pw-12345-long")
        self.client.force_login(self.user)
        self.business = make_business(name="Test Company", website="", country="NG")
        self.lead = self.business.lead
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION="Token " + Token.objects.create(user=self.user).key)
        self._was = settings.HUEY.immediate
        settings.HUEY.immediate = True

    def tearDown(self):
        settings.HUEY.immediate = self._was

    # Web pages -------------------------------------------------------------

    def test_web_add_person(self):
        self.client.post(self.lead.get_absolute_url(), {
            "action": "add_person", "name": "Ada Obi", "role": "CTO", "profile_url": "",
            "source_url": "https://acme.example/team", "notes": ""})
        self.assertEqual(counts()[LeadEvent.Kind.DECISION_MAKER], 1)
        self.assertEqual(counts()[LeadEvent.Kind.RESEARCHED], 1)

    def test_web_log_message(self):
        contact = make_contact(self.business, value="me@example.com", source_url="https://acme.example/contact")
        response = self.client.post(self.lead.get_absolute_url(), {
            "action": "log_outreach", "channel": "email", "contact": contact.pk,
            "subject": "Hello", "body": "Hi", "is_follow_up": ""}, follow=True)
        self.assertContains(response, "Outreach logged.")
        self.assertEqual(counts()[LeadEvent.Kind.MESSAGE], 1)
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, Lead.Status.CONTACTED)

    def test_web_status_won_counts_earlier_steps(self):
        self.client.post(self.lead.get_absolute_url(), {
            "action": "update", "status": "won", "notes": "", "deal_value": "1000", "deal_currency": "USD"})
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, Lead.Status.WON)
        c = counts()
        self.assertEqual((c[LeadEvent.Kind.WON], c[LeadEvent.Kind.PROPOSAL], c[LeadEvent.Kind.DISCOVERY]), (1, 1, 1))

    def test_web_saving_notes_only_records_no_status_step(self):
        self.client.post(self.lead.get_absolute_url(), {
            "action": "update", "status": self.lead.status, "notes": "Called reception", "deal_currency": "USD"})
        self.assertEqual(counts()[LeadEvent.Kind.WON], 0)
        self.assertEqual(counts()[LeadEvent.Kind.DISCOVERY], 0)

    def test_web_opt_out_marks_do_not_contact(self):
        contact = make_contact(self.business, value="me@example.com")
        self.client.post(self.lead.get_absolute_url(), {"action": "suppress_contact", "contact_id": contact.pk})
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.status, Lead.Status.DO_NOT_CONTACT)
        self.assertIsNone(self.lead.next_follow_up)

    # API ---------------------------------------------------------------------

    def test_api_status_change(self):
        response = self.api.patch(f"/api/leads/{self.lead.pk}/", {"status": "proposal_sent"}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        c = counts()
        self.assertEqual((c[LeadEvent.Kind.PROPOSAL], c[LeadEvent.Kind.DISCOVERY], c[LeadEvent.Kind.WON]), (1, 1, 0))

    def test_api_add_person(self):
        response = self.api.post("/api/people/", {"business": self.business.pk, "name": "Ada Obi", "role": "CEO",
                                  "source_url": "https://acme.example/team"},
                                 format="json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["name"], "Ada Obi")
        self.assertEqual(counts()[LeadEvent.Kind.DECISION_MAKER], 1)

    def test_api_log_message(self):
        contact = make_contact(self.business, value="me@example.com", source_url="https://acme.example/contact")
        response = self.api.post(f"/api/leads/{self.lead.pk}/outreach/",
                                 {"contact": contact.pk, "channel": "email", "subject": "Hi", "body": "Hello"},
                                 format="json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(OutreachMessage.objects.get().lead, self.lead)
        self.assertEqual(counts()[LeadEvent.Kind.MESSAGE], 1)

    # Admin -------------------------------------------------------------------

    def test_admin_status_change(self):
        url = reverse("admin:scout_lead_change", args=[self.lead.pk])
        page = self.client.get(url)
        form = page.context["adminform"].form
        data = {k: ("" if v is None else v) for k, v in form.initial.items()}
        data.update({"business": self.business.pk, "status": "call_booked",
                     "discovery_call_at_0": "2026-12-20", "discovery_call_at_1": "10:00:00"})
        data = {k: v for k, v in data.items() if v is not None and not isinstance(v, (list, dict))}
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and
                         response.context["adminform"].form.errors)
        self.assertEqual(counts()[LeadEvent.Kind.DISCOVERY], 1)

    def test_admin_add_person(self):
        response = self.client.post(reverse("admin:scout_person_add"), {
            "business": self.business.pk, "name": "Ada Obi", "role": "CEO", "profile_url": "",
            "source_url": "https://acme.example/team", "notes": ""})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Person.objects.get().name, "Ada Obi")
        self.assertEqual(counts()[LeadEvent.Kind.DECISION_MAKER], 1)
