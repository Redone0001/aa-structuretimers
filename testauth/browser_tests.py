"""Run the Playwright scenarios on a disposable Django test site."""

import json
import os
import runpy
import subprocess
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from eve_sde.models import SolarSystem

from django.contrib.auth.models import Permission, User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils.timezone import now
from eveuniverse.models import EveSolarSystem, EveType

from structuretimers.models import (
    Operation,
    ReconCampaign,
    ReconCampaignSystem,
    Structure,
    Timer,
)
from structuretimers.tests.test_forms import make_owner
from structuretimers.tests.testdata.factory import TimerFactory

SCRIPTS = Path(__file__).resolve().parents[1] / "structuretimers" / "tests" / "browser"


def seed_workflows(sessions):
    """Add the users' operation roles and records needed after the map checks."""
    creator = User.objects.get(username="map-creator")
    viewer = User.objects.get(username="map-reader")
    permissions = Permission.objects.filter(content_type__app_label="structuretimers")
    creator.user_permissions.add(
        *permissions.filter(
            codename__in=["op_coordinator", "recon_coordinator", "manage_timer"]
        )
    )
    viewer.user_permissions.add(permissions.get(codename="op_viewer"))
    owner = int(make_owner("Preview Owner", 98123456))
    make_owner("Minute refresh owner", 98123457)
    campaign = ReconCampaign.objects.create(
        name="Scheduled checks",
        created_by=creator,
        import_status="ready",
        gates_status="ready",
    )
    entry = ReconCampaignSystem.objects.create(
        campaign=campaign, solar_system_id=30000003
    )
    SolarSystem.objects.filter(pk=30000005).update(name="Fleet test destination")
    common = {
        "user": creator,
        "eve_solar_system": EveSolarSystem.objects.get(pk=30000003),
        "structure_type": EveType.objects.get(pk=35832),
        "timer_type": "FI",
        "owner_corporation_id": owner,
        "owner_name": "Preview Owner",
    }
    past = TimerFactory(
        structure_name="Map action repro", date=now() - timedelta(days=2), **common
    )
    future = TimerFactory(
        structure_name="Scheduled conclusion", date=now() + timedelta(days=2), **common
    )
    Structure.objects.filter(pk=future.structure_id).update(destroyed_at=now())
    operation = Operation.objects.create(
        name="Fleet maneuvers", visibility=Operation.Visibility.ALL, created_by=creator
    )
    operation.timers.add(
        Timer.objects.get(
            structure_name="Upcoming active", eve_solar_system_id=30000001
        )
    )
    return {
        "session": sessions["creator-darkly"],
        "region": 10000001,
        "system": 30000003,
        "destination": 30000005,
        "operation": operation.pk,
        "writer_session": sessions["creator-flatly"],
        "observer_session": sessions["reader-flatly"],
        "record": past.structure_id,
        "past_timer": past.pk,
        "owner": owner,
        "timer": future.pk,
        "campaign": campaign.pk,
        "entry": entry.pk,
    }


class BrowserTests(StaticLiveServerTestCase):
    """Fixtures are shared in order. The final script archives the edited record."""

    host = "127.0.0.1"

    def test_timer_board(self):
        with TemporaryDirectory(prefix="timer-browser-") as directory:
            sessions = Path(directory) / "sessions.json"
            fixture = Path(directory) / "workflow.json"
            environment = {
                "MAP_BASE_URL": self.live_server_url,
                "MAP_SCREENSHOT_DIR": directory,
                "MAP_SESSION_FILE": str(sessions),
                "TAB_SESSION_FILE": str(fixture),
                "RECON_SESSION_FILE": str(fixture),
                "TAB_FIXTURE_FILE": str(fixture),
                "RECON_FIXTURE_FILE": str(fixture),
                "OPS_FLEET_FIXTURE": str(fixture),
            }
            with patch.dict(
                os.environ, MAP_ALLOW_SYNTHETIC_SEED="1", MAP_SESSION_FILE=str(sessions)
            ):
                runpy.run_path(str(SCRIPTS / "seed_regional_map.py"))

            def run_browser(name):
                with self.subTest(scenario=name):
                    subprocess.run(
                        ["node", str(SCRIPTS / (name + ".cjs"))],
                        env={**os.environ, **environment},
                        check=True,
                        timeout=150,
                    )

            run_browser("regional_map")
            run_browser("map_preferences")
            run_browser("vulnerability_filters")
            fixture.write_text(
                json.dumps(seed_workflows(json.loads(sessions.read_text())))
            )
            run_browser("fleet_poll_ops")
            run_browser("campaign_refresh")
            run_browser("past_refresh")
            run_browser("tab_refresh")
            run_browser("recon_destroy")
