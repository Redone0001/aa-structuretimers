"""Upgrade an existing upstream database in place, using the original app label."""

from datetime import timedelta

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils.timezone import now
from eveuniverse.tests.testdata.factories_2 import EveTypeFactory

from structuretimers.models import Structure, Timer
from structuretimers.tests.testdata.factory import EveSolarSystemLowSecFactory


class UpstreamUpgradeTests(TransactionTestCase):
    def test_existing_timers_and_recon_survive_the_upgrade(self):
        system, kind = EveSolarSystemLowSecFactory(), EveTypeFactory()
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes("structuretimers")
        upstream = [
            ("structuretimers", "0008_remove_schedulednotification_celery_task_id")
        ]
        original_age = now() - timedelta(days=60)
        try:
            state = executor.migrate(upstream)
            old_timer = state.apps.get_model("structuretimers", "Timer")
            common = dict(
                structure_name="Private keep",
                eve_solar_system_id=system.pk,
                structure_type_id=kind.pk,
                details_notes="Original intel",
                is_opsec=True,
                visibility="CO",
            )
            old_timer.objects.create(timer_type="PL", date=None, **common)
            scheduled = {
                old_timer.objects.create(
                    timer_type="FI",
                    date=date,
                    details_image_url="https://example.org/fitting.png",
                    **common,
                ).pk: date
                for date in (now() - timedelta(days=100), now() + timedelta(days=1))
            }
            old_timer.objects.update(last_updated_at=original_age)
        finally:
            MigrationExecutor(connection).migrate(latest)

        record = Structure.objects.get()
        self.assertEqual(record.structure_name, "Private keep")
        self.assertEqual(record.last_updated_at, original_age)
        self.assertEqual(record.details_notes, "Original intel")
        self.assertTrue(record.is_opsec)
        self.assertEqual(record.visibility, "CO")
        self.assertEqual(dict(Timer.objects.values_list("pk", "date")), scheduled)
        for timer in Timer.objects.all():
            self.assertEqual(timer.structure, record)
            self.assertEqual(timer.details_image_url, "https://example.org/fitting.png")
            self.assertEqual(timer.visibility, "CO")
            self.assertTrue(timer.is_opsec)
            self.assertTrue(timer.discord_timerboard)
