from django.urls import path

from . import views

app_name = "scout"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("leads/", views.lead_list, name="lead_list"),
    path("leads/check/", views.bulk_check, name="bulk_check"),
    path("leads/<int:pk>/", views.lead_detail, name="lead_detail"),
    path("leads/<int:pk>/compose/", views.compose_preview, name="compose_preview"),
    path("businesses/new/", views.business_create, name="business_create"),
    path("businesses/<int:pk>/edit/", views.business_edit, name="business_edit"),
    path("discover/", views.discover, name="discover"),
    path("discover/csv/", views.import_csv, name="import_csv"),
    path("discover/companies-house/", views.new_companies, name="new_companies"),
    path("templates/", views.template_list, name="template_list"),
    path("templates/new/", views.template_edit, name="template_create"),
    path("templates/<int:pk>/", views.template_edit, name="template_edit"),
    path("suppression/", views.suppression_list, name="suppression_list"),
    path("audit/<uuid:token>/", views.audit, name="audit"),
    path("audit/<uuid:token>/pdf/", views.audit_pdf, name="audit_pdf"),
]
