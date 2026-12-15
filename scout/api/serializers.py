from rest_framework import serializers

from scout.models import Business, CheckRun, Contact, Finding, Lead, Opportunity, OutreachMessage, Person, Suppression
from scout.services.outreach import audit_link


class BusinessSerializer(serializers.ModelSerializer):
    class Meta:
        model = Business
        fields = [
            "id", "name", "category", "address", "city", "country", "phone", "website",
            "source", "source_ref", "company_type", "company_number", "created_at",
        ]
        read_only_fields = ["source", "source_ref", "created_at"]

    def validate_country(self, value):
        value = (value or "").upper()
        if len(value) != 2 or not value.isalpha():
            raise serializers.ValidationError("Use a two-letter country code.")
        return value


class FindingSerializer(serializers.ModelSerializer):
    class Meta:
        model = Finding
        fields = ["code", "title", "detail", "points"]


class CheckRunSerializer(serializers.ModelSerializer):
    findings = FindingSerializer(many=True, read_only=True)

    class Meta:
        model = CheckRun
        fields = [
            "id", "status", "checked_url", "final_url", "http_status", "reachable", "https_ok",
            "ssl_expires", "response_ms", "pagespeed_mobile", "contact_page_url", "notes", "score",
            "created_at", "findings",
        ]


class LeadSerializer(serializers.ModelSerializer):
    business = BusinessSerializer(read_only=True)
    latest_run = CheckRunSerializer(read_only=True)
    audit_url = serializers.SerializerMethodField()

    class Meta:
        model = Lead
        fields = ["id", "business", "score", "status", "next_follow_up", "discovery_call_at", "deal_value",
                  "deal_currency", "notes", "last_checked_at", "latest_run", "audit_url"]
        read_only_fields = ["score", "last_checked_at"]

    def get_audit_url(self, obj):
        return audit_link(obj) if obj.latest_run else None


class ContactSerializer(serializers.ModelSerializer):
    class Meta:
        model = Contact
        fields = ["id", "business", "kind", "value", "person_name", "source_url", "basis", "captured_at"]
        read_only_fields = ["captured_at"]

    def validate(self, data):
        if data.get("kind", Contact.Kind.EMAIL) == Contact.Kind.EMAIL:
            serializers.EmailField().run_validation(data.get("value"))
            data["value"] = data["value"].strip().lower()
        return data


class OutreachMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = OutreachMessage
        fields = ["id", "lead", "contact", "channel", "subject", "body", "template", "is_follow_up", "sent_at", "replied"]
        read_only_fields = ["lead", "sent_at", "replied"]


class SuppressionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Suppression
        fields = ["id", "value", "reason", "created_at"]
        read_only_fields = ["created_at"]


class OpportunitySerializer(serializers.ModelSerializer):
    class Meta:
        model = Opportunity
        fields = ["id", "source", "kind", "title", "company", "url", "location", "country", "remote", "posted_at",
                  "deadline", "value_text", "score", "reasons", "matched", "suggested_offer", "status", "lead",
                  "first_seen_at"]
        read_only_fields = [f for f in fields if f != "status"]

    def validate_status(self, value):
        if value == Opportunity.Status.CONVERTED:
            raise serializers.ValidationError("Convert an opportunity from its page in the app.")
        return value


class PersonSerializer(serializers.ModelSerializer):
    class Meta:
        model = Person
        fields = ["id", "business", "name", "role", "profile_url", "source_url", "notes", "created_at"]
        read_only_fields = ["created_at"]
