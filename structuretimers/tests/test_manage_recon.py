"""Management access, refresh and deletion behavior."""

from datetime import time, timedelta
from unittest.mock import Mock, patch

from django.test import Client
from django.urls import reverse
from django.utils.timezone import now

from structuretimers.constants import EveTypeId
from structuretimers.forms import ReconForm
from structuretimers.models import Structure, Timer
from structuretimers.tests.test_forms import make_owner
from structuretimers.tests.testdata.factory import (
    CitadelTypeFactory,
    StructureFactory,
    TimerFactory,
    UserWithAccessFactory,
    UserWithCreateFactory,
    UserWithManageFactory,
)
from structuretimers.tests.utils import NoSocketsTestCase


@patch(
    "structuretimers.models._task_calc_timer_distances_for_all_staging_systems", Mock()
)
@patch("structuretimers.models._task_calc_structure_distances", Mock())
class TestManageRecon(NoSocketsTestCase):
    def setUp(self):
        distance_task = patch(
            "structuretimers.models._task_calc_structure_distances", Mock()
        )
        distance_task.start()
        self.addCleanup(distance_task.stop)
        self.user = UserWithCreateFactory()
        self.client.force_login(self.user)
        self.timer = StructureFactory(
            user=self.user,
            reinforcement_time=time(12, 0),
        )
        self.url = reverse("structuretimers:recon_data")

    def action_url(self, action, timer=None):
        return reverse(
            "structuretimers:recon_action", args=[(timer or self.timer).pk, action]
        )

    def test_data_contains_only_visible_preliminary_timers(self):
        current = TimerFactory(timer_type=Timer.Type.HULL, structure=self.timer)
        hidden = StructureFactory(is_opsec=True)
        data = self.client.get(self.url).json()
        self.assertEqual([row["id"] for row in data], [self.timer.pk])
        self.assertEqual(data[0]["timer_count"], 1)
        self.assertNotIn(hidden.pk, [row["id"] for row in data])
        self.assertEqual(current.structure, self.timer)
        self.assertIn("Still there", data[0]["actions"])
        self.assertIn("Destroyed", data[0]["actions"])
        self.assertEqual(data[0]["reinforcement_time"], "12:00")
        self.assertEqual(data[0]["window_minutes"], 180)

    def test_special_types_have_half_hour_radius(self):
        for type_id in [EveTypeId.ANSIBLEX, EveTypeId.METENOX_MOON_DRILL]:
            with self.subTest(type_id=type_id):
                self.timer.structure_type = CitadelTypeFactory(id=type_id)
                self.timer.save()
                self.assertEqual(
                    self.client.get(self.url).json()[0]["window_minutes"], 30
                )

    def test_refresh_updates_only_timestamp(self):
        old_date = now() - timedelta(days=40)
        Timer.objects.filter(pk=self.timer.pk).update(last_updated_at=old_date)
        before = now()
        with patch(
            "structuretimers.models._task_schedule_notifications_for_timer"
        ) as schedule:
            response = self.client.post(self.action_url("refresh"))
        self.assertEqual(response.status_code, 200)
        self.timer.refresh_from_db()
        self.assertGreaterEqual(self.timer.last_updated_at, before)
        self.assertEqual(self.timer.reinforcement_time, time(12, 0))
        self.assertEqual(self.timer.timer_type, Timer.Type.PRELIMINARY)
        self.assertIsNone(self.timer.date)
        schedule.assert_not_called()

    def test_destroy_archives_structure_and_preserves_history(self):
        self.timer.fitting = "[Astrahus, Home]"
        self.timer.details_notes = "Useful recon"
        self.timer.save()
        timer = TimerFactory(structure=self.timer)
        self.assertEqual(self.client.post(self.action_url("destroy")).status_code, 200)
        self.timer.refresh_from_db()
        self.assertIsNotNone(self.timer.destroyed_at)
        self.assertEqual(self.timer.destroyed_by, self.user)
        self.assertEqual(self.timer.fitting, "[Astrahus, Home]")
        self.assertEqual(self.timer.details_notes, "Useful recon")
        self.assertTrue(
            Timer.objects.filter(pk=timer.pk, structure=self.timer).exists()
        )
        self.assertEqual(self.client.get(self.url).json(), [])
        data = self.client.get(self.url, {"include_destroyed": "1"}).json()
        self.assertEqual([row["id"] for row in data], [self.timer.pk])
        self.assertTrue(data[0]["is_destroyed"])
        self.assertIn("Destroyed", data[0]["name_objective"])
        self.assertIn("Restore", data[0]["actions"])
        self.assertContains(
            self.client.get(reverse("structuretimers:timer_list")),
            "recon-show-destroyed",
        )

    def test_restore_unarchives_without_losing_information(self):
        self.client.post(self.action_url("destroy"))
        self.assertEqual(self.client.post(self.action_url("refresh")).status_code, 200)
        self.timer.refresh_from_db()
        self.assertIsNone(self.timer.destroyed_at)
        self.assertEqual(len(self.client.get(self.url).json()), 1)

    def test_show_destroyed_does_not_bypass_visibility(self):
        StructureFactory(is_opsec=True, destroyed_at=now())
        data = self.client.get(self.url, {"include_destroyed": "1"}).json()
        self.assertEqual([row["id"] for row in data], [self.timer.pk])

    def test_mutations_require_post_and_csrf(self):
        self.assertEqual(self.client.get(self.action_url("refresh")).status_code, 405)
        self.assertEqual(self.client.get(self.action_url("destroy")).status_code, 405)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(self.action_url("destroy")).status_code, 403)
        self.assertTrue(Structure.objects.filter(pk=self.timer.pk).exists())

    def test_read_only_user_can_view_but_not_change(self):
        self.client.force_login(UserWithAccessFactory())
        actions = self.client.get(self.url).json()[0]["actions"]
        self.assertIn("View", actions)
        self.assertNotIn("Still there", actions)
        for action in ["refresh", "destroy"]:
            self.assertEqual(self.client.post(self.action_url(action)).status_code, 403)

    def test_manager_can_refresh_other_users_recon(self):
        self.client.force_login(UserWithManageFactory())
        self.assertEqual(self.client.post(self.action_url("refresh")).status_code, 200)

    def test_hidden_and_nonpreliminary_timers_cannot_be_changed(self):
        hidden = StructureFactory(is_opsec=True)
        for action in ["refresh", "destroy"]:
            self.assertEqual(
                self.client.post(self.action_url(action, hidden)).status_code, 404
            )
            self.assertTrue(Structure.objects.filter(pk=hidden.pk).exists())
            missing = reverse("structuretimers:recon_action", args=[999999, action])
            self.assertEqual(self.client.post(missing).status_code, 404)

    def test_recon_type_can_be_saved_and_missing_type_is_supported(self):
        structure_type = CitadelTypeFactory(id=EveTypeId.ANSIBLEX.value)
        form = ReconForm(
            data={
                "structure_type_2": structure_type.pk,
                "eve_solar_system_2": self.timer.eve_solar_system_id,
                "structure_name": "Ansiblex recon",
                "owner_2": make_owner(),
                "reinforcement_time": "00:00",
            },
            user=self.user,
        )
        self.assertTrue(form.is_valid(), form.errors)
        recon = form.save()
        recon.refresh_from_db()
        self.assertEqual(recon.structure_type_id, structure_type.pk)
        self.assertEqual(recon.timer_type, Timer.Type.PRELIMINARY)
        self.timer.structure_type = None
        self.timer.reinforcement_time = None
        self.timer.save()
        row = next(
            row
            for row in self.client.get(self.url).json()
            if row["id"] == self.timer.pk
        )
        self.assertIsNone(row["reinforcement_time"])
        self.assertEqual(row["window_minutes"], 180)

    def test_edit_returns_to_database_tab(self):
        self.timer.structure_type = None
        self.timer.save()
        url = reverse("structuretimers:edit_structure", args=[self.timer.pk])
        response = self.client.post(
            url,
            {
                "eve_solar_system_2": self.timer.eve_solar_system_id,
                "structure_type_2": CitadelTypeFactory().pk,
                "owner_2": make_owner(),
                "structure_name": "Updated recon",
            },
        )
        self.assertRedirects(
            response, reverse("structuretimers:timer_list") + "?tab=preliminary"
        )
