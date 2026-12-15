from django.urls import path

from . import views, views_opportunities as opp

app_name = "scout"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("opportunities/", opp.opportunity_list, name="opportunity_list"),
    path("opportunities/collect/", opp.collect_now, name="collect_now"),
    path("opportunities/sources/", opp.sources, name="sources"),
    path("opportunities/sources/<slug:key>/read/", opp.read_source_now, name="read_source_now"),
    path("opportunities/digest/", opp.send_digest_now, name="send_digest_now"),
    path("opportunities/<int:pk>/", opp.opportunity_detail, name="opportunity_detail"),
    path("opportunities/<int:pk>/action/", opp.opportunity_action, name="opportunity_action"),
    path("opportunities/<int:pk>/convert/", opp.opportunity_convert, name="opportunity_convert"),
    path("funnel/", opp.funnel_view, name="funnel"),
    path("leads/", views.lead_list, name="lead_list"),
    path("leads/check/", views.bulk_check, name="bulk_check"),
    path("leads/<int:pk>/", views.lead_detail, name="lead_detail"),
    path("leads/<int:pk>/compose/", views.compose_preview, name="compose_preview"),
    path("businesses/new/", views.business_create, name="business_create"),
    path("businesses/<int:pk>/edit/", views.business_edit, name="business_edit"),
    path("discover/", views.discover, name="discover"),
    path("discover/jobs/", views.jobs_partial, name="jobs_partial"),
    path("discover/csv/", views.import_csv, name="import_csv"),
    path("discover/companies-house/", views.new_companies, name="new_companies"),
    path("templates/", views.template_list, name="template_list"),
    path("templates/new/", views.template_edit, name="template_create"),
    path("templates/<int:pk>/", views.template_edit, name="template_edit"),
    path("suppression/", views.suppression_list, name="suppression_list"),
    path("audit/<uuid:token>/", views.audit, name="audit"),
    path("audit/<uuid:token>/pdf/", views.audit_pdf, name="audit_pdf"),
]
