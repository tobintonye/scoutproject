from django.conf import settings


def sender(request):
    """Expose sender details to every template (audit pages, footers)."""
    return {"sender": settings.SCOUT}
