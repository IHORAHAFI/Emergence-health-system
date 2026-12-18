"""Django settings for the AI-Powered Smart Medical Emergency System."""
import os
import sys
from datetime import timedelta
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-insecure-change-me-before-deploying-0123456789")
DEBUG = os.getenv("DJANGO_DEBUG", "True") == "True"
ALLOWED_HOSTS = os.getenv("DJANGO_ALLOWED_HOSTS", "*").split(",")
CSRF_TRUSTED_ORIGINS = os.getenv("DJANGO_CSRF_TRUSTED_ORIGINS", "https://*.onrender.com").split(",")

INSTALLED_APPS = [
    "daphne",  # ASGI server so runserver also serves WebSockets
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt",
    "corsheaders",
    "accounts",
    "hospitals",
    "ambulances",
    "emergency",
    "notifications",
    "ai_recommendation",
    "medical_rag",
    "patient_monitoring",
    "channels",
    "api",
]

ASGI_APPLICATION = "config.asgi.application"
# In-memory layer works for a single development process. For production / several
# processes set REDIS_URL (pip install channels-redis).
if os.getenv("REDIS_URL"):
    CHANNEL_LAYERS = {"default": {"BACKEND": "channels_redis.core.RedisChannelLayer",
                                  "CONFIG": {"hosts": [os.getenv("REDIS_URL")]}}}
else:
    CHANNEL_LAYERS = {"default": {"BACKEND": "channels.layers.InMemoryChannelLayer"}}

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware", 
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "config.no_hotline.NoHotlineMiddleware",          # hides "call 912" wording, also in stored articles
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "accounts.context_processors.navigation",
    ]},
}]

WSGI_APPLICATION = "config.wsgi.application"

# PostgreSQL when DB_NAME is set, otherwise SQLite for quick local development.
if os.getenv("DATABASE_URL"):  # Render / hosted Postgres
    import dj_database_url
    DATABASES = {"default": dj_database_url.parse(os.environ["DATABASE_URL"], conn_max_age=60, conn_health_checks=True)}
elif os.getenv("DB_NAME"):
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("DB_NAME"),
        "USER": os.getenv("DB_USER", "postgres"),
        "PASSWORD": os.getenv("DB_PASSWORD", ""),
        "HOST": os.getenv("DB_HOST", "localhost"),
        "PORT": os.getenv("DB_PORT", "5432"),
    }}
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }}

if "sqlite" in DATABASES["default"]["ENGINE"]:  # writers wait for each other instead of "database is locked"
    DATABASES["default"]["OPTIONS"] = {"transaction_mode": "IMMEDIATE", "timeout": 20}

AUTH_USER_MODEL = "accounts.User"

TIME_ZONE = "Africa/Kigali"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/home/"
LOGOUT_REDIRECT_URL = "/"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE = not DEBUG
X_FRAME_OPTIONS = "DENY"

TESTING = "test" in sys.argv

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework_simplejwt.authentication.JWTAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    # login and password reset only - emergency requests are never throttled
    "DEFAULT_THROTTLE_RATES": {"auth": None if TESTING else os.getenv("AUTH_RATE", "30/min")},
    "NUM_PROXIES": int(os.getenv("NUM_PROXIES", "1")),  # Render adds one proxy in front of the app
}

# Automatic verification of emergencies (emergency/verification.py): thread (normal) | inline (tests) | off
# Operators send ambulances (emergency/dispatch_center.py). True brings back automatic sending without an operator.
# Older tests were written for automatic sending; test_dispatch.py turns it off.
EMERGENCY_AUTO_DISPATCH = TESTING or os.getenv("EMERGENCY_AUTO_DISPATCH", "False") == "True"
VERIFICATION_MODE = "inline" if TESTING else os.getenv("VERIFICATION_MODE", "thread")
EMERGENCY_AI_SUMMARY = os.getenv("EMERGENCY_AI_SUMMARY", "1") == "1"  # Claude summary, only with ANTHROPIC_API_KEY
SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(hours=12),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
}
CORS_ALLOW_ALL_ORIGINS = DEBUG
# Allow the hosted Flutter web app (Render static site) to call the API.
CORS_ALLOWED_ORIGIN_REGEXES = [r"^https://[\w-]+\.onrender\.com$"]

# Notifications: keep SIMULATE=True during development (logs instead of sending).
NOTIFICATIONS_SIMULATE = os.getenv("NOTIFICATIONS_SIMULATE", "True") == "True"
FCM_SERVER_KEY = os.getenv("FCM_SERVER_KEY", "")
# Shared secret for the Arduino serial bridge (python manage.py run_arduino_bridge). Empty = bridge refused.
ARDUINO_BRIDGE_TOKEN = os.getenv("ARDUINO_BRIDGE_TOKEN", "")
# SMS: simulate (default, nothing is sent) | africastalking | twilio | generic
SMS_PROVIDER = os.getenv("SMS_PROVIDER", "simulate").lower()
SMS_SENDER_ID = os.getenv("SMS_SENDER_ID", "")
AT_USERNAME = os.getenv("AT_USERNAME", "")
AT_API_KEY = os.getenv("AT_API_KEY", "")
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM_NUMBER = os.getenv("TWILIO_FROM_NUMBER", "")
SMS_API_URL = os.getenv("SMS_API_URL", "")
SMS_API_KEY = os.getenv("SMS_API_KEY", "")

# A patient cannot open a second emergency within this many minutes while one is active.
DUPLICATE_WINDOW_MINUTES = int(os.getenv("DUPLICATE_WINDOW_MINUTES", "30"))
# Optional: national emergency number shown to patients.
EMERGENCY_HOTLINE = os.getenv("EMERGENCY_HOTLINE", "912")

# AI model storage
AI_MODEL_PATH = BASE_DIR / "ai_recommendation" / "priority_model.joblib"
AMBULANCE_AVG_SPEED_KMH = float(os.getenv("AMBULANCE_AVG_SPEED_KMH", "40"))


# --- Languages (interface only; medical content stays in its reviewed language) ---
from django.conf import locale as _locale  # noqa: E402
from django.utils.translation import gettext_lazy as _  # noqa: E402

_locale.LANG_INFO.setdefault("rw", {"bidi": False, "code": "rw", "name": "Kinyarwanda", "name_local": "Ikinyarwanda"})
LANGUAGES = [("en", _("English")), ("rw", _("Kinyarwanda")), ("fr", _("French"))]
LANGUAGE_CODE = "en"
USE_I18N = True
LOCALE_PATHS = [BASE_DIR / "locale"]

# AI assistant: stored conversations are deleted after this many days (python manage.py purge_assistant_history)
ASSISTANT_HISTORY_DAYS = int(os.getenv("ASSISTANT_HISTORY_DAYS", "30"))

# Operator siren: one alert per request every ALERT_INTERVAL_SECONDS until accepted; AI escalation after N alerts
ALERT_INTERVAL_SECONDS = int(os.getenv("ALERT_INTERVAL_SECONDS", "120"))
ALERT_ESCALATE_AFTER = 3  # fixed: 3 alerts, then AI takeover one interval later (emergency/alert_workflow.py)
# Development: ALERT_INTERVAL_SECONDS=10 runs the whole 3-alert + takeover sequence in ~30 s. Production: 120.
# AI takeover may start the EXISTING virtual IoT devices for an unhandled test request (values labelled SIMULATED)
AI_TAKEOVER_ALLOW_SIMULATION = os.getenv("AI_TAKEOVER_ALLOW_SIMULATION", "True") == "True"
# Siren file played on the operator dashboard (relative to static/)
ALERT_SIREN_FILE = os.getenv("ALERT_SIREN_FILE", "audio/police_wail_emergency_siren.mp3")

# E-mail (password reset). Without EMAIL_HOST the message is printed to the server log instead of sent.
if os.getenv("EMAIL_HOST"):
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = os.getenv("EMAIL_HOST")
    EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
    EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True") == "True"
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "no-reply@smart-emergency.local")

# Proactive assistant: re-ask an unanswered question every N seconds, at most M times, then escalate to humans
MONITOR_PROMPT_INTERVAL_SECONDS = int(os.getenv("MONITOR_PROMPT_INTERVAL_SECONDS", "60"))
MONITOR_MAX_PROMPTS = int(os.getenv("MONITOR_MAX_PROMPTS", "3"))

# A GPS position is shown as LIVE for this many seconds, then as LAST KNOWN (stale)
LOCATION_LIVE_SECONDS = int(os.getenv("LOCATION_LIVE_SECONDS", "120"))

# SIMULATED ambulance journeys (hospital -> patient -> hospital along road routes). See emergency/journey.py
JOURNEY_AUTO_START = os.getenv("JOURNEY_AUTO_START", "True") == "True"
JOURNEY_SIM_SPEEDUP = float(os.getenv("JOURNEY_SIM_SPEEDUP", "10"))    # marker moves 10x faster than the route estimate
JOURNEY_PICKUP_SECONDS = int(os.getenv("JOURNEY_PICKUP_SECONDS", "20"))
JOURNEY_ARRIVAL_HOLD_SECONDS = int(os.getenv("JOURNEY_ARRIVAL_HOLD_SECONDS", "5"))
# Road routing: OSRM HTTP API (public demo server by default - fair use, no API key; self-host for production)
ROUTING_URL = os.getenv("ROUTING_URL", "https://router.project-osrm.org")
ROUTING_TIMEOUT = int(os.getenv("ROUTING_TIMEOUT", "10"))
