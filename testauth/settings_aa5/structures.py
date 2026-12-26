"""Run notification integration tests with the real aa-structures app."""

from .local import *  # noqa: F403,F401

INSTALLED_APPS += ["structures"]  # noqa: F405
