"""Exercise the real Alliance Auth ID migration on a disposable SQLite database.

Run with the AA 5.6 interpreter and pass the AA 6.0 interpreter as its argument.
"""

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import django
from django.conf import settings
from django.core.management import call_command
from django.db import connections


def migrate(database):
    """Only enable Auth's v6 migration confirmation on the isolated test database."""
    os.environ["DJANGO_SETTINGS_MODULE"] = "testauth.settings_aa5.local"
    settings.DATABASES = {
        "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": database}
    }
    settings.CACHES["default"]["LOCATION"] = "redis://127.0.0.1:6379/9"
    django.setup()
    call_command("migrate", interactive=False, verbosity=0)


def seed():
    from structuretimers.models import Operation, Timer
    from structuretimers.tests.testdata.factory import (
        NotificationRuleFactory,
        TimerFactory,
        UserWithAccessFactory,
    )

    user = UserWithAccessFactory(username="UpgradePilot")
    pilot = user.profile.main_character
    timer = TimerFactory(
        user=user,
        eve_character=pilot,
        eve_corporation=pilot.corporation,
        eve_alliance=pilot.alliance,
        structure_name="Upgrade Keep",
        visibility=Timer.Visibility.CORPORATION,
    )
    assert timer.eve_corporation_id != pilot.corporation_id
    operation = Operation.objects.create(name="Upgrade fleet", created_by=user)
    operation.timers.add(timer)
    operation.participants.add(user)
    rule = NotificationRuleFactory()
    rule.require_corporations.add(pilot.corporation)
    rule.require_alliances.add(pilot.alliance)


def verify():
    from django.contrib.auth.models import User

    from structuretimers.models import NotificationRule, Operation, Timer

    user = User.objects.get(username="UpgradePilot")
    pilot = user.profile.main_character
    timer = Timer.objects.get(structure_name="Upgrade Keep")
    assert timer.eve_character_id == pilot.character_id
    assert timer.eve_corporation_id == pilot.corporation_id
    assert timer.eve_alliance_id == pilot.alliance_id
    assert timer.structure.eve_character == pilot
    assert timer.structure.eve_corporation == pilot.corporation
    assert timer.structure.eve_alliance == pilot.alliance
    assert timer.visibility == Timer.Visibility.CORPORATION
    assert Timer.objects.visible_to_user(user).get() == timer
    assert user.has_perm("structuretimers.basic_access")
    operation = Operation.objects.get(name="Upgrade fleet")
    assert operation.timers.get() == timer
    assert operation.participants.get() == user
    rule = NotificationRule.objects.get()
    assert rule.require_corporations.get() == pilot.corporation
    assert rule.require_alliances.get() == pilot.alliance
    print("Verified AA 6 timer ownership, access, structures, operations and rules.")


def main():
    if len(sys.argv) != 2 or not __debug__:
        raise SystemExit("Run python -m testauth.upgrade /path/to/aa6/bin/python")
    if sys.argv[1] == "--verify":
        database = Path(os.environ["TIMER_UPGRADE_TEST_DIR"]) / "timer-test.sqlite3"
        if not database.is_file():
            raise SystemExit("Missing temporary AA 5.6 database")
        os.environ["AA_V6_CONFIRM_MIGRATION"] = "1"
        migrate(database)
        verify()
        return
    with TemporaryDirectory(prefix="timer-upgrade-") as directory:
        migrate(Path(directory) / "timer-test.sqlite3")
        seed()
        connections.close_all()
        subprocess.run(
            [sys.argv[1], "-m", "testauth.upgrade", "--verify"],
            env={**os.environ, "TIMER_UPGRADE_TEST_DIR": directory},
            check=True,
        )


if __name__ == "__main__":
    main()
