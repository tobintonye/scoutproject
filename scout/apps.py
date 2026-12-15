from django.apps import AppConfig


class ScoutConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "scout"
    verbose_name = "Website Health Scout"

    def ready(self):
        from . import signals  # noqa: F401
