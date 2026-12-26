"""Give concurrent LiveServer requests separate SQLite connections."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .settings_aa5.local import *  # noqa: F403,F401

# An in-memory test database forces Django's HTTP threads to share one
# connection. A fresh file also isolates these tests from any local Auth DB.
_workdir = TemporaryDirectory(prefix="timer-browser-db-")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": Path(_workdir.name) / "auth.sqlite3",
        "TEST": {"NAME": Path(_workdir.name) / "test.sqlite3"},
        "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 20},
    }
}
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {
        "django.request": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        }
    },
}
