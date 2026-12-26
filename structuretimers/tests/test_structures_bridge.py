"""aa-structures data shows in the Database without being copied."""

from unittest import skipUnless
from unittest.mock import Mock, patch

from django.urls import reverse
from eveuniverse.models import EveSolarSystem, EveType

from allianceauth.eveonline.models import EveCorporationInfo

from structuretimers import structures_bridge
from structuretimers.forms import TimerForm
from structuretimers.models import Organization, Timer
from structuretimers.tests.testdata.factory import (
    StructureFactory,
    TimerFactory,
    UserMainFactory,
    UserWithCreateFactory,
)
from structuretimers.tests.utils import NoSocketsTestCase

from .test_forms import FUTURE, create_form_data


@skipUnless(structures_bridge.is_available(), "aa-structures is not installed")
@patch(
    "structuretimers.models._task_calc_timer_distances_for_all_staging_systems", Mock()
)
class TestStructuresBridge(NoSocketsTestCase):
    @classmethod
    def setUpTestData(cls):
        from structures.models import Owner, Structure

        cls.home = StructureFactory()
        corporation = EveCorporationInfo.objects.create(
            corporation_id=2001,
            corporation_name="Friendly Corp",
            corporation_ticker="FRND",
            member_count=10,
        )
        owner = Owner.objects.create(corporation=corporation)
        cls.structure = Structure.objects.create(
            id=1000000000001,
            owner=owner,
            eve_solar_system=EveSolarSystem.objects.get(
                pk=cls.home.eve_solar_system_id
            ),
            eve_type=EveType.objects.get(pk=cls.home.structure_type_id),
            name="Friendly Keep",
            reinforce_hour=19,
            state=0,
        )

    def viewer(self, *extra):
        return UserWithCreateFactory(
            permissions__=[
                "structuretimers.basic_access",
                "structuretimers.recon_member",
                "structuretimers.create_timer",
                *extra,
            ]
        )

    @patch(
        "structures.core.notification_timers.STRUCTURES_TIMERS_ARE_CORP_RESTRICTED",
        True,
    )
    def test_notification_reaches_this_board_despite_neutral_standings(self):
        from structures.core import notification_timers
        from structures.tests.testdata.factories import (
            NotificationStructureLostShieldFactory,
            OwnerCharacterFactory,
            OwnerFactory,
        )
        from structures.tests.testdata.factories import (
            StructureFactory as ExternalStructureFactory,
        )

        owner = OwnerFactory(characters=False)
        OwnerCharacterFactory(owner=owner)
        structure = ExternalStructureFactory(owner=owner)
        notification = NotificationStructureLostShieldFactory(
            owner=owner, structure=structure
        )
        Organization.objects.create(
            pk=owner.corporation.corporation_id,
            category=Organization.Category.CORPORATION,
            name=owner.corporation.corporation_name,
        )
        self.assertIs(notification_timers.StructureTimer, Timer)
        self.assertTrue(notification_timers.add_or_remove_timer(notification))
        timer = Timer.objects.get()
        self.assertEqual(timer.structures_structure_id, structure.pk)
        self.assertIsNone(timer.structure_id)
        self.assertEqual(timer.timer_type, Timer.Type.ARMOR)
        self.assertEqual(timer.visibility, Timer.Visibility.CORPORATION)
        self.assertEqual(timer.eve_corporation, owner.corporation)
        self.assertEqual(timer.objective, Timer.Objective.FRIENDLY)
        self.assertTrue(timer.details_notes)

    @patch(
        "structures.core.notification_timers.STRUCTURES_MOON_EXTRACTION_TIMERS_ENABLED",
        True,
    )
    def test_moon_cancellation_matches_the_original_friendly_timer(self):
        from structures.core.notification_timers import add_or_remove_timer
        from structures.tests.testdata.factories import (
            NotificationMoonMiningExtractionCanceledFactory,
            NotificationMoonMiningExtractionStartedFactory,
            RefineryFactory,
        )

        refinery = RefineryFactory()
        corporation = refinery.owner.corporation
        Organization.objects.create(
            pk=corporation.corporation_id,
            category=Organization.Category.CORPORATION,
            name=corporation.corporation_name,
        )
        fields = {"owner": refinery.owner, "structure": refinery}
        self.assertTrue(
            add_or_remove_timer(
                NotificationMoonMiningExtractionStartedFactory(**fields)
            )
        )
        timer = Timer.objects.get()
        self.assertEqual(timer.objective, Timer.Objective.FRIENDLY)
        self.assertTrue(
            add_or_remove_timer(
                NotificationMoonMiningExtractionCanceledFactory(**fields)
            )
        )
        self.assertFalse(Timer.objects.filter(pk=timer.pk).exists())

    def test_matching_timer_links_to_structure_without_new_record(self):
        records_before = Timer.objects.filter(timer_type="PL").count()
        timer = TimerFactory(
            timer_type=Timer.Type.ARMOR,
            eve_solar_system_id=self.structure.eve_solar_system_id,
            structure_type_id=self.structure.eve_type_id,
            structure_name="friendly keep",
        )
        self.assertEqual(timer.structures_structure_id, self.structure.id)
        self.assertIsNone(timer.structure)
        self.assertEqual(Timer.objects.filter(timer_type="PL").count(), records_before)

    def test_database_lists_structures_only_for_allowed_users(self):
        TimerFactory(
            timer_type=Timer.Type.HULL,
            eve_solar_system_id=self.structure.eve_solar_system_id,
            structure_type_id=self.structure.eve_type_id,
            structure_name="Friendly Keep",
        )
        url = reverse("structuretimers:recon_data")
        self.client.force_login(self.viewer())
        ids = [row["id"] for row in self.client.get(url).json()]
        self.assertNotIn(f"s-{self.structure.id}", ids)

        self.client.force_login(self.viewer("structures.view_all_structures"))
        rows = {row["id"]: row for row in self.client.get(url).json()}
        row = rows[f"s-{self.structure.id}"]
        self.assertEqual(row["reinforcement_time"], "19:00")
        self.assertEqual(row["objective_name"], "+10")
        self.assertEqual(row["owner_name"], "Friendly Corp")
        self.assertEqual(row["timer_count"], 1)
        self.assertIn(self.home.pk, rows)

    def test_picker_offers_and_links_structures(self):
        user = self.viewer("structures.view_all_structures")
        self.client.force_login(user)
        results = self.client.get(
            reverse("structuretimers:select2_database_entries"), {"term": "friendly"}
        ).json()["results"]
        self.assertEqual(results[0]["id"], f"s-{self.structure.id}")

        form = TimerForm(
            user=user,
            data=create_form_data(
                database_entry_2=f"s-{self.structure.id}",
                eve_solar_system_2=self.structure.eve_solar_system_id,
                structure_type_2=self.structure.eve_type_id,
                structure_name="Renamed",
                timer_type=Timer.Type.ARMOR,
                date=FUTURE,
            ),
        )
        self.assertTrue(form.is_valid(), form.errors)
        timer = form.save()
        self.assertEqual(timer.structures_structure_id, self.structure.id)
        self.assertIsNone(timer.structure)

    def test_picker_rejects_structures_the_user_cannot_see(self):
        form = TimerForm(
            user=self.viewer(),
            data=create_form_data(
                database_entry_2=f"s-{self.structure.id}",
                eve_solar_system_2=self.structure.eve_solar_system_id,
                structure_type_2=self.structure.eve_type_id,
                date=FUTURE,
            ),
        )
        self.assertFalse(form.is_valid())
        self.assertIn("database_entry_2", form.errors)


class TestStructuresBridgeMissing(NoSocketsTestCase):
    @patch("structuretimers.structures_bridge.is_available", return_value=False)
    def test_without_aa_structures_nothing_changes(self, _):
        user = UserMainFactory(permissions__=["structuretimers.basic_access"])
        self.assertEqual(structures_bridge.database_rows(user), [])
        self.assertEqual(structures_bridge.picker_results(user, "any"), [])
        self.assertIsNone(structures_bridge.find_structure_id(Timer()))
