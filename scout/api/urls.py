from django.urls import include, path
from rest_framework.authtoken.views import obtain_auth_token
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register("businesses", views.BusinessViewSet, basename="business")
router.register("leads", views.LeadViewSet, basename="lead")
router.register("contacts", views.ContactViewSet, basename="contact")
router.register("suppressions", views.SuppressionViewSet, basename="suppression")
router.register("opportunities", views.OpportunityViewSet, basename="opportunity")
router.register("people", views.PersonViewSet, basename="person")
router.register("funnel", views.FunnelView, basename="funnel")

urlpatterns = [
    path("token/", obtain_auth_token, name="api_token"),
    path("", include(router.urls)),
]
