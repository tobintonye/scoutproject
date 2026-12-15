import datetime as dt

from django import forms

from .models import Business, Contact, Lead, MessageTemplate, Opportunity, OutreachMessage, Person, Suppression
from .services.companies_house import SIC_CHOICES
from .services.overpass import PRESET_CHOICES


class StyledMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                continue
            widget.attrs.setdefault("class", "input")


class DiscoverForm(StyledMixin, forms.Form):
    area = forms.CharField(help_text="City or district name exactly as OpenStreetMap spells it, e.g. Manchester, Port Harcourt")
    country = forms.CharField(max_length=2, help_text="Two-letter code, e.g. GB, NG, US")
    preset = forms.ChoiceField(choices=[("", "Custom tag (below)")] + PRESET_CHOICES, required=False, label="Business type")
    custom_tag = forms.CharField(required=False, help_text="Only for custom: key=value, e.g. office=architect")
    radius_km = forms.IntegerField(
        min_value=0, max_value=50, initial=10, required=False, label="Also search within (km)",
        help_text="Distance from the city centre point. Catches cities that spread across several "
                  "boundaries, like Port Harcourt. 0 searches only inside the named boundary.",
    )
    limit = forms.IntegerField(min_value=1, max_value=500, initial=100)
    check_after = forms.BooleanField(required=False, initial=True, label="Check the websites straight after importing")

    def clean_area(self):
        from .services.overpass import clean_place_name

        return clean_place_name(self.cleaned_data["area"])

    def clean_country(self):
        value = self.cleaned_data["country"].strip().upper()
        if len(value) != 2 or not value.isalpha():
            raise forms.ValidationError("Use a two-letter country code.")
        return value

    def clean(self):
        data = super().clean()
        if not data.get("preset"):
            tag = (data.get("custom_tag") or "").strip()
            if "=" not in tag:
                raise forms.ValidationError("Choose a business type or enter a custom tag like office=architect.")
            key, value = (p.strip() for p in tag.split("=", 1))
            if not key or not value:
                raise forms.ValidationError("Custom tag must look like key=value.")
            data["tag"] = (key, value)
        return data


class CsvImportForm(StyledMixin, forms.Form):
    file = forms.FileField(help_text="Columns: name, country (required); website, phone, city, address, category, company_number")
    check_after = forms.BooleanField(required=False, initial=True, label="Check the websites after importing")


class NewCompaniesForm(StyledMixin, forms.Form):
    days = forms.IntegerField(min_value=1, max_value=60, initial=14, label="Incorporated in the last N days")
    sic_group = forms.ChoiceField(choices=[("", "Custom SIC codes (below)")] + SIC_CHOICES, required=False, label="Industry")
    sic_codes = forms.CharField(required=False, help_text="Comma-separated, e.g. 86230,69201")
    size = forms.IntegerField(min_value=1, max_value=500, initial=100, label="Max results")

    def date_range(self):
        today = dt.date.today()
        return today - dt.timedelta(days=self.cleaned_data["days"]), today


class LeadUpdateForm(StyledMixin, forms.ModelForm):
    discovery_call_at = forms.DateTimeField(
        required=False, label="Discovery call",
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"],
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
    )

    class Meta:
        model = Lead
        fields = ["status", "next_follow_up", "discovery_call_at", "deal_value", "deal_currency", "notes"]
        labels = {"deal_value": "Deal value", "deal_currency": "Currency"}
        widgets = {
            "next_follow_up": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "notes": forms.Textarea(attrs={"rows": 4}),
        }

    def clean_deal_currency(self):
        return (self.cleaned_data.get("deal_currency") or "").strip().upper()[:3]

    def clean(self):
        data = super().clean()
        if data.get("status") == Lead.Status.CALL_BOOKED and not data.get("discovery_call_at"):
            self.add_error("discovery_call_at", "Add the date and time of the call.")
        return data


class PersonForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Person
        fields = ["name", "role", "profile_url", "source_url", "notes"]
        labels = {"profile_url": "Profile (LinkedIn or team page)", "source_url": "Found on (URL)"}


class ConvertForm(StyledMixin, forms.Form):
    company = forms.CharField(max_length=255)
    website = forms.CharField(max_length=500, required=False, help_text="Their own website, if you know it")
    country = forms.CharField(max_length=2, help_text="Where the business is, two letters: GB, NG, US...")
    city = forms.CharField(max_length=120, required=False)
    check_website = forms.BooleanField(required=False, initial=True, label="Check their website too")

    def clean_country(self):
        value = self.cleaned_data["country"].strip().upper()
        if len(value) != 2 or not value.isalpha():
            raise forms.ValidationError("Use a two-letter country code.")
        return value

    def clean_website(self):
        from .services.urls import normalize_url

        return normalize_url(self.cleaned_data.get("website", ""))


class OpportunityFilterForm(StyledMixin, forms.Form):
    STATUS_CHOICES = [("open", "New and interested"), ("", "Any status")] + list(Opportunity.Status.choices)

    q = forms.CharField(required=False, label="Search")
    kind = forms.ChoiceField(choices=[("", "Any type")] + list(Opportunity.Kind.choices), required=False, label="Type")
    source = forms.ChoiceField(choices=[], required=False)
    status = forms.ChoiceField(choices=STATUS_CHOICES, required=False, initial="open")
    min_score = forms.IntegerField(required=False, min_value=0, max_value=100, label="Min score")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .services.opportunities.registry import SOURCES

        self.fields["source"].choices = [("", "Any source")] + [(k, v.label) for k, v in SOURCES.items()]


class BusinessForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Business
        fields = ["name", "category", "website", "phone", "address", "city", "country", "company_type", "company_number"]


class ContactForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Contact
        fields = ["kind", "value", "person_name", "source_url", "basis"]
        labels = {"value": "Email, number or URL", "source_url": "Found on (URL)"}

    def clean(self):
        data = super().clean()
        if data.get("kind") == Contact.Kind.EMAIL:
            forms.EmailField().clean(data.get("value"))
            data["value"] = data["value"].strip().lower()
        return data


class OutreachForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = OutreachMessage
        fields = ["channel", "contact", "template", "is_follow_up", "subject", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 14})}

    def __init__(self, *args, lead=None, **kwargs):
        super().__init__(*args, **kwargs)
        if lead is not None:
            self.fields["contact"].queryset = lead.business.contacts.all()
        self.fields["contact"].required = False
        self.fields["template"].required = False


class TemplateForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = MessageTemplate
        fields = ["name", "subject", "body", "is_follow_up"]
        widgets = {"body": forms.Textarea(attrs={"rows": 12})}


class SuppressionForm(StyledMixin, forms.ModelForm):
    class Meta:
        model = Suppression
        fields = ["value", "reason"]
        labels = {"value": "Email or domain"}


class LeadFilterForm(StyledMixin, forms.Form):
    q = forms.CharField(required=False, label="Search")
    status = forms.ChoiceField(choices=[("", "Any status")] + list(Lead.Status.choices), required=False)
    country = forms.CharField(required=False, max_length=2)
    category = forms.CharField(required=False)
    min_score = forms.IntegerField(required=False, min_value=0, max_value=100, label="Min score")
    due = forms.BooleanField(required=False, label="Follow-up due")
