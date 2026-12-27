"""Local development and test settings."""

import os
from pathlib import Path

from django import VERSION
from django.core.management.utils import get_random_secret_key


def load_environment(path):
    """Read literal KEY=value lines. Explicit process configuration takes priority."""
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, separator, value = line.partition("=")
            name = name.strip()
            value = value.strip()
            if not separator or not name.isidentifier() or not value:
                continue
            if len(value) > 1 and value[0] in ("'", '"') and value[-1] == value[0]:
                value = value[1:-1]
            os.environ.setdefault(name, value)


load_environment(Path(__file__).resolve().parents[2] / ".env")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or get_random_secret_key()
DEBUG = False
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
ROOT_URLCONF = "sponsor_recommendation.urls"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "sponsor_recommendation.pilot",
]
MIDDLEWARE = [
    "django.middleware.common.CommonMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.contrib.auth.context_processors.auth"]},
    }
]
LOGIN_REDIRECT_URL = "/portal/"
LOGOUT_REDIRECT_URL = "/accounts/login/"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{validator}"}
    for validator in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]
PASSWORD_RESET_TIMEOUT = 3600
EMAIL_CODE_TIMEOUT = 600
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "Shortlist <noreply@localhost>")
LOCAL_MAIL = not os.getenv("EMAIL_HOST")
if LOCAL_MAIL:
    _backend = "django.core.mail.backends.filebased.EmailBackend"
    _mail_dir = (
        Path(os.getenv("LOCALAPPDATA", Path.home() / ".local" / "share")) / "Shortlist" / "mail"
    )
    _options = {"file_path": _mail_dir}
else:
    _backend = "django.core.mail.backends.smtp.EmailBackend"
    _options = {
        "host": os.environ["EMAIL_HOST"],
        "port": int(os.getenv("EMAIL_PORT", "587")),
        "username": os.getenv("EMAIL_HOST_USER", ""),
        "password": os.getenv("EMAIL_HOST_PASSWORD", ""),
        "use_tls": True,
        "timeout": 10,
    }
if VERSION >= (6, 1):
    MAILERS = {"default": {"BACKEND": _backend, "OPTIONS": _options}}
else:
    EMAIL_BACKEND = _backend
    if LOCAL_MAIL:
        EMAIL_FILE_PATH = _mail_dir
    else:
        EMAIL_HOST = _options["host"]
        EMAIL_PORT = _options["port"]
        EMAIL_HOST_USER = _options["username"]
        EMAIL_HOST_PASSWORD = _options["password"]
        EMAIL_USE_TLS = True
        EMAIL_TIMEOUT = 10

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": Path(__file__).resolve().parents[2] / "pilot.sqlite3",
    }
}
if os.environ.get("PGDATABASE"):
    DATABASES["default"] = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["PGDATABASE"],
    }
TIME_ZONE = "Asia/Kolkata"
USE_TZ = True
STATIC_URL = "/static/"
MEDIA_URL = "/media/"
