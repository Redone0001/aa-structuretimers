"""Small deterministic Auth fixtures using the public EVE identifiers on both releases."""

import factory

from django.contrib.auth.models import User

from allianceauth.authentication.models import CharacterOwnership
from allianceauth.eveonline.models import (
    EveAllianceInfo,
    EveCharacter,
    EveCorporationInfo,
)
from allianceauth.tests.auth_utils import AuthUtils


class EveAllianceInfoFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = EveAllianceInfo
        django_get_or_create = ("alliance_id",)

    alliance_id = factory.Sequence(lambda i: 99000001 + i)
    alliance_name = factory.Sequence(lambda i: f"Alliance {i}")
    alliance_ticker = factory.Sequence(lambda i: f"A{i}")
    executor_corp_id = 0


class EveCorporationInfoFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = EveCorporationInfo
        django_get_or_create = ("corporation_id",)

    class Params:
        create_alliance = True

    corporation_id = factory.Sequence(lambda i: 98000001 + i)
    corporation_name = factory.Sequence(lambda i: f"Corporation {i}")
    corporation_ticker = factory.Sequence(lambda i: f"C{i}")
    member_count = 15
    alliance = factory.Maybe(
        "create_alliance",
        yes_declaration=factory.SubFactory(EveAllianceInfoFactory),
        no_declaration=None,
    )


class EveCharacterFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = EveCharacter
        exclude = ("employer",)

    character_id = factory.Sequence(lambda i: 90000001 + i)
    character_name = factory.Sequence(lambda i: f"Test Pilot {i}")
    employer = factory.SubFactory(EveCorporationInfoFactory)
    corporation_id = factory.SelfAttribute("employer.corporation_id")
    corporation_name = factory.SelfAttribute("employer.corporation_name")
    corporation_ticker = factory.SelfAttribute("employer.corporation_ticker")
    alliance_id = factory.SelfAttribute("employer.alliance.alliance_id")
    alliance_name = factory.SelfAttribute("employer.alliance.alliance_name")
    alliance_ticker = factory.SelfAttribute("employer.alliance.alliance_ticker")


class UserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User
        skip_postgeneration_save = True

    username = factory.Sequence(lambda i: f"pilot_{i}")
    first_name = "Pilot"
    last_name = factory.Sequence(str)

    @factory.post_generation
    def permissions(self, create, extracted, **kwargs):
        if create and extracted:
            self.user_permissions.add(
                *(AuthUtils.get_permission_by_name(name) for name in extracted)
            )


class UserMainFactory(UserFactory):
    @factory.post_generation
    def main_character(self, create, extracted, character=None, **kwargs):
        if create:
            pilot = character or EveCharacterFactory(
                character_name=self.get_full_name()
            )
            CharacterOwnership.objects.create(
                user=self, character=pilot, owner_hash=f"owner-{pilot.character_id}"
            )
            self.profile.main_character = pilot
            self.profile.save()
