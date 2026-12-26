"""Exercise the data transfer from the independent AA StratCom 4.1 app."""

from .local import *  # noqa: F403,F401

INSTALLED_APPS += ["aa_stratcom"]  # noqa: F405
APPS_WITH_PUBLIC_VIEWS = ["structuretimers", "aa_stratcom"]
