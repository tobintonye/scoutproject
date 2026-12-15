"""Django settings for Website Health Scout.

All machine-specific values come from environment variables, loaded from a
.env file in the project root (see .env.example).
"""

import os
from pathlib import Path
import dj_database_url
from dotenv import load_dotenv
from huey import SqliteHuey

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env(name, default=""):
    return os.environ.get(name, default)


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [v.strip() for v in env(name, default).split(",") if v.strip()]


def env_targets(name, default):
    """Parse "researched=40,won=1" into {"researched": 40, "won": 1}."""
    result = {}
    for item in env_list(name, default):
        key, _, value = item.partition("=")
        try:
            result[key.strip()] = max(0, int(value))
        except ValueError:
            continue
    return result


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


SECRET_KEY = env("SECRET_KEY", "dev-only-change-me-in-production")
DEBUG = env_bool("DEBUG", True)
ALLOWED_HOSTS = [h.strip() for h in env("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in env("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "huey.contrib.djhuey",
    "scout",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "scout.context_processors.sender",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# SQLite by default. Set POSTGRES_DB (and friends) to use PostgreSQL;
# that also needs `pip install "psycopg[binary]"`.

# SQLite on your laptop by default. Set DATABASE_URL to use PostgreSQL, e.g.
#   DATABASE_URL=postgres://user:password@localhost:5432/scout
# (PostgreSQL also needs: pip install "psycopg[binary]")
DATABASES = {
    "default": dj_database_url.config(
        env="DATABASE_URL",
        default=f"sqlite:///{(BASE_DIR / 'db.sqlite3').as_posix()}",
        conn_max_age=600,
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-gb"
TIME_ZONE = env("TIME_ZONE", "Africa/Lagos")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "scout:dashboard"
LOGOUT_REDIRECT_URL = "login"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
        "rest_framework.authentication.TokenAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
}

# Background jobs. On Windows run the worker with thread workers:
#   python manage.py run_huey -k thread -w 4 -f
# Set HUEY_IMMEDIATE=true to run jobs inside the web request instead
# (no worker needed, but the page waits until checks finish).
HUEY = SqliteHuey(
    name="healthscout",
    filename=str(BASE_DIR / "huey.db"),
    immediate=env_bool("HUEY_IMMEDIATE", False),
)

# ---------------------------------------------------------------------------
# Website Health Scout settings
# ---------------------------------------------------------------------------
SCOUT = {
    # Who you are. These appear in every outreach footer and on audit pages.
    "SENDER_NAME": env("SENDER_NAME", ""),
    "SENDER_BUSINESS": env("SENDER_BUSINESS", ""),
    "SENDER_ADDRESS": env("SENDER_ADDRESS", ""),
    "SENDER_EMAIL": env("SENDER_EMAIL", ""),
    "SENDER_WEBSITE": env("SENDER_WEBSITE", ""),
    "OPT_OUT_LINE": env(
        "OPT_OUT_LINE",
        'Not relevant? Reply "no thanks" and I will not contact you again.',
    ),
    "PRIVACY_NOTICE_URL": env("PRIVACY_NOTICE_URL", ""),
    # Public base URL used to build audit links, e.g. https://scout.example.com
    "SITE_BASE_URL": env("SITE_BASE_URL", "http://127.0.0.1:8000").rstrip("/"),
    # Website checker
    "USER_AGENT": env(
        "CHECKER_USER_AGENT",
        "WebsiteHealthScout/1.0 (+contact: set CHECKER_USER_AGENT in .env)",
    ),
    "CHECK_TIMEOUT": env_int("CHECK_TIMEOUT", 15),
    "CHECK_CONCURRENCY": env_int("CHECK_CONCURRENCY", 12),
    "RECHECK_AFTER_DAYS": env_int("RECHECK_AFTER_DAYS", 14),
    # Google PageSpeed Insights (free key, no billing needed)
    "PAGESPEED_ENABLED": env_bool("PAGESPEED_ENABLED", False),
    "PAGESPEED_API_KEY": env("PAGESPEED_API_KEY", ""),
    # OpenStreetMap Overpass API servers, tried in order (comma-separated).
    "OVERPASS_URLS": [
        u.strip()
        for u in env(
            "OVERPASS_URLS",
            "https://ovp.dresel.systems/api/interpreter,https://overpass.private.coffee/api/interpreter",
        ).split(",")
        if u.strip()
    ],
    # UK Companies House API key (free)
    "COMPANIES_HOUSE_API_KEY": env("COMPANIES_HOUSE_API_KEY", ""),
    # Outreach limits
    "MAX_FOLLOW_UPS": env_int("MAX_FOLLOW_UPS", 2),
    "DAILY_SEND_LIMIT": env_int("DAILY_SEND_LIMIT", 20),
    # --- Opportunity finder ---
    # Sources to collect from (comma-separated keys; see the Sources page).
    "OPPORTUNITY_SOURCES": env_list(
        "OPPORTUNITY_SOURCES",
        "remotive,jobicy,himalayas,arbeitnow,hn_hiring,hn_freelance,contracts_finder,find_a_tender,"
        "world_bank,sam_gov,adzuna",
    ),
    # Your skills: job posts mentioning these score higher.
    "SKILL_KEYWORDS": env_list("SKILL_KEYWORDS", "python,django,django rest framework,drf,fastapi,java,spring boot,spring,kotlin,rest api,backend,postgresql"),
    # What to search job boards for.
    "DEV_SEARCH_TERMS": env_list("DEV_SEARCH_TERMS", "django,python backend,spring boot,kotlin"),
    "MANUAL_WORK_TERMS": env_list("MANUAL_WORK_TERMS", "data entry,admin assistant,bookkeeping clerk,excel administrator"),
    "TENDER_TERMS": env_list(
        "TENDER_TERMS",
        "software,application development,web application,digital platform,information system,database,portal,"
        "automation,api,ict services,management system,mobile app",
    ),
    # Adzuna (free key) covers local job markets: gb us ca au za in de fr nl nz pl sg ...
    "ADZUNA_APP_ID": env("ADZUNA_APP_ID", ""),
    "ADZUNA_APP_KEY": env("ADZUNA_APP_KEY", ""),
    "ADZUNA_COUNTRIES": env_list("ADZUNA_COUNTRIES", "gb,us,za,ca"),
    # SAM.gov (US federal tenders, free key)
    "SAM_GOV_API_KEY": env("SAM_GOV_API_KEY", ""),
    "OPPORTUNITY_MIN_SCORE": env_int("OPPORTUNITY_MIN_SCORE", 30),
    "OPPORTUNITY_MAX_AGE_DAYS": env_int("OPPORTUNITY_MAX_AGE_DAYS", 14),
    "OPPORTUNITY_KEEP_DAYS": env_int("OPPORTUNITY_KEEP_DAYS", 60),
    # --- Funnel targets per week ---
    "FUNNEL_TARGETS": env_targets(
        "FUNNEL_TARGETS",
        "researched=40,problem=30,decision_maker=20,message=20,follow_up=15,discovery=3,proposal=2,won=1",
    ),
    # --- Daily digest ---
    "DIGEST_TO": env("DIGEST_TO", ""),
    "DIGEST_HOUR": env_int("DIGEST_HOUR", 7),
    "DIGEST_SIZE": env_int("DIGEST_SIZE", 10),
}

# Email for the daily digest. For Gmail: EMAIL_HOST=smtp.gmail.com, EMAIL_PORT=587,
# EMAIL_USE_TLS=true, EMAIL_HOST_USER=you@gmail.com, EMAIL_HOST_PASSWORD=<16-character app password>.
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = env_int("EMAIL_PORT", 587)
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_TIMEOUT = 30
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER or "scout@localhost")
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend" if EMAIL_HOST else "django.core.mail.backends.console.EmailBackend"
)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "formatters": {"plain": {"format": "[%(asctime)s] %(levelname)s %(name)s: %(message)s"}},
    "loggers": {"scout": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO"), "propagate": False}},
}
