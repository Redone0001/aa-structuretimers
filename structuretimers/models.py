"""Models."""

# pylint: disable=too-many-lines

import datetime as dt
import json
from time import sleep
from typing import List, Optional, Tuple
from urllib.parse import urljoin

import dhooks_lite
from django_redis import get_redis_connection
from multiselectfield import MultiSelectField
from multiselectfield.utils import get_max_length
from simple_mq import SimpleMQ

from django.conf import settings
from django.contrib.auth.models import User
from django.core.validators import RegexValidator
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.templatetags.static import static
from django.urls import reverse
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _
from eveuniverse.helpers import meters_to_ly
from eveuniverse.models import EveRegion, EveSolarSystem, EveType

from allianceauth.eveonline.evelinks import dotlan
from allianceauth.eveonline.models import (
    EveAllianceInfo,
    EveCharacter,
    EveCorporationInfo,
)
from allianceauth.services.hooks import get_extension_logger

from structuretimers import __title__, structures_bridge
from structuretimers import sync_models as _sync_models  # noqa: F401
from structuretimers.app_settings import (
    STRUCTURETIMER_NOTIFICATION_SET_AVATAR,
    STRUCTURETIMERS_NOTIFICATIONS_ENABLED,
)
from structuretimers.constants import DATETIME_FORMAT
from structuretimers.managers import (
    DistancesFromStagingManager,
    NotificationRuleManager,
    StructureManager,
    TimerManager,
)
from structuretimers.webhook_queue import decode_datetime, encode_datetime

logger = get_extension_logger(__name__)


def absolute_url(path: str) -> str:
    """Resolve local links for Discord using the configured public site URL."""
    callback = settings.ESI_SSO_CALLBACK_URL.partition("/sso/callback")[0]
    return urljoin(getattr(settings, "SITE_URL", None) or callback, path)


def default_avatar_url() -> str:
    """avatar url for all messages"""
    return absolute_url(static("structuretimers/img/structuretimers_logo.png"))


def _task_calc_staging_system():
    from .tasks import calc_staging_system

    return calc_staging_system


def _task_calc_structure_distances():
    from .tasks import calc_structure_distances

    return calc_structure_distances


def _task_calc_timer_distances_for_all_staging_systems():
    from .tasks import calc_timer_distances_for_all_staging_systems

    return calc_timer_distances_for_all_staging_systems


def _task_schedule_notifications_for_timer():
    from .tasks import schedule_notifications_for_timer

    return schedule_notifications_for_timer


class General(models.Model):
    """Meta model for app permissions"""

    class Meta:
        managed = False
        default_permissions = ()
        permissions = (
            ("basic_access", "Can access this app and see timers"),
            (
                "recon_member",
                "Can see the database, recon campaigns and maps",
            ),
            ("recon_coordinator", "Can create and coordinate recon campaigns"),
            ("create_timer", "Can create new timers and edit own timers"),
            ("manage_timer", "Can edit and delete any timer"),
            ("opsec_access", "Can create and see opsec timers"),
            ("op_coordinator", "Can create, edit and coordinate operations"),
            ("op_viewer", "Can view shared operations"),
            ("manage_sync_keys", "Can manage timer sync API keys and credentials"),
            (
                "manage_timer_sharing",
                "Can configure outbound timer sharing and replica mode",
            ),
        )


class Operation(models.Model):
    """A shared selection of timers; membership never grants timer visibility."""

    class Visibility(models.TextChoices):
        """Operation audiences; timer permissions remain independent."""

        COORDINATORS = "coordinators", "Coordinators only"
        ALL = "all", "Coordinators and viewers"

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    visibility = models.CharField(
        max_length=16, choices=Visibility.choices, default=Visibility.COORDINATORS
    )
    timers = models.ManyToManyField("Timer", related_name="operations", blank=True)
    participants = models.ManyToManyField(
        User, related_name="timer_operations", blank=True
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="created_operations",
    )
    updated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="updated_operations",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    revision = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ("-updated_at", "-pk")

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        """Open this operation's timerboard."""
        return reverse("structuretimers:operation_detail", args=[self.pk])

    @classmethod
    def visible_to(cls, user):
        """Apply operation roles independently of recon and timer permissions."""
        if not user.has_perm("structuretimers.basic_access"):
            return cls.objects.none()
        if user.has_perm("structuretimers.op_coordinator"):
            return cls.objects.all()
        if user.has_perm("structuretimers.op_viewer"):
            return cls.objects.filter(visibility=cls.Visibility.ALL)
        return cls.objects.none()


class OperationRoleTemplate(models.Model):
    """Reusable planning labels and systems; these never grant AA permissions."""

    name = models.CharField(max_length=200, unique=True)
    systems = models.ManyToManyField(
        EveSolarSystem, blank=True, related_name="operation_role_templates"
    )

    class Meta:
        ordering = ("name", "pk")

    def __str__(self):
        return self.name


class OperationRole(models.Model):
    """An operation's independent role snapshot, including temporary systems."""

    operation = models.ForeignKey(
        Operation, on_delete=models.CASCADE, related_name="roles"
    )
    template = models.ForeignKey(
        OperationRoleTemplate,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    name = models.CharField(max_length=200)
    systems = models.JSONField(default=list, blank=True)
    user_systems = models.JSONField(
        default=dict,
        blank=True,
        help_text="Coverage by user ID: each list must contain systems from this role.",
    )
    users = models.ManyToManyField(User, blank=True, related_name="operation_roles")
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("position", "pk")

    def __str__(self):
        return f"{self.operation} · {self.name}"


class Organization(models.Model):
    """A player corporation or alliance that owns structures, with its standing.

    Every owner seen on a structure is remembered here, so it can be picked again
    and given a standing.
    """

    class Category(models.TextChoices):
        """Kinds of organizations that can own structures."""

        CORPORATION = "corporation", _("Corporation")
        ALLIANCE = "alliance", _("Alliance")

    class Standing(models.IntegerChoices):
        """Supported corporation and alliance standing values."""

        TERRIBLE = -10, "-10"
        BAD = -5, "-5"
        NEUTRAL = 0, "0"
        GOOD = 5, "+5"
        EXCELLENT = 10, "+10"

    id = models.PositiveBigIntegerField(primary_key=True, help_text="EVE ID")
    name = models.CharField(max_length=254, db_index=True)
    category = models.CharField(max_length=16, choices=Category.choices)
    alliance = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="corporations",
        limit_choices_to={"category": "alliance"},
    )
    standing_auto = models.SmallIntegerField(
        choices=Standing.choices,
        null=True,
        blank=True,
        help_text="Standing from our alliance contacts, set automatically",
    )
    standing_override = models.SmallIntegerField(
        choices=Standing.choices,
        null=True,
        blank=True,
        help_text="Standing set by a recon coordinator, wins over the automatic one",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)

    def __str__(self) -> str:
        return self.name

    @property
    def effective_standing(self) -> int:
        """Own standing (override first), then the alliance's, else 0."""
        for org in (self, self.alliance):
            if org is None:
                continue
            if org.standing_override is not None:
                return org.standing_override
            if org.standing_auto is not None:
                return org.standing_auto
        return 0

    @staticmethod
    def objective_for_standing(value: int) -> str:
        """Map a standing to its friend-or-foe objective."""
        if value > 0:
            return Timer.Objective.FRIENDLY
        if value < 0:
            return Timer.Objective.HOSTILE
        return Timer.Objective.NEUTRAL

    @property
    def display_name(self) -> str:
        """Include the owning alliance when displaying a corporation."""
        if self.alliance_id:
            return f"{self.name} [{self.alliance.name}]"
        return self.name


class StandingsSource(models.Model):
    """A character whose alliance contacts provide the automatic standings."""

    token = models.ForeignKey("esi.Token", on_delete=models.CASCADE, related_name="+")
    alliance_id = models.PositiveBigIntegerField()
    alliance_name = models.CharField(max_length=254, default="", blank=True)
    added_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=254, default="", blank=True)

    def __str__(self) -> str:
        return f"{self.alliance_name} via {self.token.character_name}"


class DiscordWebhook(models.Model):
    """A Discord webhook"""

    ZKB_KILLMAIL_BASEURL = "https://zkillboard.com/kill/"
    ICON_SIZE = 128

    # delay in seconds between every message sent to Discord
    # this needs to be >= 1 to prevent 429 Too Many Request errors
    SEND_DELAY = 2

    name = models.CharField(
        max_length=64, unique=True, help_text="short name to identify this webhook"
    )
    url = models.CharField(
        max_length=255,
        unique=True,
        help_text=(
            "URL of this webhook, e.g. "
            "https://discordapp.com/api/webhooks/123456/abcdef"
        ),
    )
    notes = models.TextField(
        null=True,
        default=None,
        blank=True,
        help_text="you can add notes about this webhook here if you want",
    )
    is_enabled = models.BooleanField(
        default=True,
        db_index=True,
        help_text="whether notifications are currently sent to this webhook",
    )

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        redis_client = get_redis_connection("default")
        self._main_queue = SimpleMQ(redis_client, f"{__title__}_webhook_{self.pk}_main")
        self._error_queue = SimpleMQ(
            redis_client, f"{__title__}_webhook_{self.pk}_errors"
        )

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(id={self.id}, name='{self.name}')"

    def send_message(
        self,
        content: Optional[str] = None,
        embeds: Optional[List[dhooks_lite.Embed]] = None,
        tts: Optional[bool] = None,
        username: Optional[str] = None,
        avatar_url: Optional[str] = None,
    ) -> int:
        """Adds Discord message to queue for later sending

        Returns updated size of queue
        Raises ValueError if message is incomplete
        """
        if not content and not embeds:
            raise ValueError("Message must have content or embeds to be valid")

        if embeds:
            embeds_list = [obj.asdict() for obj in embeds]
        else:
            embeds_list = None

        message = {}
        if content:
            message["content"] = content
        if embeds_list:
            message["embeds"] = embeds_list
        if tts:
            message["tts"] = tts
        if username:
            message["username"] = username
        if avatar_url:
            message["avatar_url"] = avatar_url

        return self._main_queue.enqueue(json.dumps(message, default=encode_datetime))

    def send_queued_messages(self) -> int:
        """Send all messages in the queue to this webhook

        Return number of successful sent messages

        Messages that could not be sent are put back into the queue for later retry
        """
        message_count = 0
        while True:
            message_json = self._main_queue.dequeue()
            if message_json:
                message = json.loads(message_json, object_hook=decode_datetime)
                logger.debug("Sending message to webhook %s", self)
                if self.send_message_to_webhook(message):
                    message_count += 1
                else:
                    self._error_queue.enqueue(message_json)

                sleep(self.SEND_DELAY)

            else:
                break

        while True:
            message_json = self._error_queue.dequeue()
            if message_json:
                self._main_queue.enqueue(message_json)
            else:
                break

        return message_count

    def queue_size(self) -> int:
        """returns current size of the queue"""
        return self._main_queue.size()

    def clear_queue(self) -> int:
        """deletes all messages from the queue. Returns number of cleared messages."""
        counter = 0
        while True:
            y = self._main_queue.dequeue()
            if y is None:
                break
            counter += 1

        return counter

    def send_message_to_webhook(self, message: dict) -> bool:
        """sends message directly to webhook

        returns True if successful, else False
        """
        hook = dhooks_lite.Webhook(url=self.url)
        if message.get("embeds"):
            embeds = [
                dhooks_lite.Embed.from_dict(embed_dict)
                for embed_dict in message.get("embeds", [])
            ]
        else:
            embeds = None

        response = hook.execute(
            content=message.get("content"),
            embeds=embeds,
            username=message.get("username"),
            avatar_url=message.get("avatar_url"),
            wait_for_response=True,
        )
        logger.debug("headers: %s", response.headers)
        logger.debug("status_code: %s", response.status_code)
        logger.debug("content: %s", response.content)
        if response.status_ok:
            return True

        logger.warning(
            "Failed to send message to Discord. HTTP status code: %d, response: %s",
            response.status_code,
            response.content,
        )
        return False

    @classmethod
    def create_discord_link(cls, name: str, url: str) -> str:
        """Returns a link in markdown format for Disord."""
        return f"[{str(name)}]({str(url)})"

    def send_test_message(self, user: User = None) -> Tuple[str, bool]:
        """Sends a test notification to this webhook and returns send report"""
        try:
            user_text = f" sent by **{user}**" if user else ""
            message = {
                "content": f"Test message for webhook **{self.name}**{user_text}",
                "username": __title__,
                "avatar_url": default_avatar_url(),
            }
            success = self.send_message_to_webhook(message)
        except OSError as ex:
            logger.warning(
                "Failed to send test notification to webhook %s: %s",
                self,
                ex,
                exc_info=True,
            )
            return str(ex), False
        return "(no info)", success

    @staticmethod
    def default_username() -> str:
        """avatar username for all messages"""
        return __title__


class StructureDetails(models.Model):
    """What we know about a structure, shared by Database records and timers.

    Timers keep a copy of their structure's details, because other apps such as
    aa-structures create timers directly with these fields.
    """

    class Objective(models.TextChoices):
        """A timer objective."""

        UNDEFINED = "UN", _("undefined")
        HOSTILE = "HO", _("hostile")
        FRIENDLY = "FR", _("friendly")
        NEUTRAL = "NE", _("neutral")

    class Visibility(models.TextChoices):
        """A timer visibility."""

        UNRESTRICTED = "UN", _("unrestricted")
        ALLIANCE = "AL", _("Alliance only")
        CORPORATION = "CO", _("Corporation only")

    reinforcement_time = models.TimeField(
        verbose_name=_("Vulnerability windows"), null=True, blank=True
    )

    details_notes = models.TextField(
        default="",
        blank=True,
        help_text="Notes with additional information about this timer",
    )

    eve_alliance = models.ForeignKey(
        EveAllianceInfo,
        on_delete=models.SET_DEFAULT,
        default=None,
        null=True,
        blank=True,
        related_name="+",
        help_text="Alliance of the user who created this timer",
    )

    eve_character = models.ForeignKey(
        EveCharacter,
        on_delete=models.SET_DEFAULT,
        default=None,
        null=True,
        blank=True,
        related_name="+",
        help_text="Main character of the user who created this timer",
    )

    eve_corporation = models.ForeignKey(
        EveCorporationInfo,
        on_delete=models.SET_DEFAULT,
        default=None,
        null=True,
        blank=True,
        related_name="+",
        help_text="Corporation of the user who created this timer",
    )

    eve_solar_system = models.ForeignKey(
        EveSolarSystem,
        on_delete=models.CASCADE,
        default=None,
        null=True,
        related_name="+",
    )

    is_opsec = models.BooleanField(
        default=False,
        db_index=True,
        help_text=(
            "Limit access to users with OPSEC clearance. "
            "Can be combined with visibility."
        ),
    )

    location_details = models.CharField(
        max_length=254,
        default="",
        blank=True,
        help_text=(
            "Additional information about the location of this structure, "
            "e.g. name of nearby planet / moon / gate"
        ),
    )

    objective = models.CharField(
        max_length=2, choices=Objective.choices, default=Objective.UNDEFINED
    )

    owner_corporation = models.ForeignKey(
        Organization,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        limit_choices_to={"category": "corporation"},
        help_text="Player corporation owning the structure",
    )

    owner_name = models.CharField(
        max_length=254,
        default=None,
        blank=True,
        null=True,
        help_text="Name of the corporation owning the structure",
    )

    structure_type = models.ForeignKey(
        EveType, on_delete=models.CASCADE, related_name="+", null=True, blank=True
    )

    structure_name = models.CharField(max_length=254, default="", blank=True)

    user = models.ForeignKey(
        User,
        null=True,
        on_delete=models.SET_NULL,
        blank=True,
        related_name="+",
    )

    visibility = models.CharField(
        max_length=2,
        choices=Visibility.choices,
        default=Visibility.UNRESTRICTED,
        db_index=True,
        help_text=(
            "The visibility of this timer can be limited to members"
            " of your organization"
        ),
    )

    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    @property
    def structure_display_name(self) -> str:
        """Return structure name for display."""
        type_name = self.structure_type.name if self.structure_type else _("(unknown)")
        structure_name = f' "{self.structure_name}"' if self.structure_name else ""
        solar_system = self.eve_solar_system.name if self.eve_solar_system else ""
        location = (
            " " + _("near %(location)s") % {"location": self.location_details}
            if self.location_details
            else ""
        )
        return _("%(type)s%(name)s in %(system)s%(location)s") % {
            "type": type_name,
            "name": structure_name,
            "system": solar_system,
            "location": location,
        }

    def user_can_edit(self, user: User) -> bool:
        """Checks if the given user can edit this timer. Returns True or False"""
        from .sync_policy import read_only

        if read_only():
            return False
        return user.has_perm("structuretimers.manage_timer") or (
            self.user == user and user.has_perm("structuretimers.create_timer")
        )

    def label_type_for_objective(self) -> str:
        """returns the Boostrap label type for objective"""
        label_types_map = {
            self.Objective.FRIENDLY: "primary",
            self.Objective.HOSTILE: "danger",
            self.Objective.NEUTRAL: "info",
            self.Objective.UNDEFINED: "secondary",
        }
        if self.objective in label_types_map:
            label_type = label_types_map[self.objective]
        else:
            label_type = "secondary"
        return label_type


# pylint: disable=too-many-locals
class Timer(StructureDetails):
    """A reinforcement timer of a structure in the Database."""

    # TODO: Old constants needed to maintain compatibility with other apps
    # during transition only. REMOVE as soon as possible.

    TYPE_NONE = "NO"
    TYPE_ARMOR = "AR"
    TYPE_HULL = "HL"
    TYPE_FINAL = "FI"
    TYPE_ANCHORING = "AN"
    TYPE_UNANCHORING = "UA"
    TYPE_MOONMINING = "MM"

    OBJECTIVE_UNDEFINED = "UN"
    OBJECTIVE_HOSTILE = "HO"
    OBJECTIVE_FRIENDLY = "FR"
    OBJECTIVE_NEUTRAL = "NE"

    VISIBILITY_UNRESTRICTED = "UN"
    VISIBILITY_ALLIANCE = "AL"
    VISIBILITY_CORPORATION = "CO"

    class Type(models.TextChoices):
        """A time type."""

        NONE = "NO", _("Unspecified")
        ARMOR = "AR", _("Armor")
        HULL = "HL", _("Hull")
        FINAL = "FI", _("Final")
        ANCHORING = "AN", _("Anchoring")
        UNANCHORING = "UA", _("Unanchoring")
        MOONMINING = "MM", _("Moon Mining")
        THEFT = "TF", _("Theft")
        PRELIMINARY = "PL", _("Preliminary")  # special timer with no date

        @classmethod
        def choices_for_notification_rules(cls) -> List["Timer.Type"]:
            """Subset of choices suitable for creating notification rules."""
            return [choice for choice in cls.choices if choice[0] != cls.PRELIMINARY]

    class SpaceType(models.TextChoices):
        """A timer space type."""

        UNDEFINED = "UN", _("undefined")
        HIGH_SEC = "HS", _("highsec")
        LOW_SEC = "LS", _("lowsec")
        NULL_SEC = "NS", _("nullsec")
        WH_SPACE = "WS", _("wh space")

        @classmethod
        def from_eve_solar_system(cls, eve_solar_system: Optional[EveSolarSystem]):
            """Determine the space type of a solar system and return it."""
            if not eve_solar_system:
                return cls.UNDEFINED
            if eve_solar_system.is_high_sec:
                return cls.HIGH_SEC
            if eve_solar_system.is_low_sec:
                return cls.LOW_SEC
            if eve_solar_system.is_null_sec:
                return cls.NULL_SEC
            if eve_solar_system.is_w_space:
                return cls.WH_SPACE
            raise NotImplementedError(
                f"System with unknown space type: {eve_solar_system}"
            )

    date = models.DateTimeField(
        db_index=True,
        null=True,
        help_text="Date when this timer happens",
    )
    details_image_url = models.CharField(
        max_length=1024,
        default=None,
        blank=True,
        null=True,
        help_text=(
            "URL for details like a screenshot of the structure's fitting, "
            "e.g. https://www.example.com/route/image.jpg"
        ),
    )
    discord_timerboard = models.BooleanField(
        default=False, help_text="Include this timer on flag-only Discord timerboards."
    )
    is_important = models.BooleanField(
        default=False,
        help_text="Mark this timer as is_important",
    )
    notification_rules = models.ManyToManyField(
        "NotificationRule",
        through="ScheduledNotification",
        through_fields=("timer", "notification_rule"),
        help_text="Notification rules conforming with this timer",
    )
    structure = models.ForeignKey(
        "Structure",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="timers",
        help_text="Database record of the structure this timer belongs to",
    )
    structures_structure_id = models.BigIntegerField(
        null=True,
        blank=True,
        db_index=True,
        help_text=(
            "ID of the aa-structures structure this timer belongs to, "
            "used instead of a Database record when that app is installed"
        ),
    )
    timer_type = models.CharField(max_length=2, choices=Type.choices, default=Type.NONE)
    assigned_to = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Assigned to"),
    )

    @property
    def assigned_character_name(self):
        """Display the assignee's current main character, with a safe fallback."""
        if not self.assigned_to_id:
            return ""
        profile = getattr(self.assigned_to, "profile", None)
        character = getattr(profile, "main_character", None)
        return (
            character.character_name if character else self.assigned_to.get_username()
        )

    objects = TimerManager()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._original_eve_solar_system_id = self.eve_solar_system_id
        self._original_date = self.date
        self._original_timer_type = self.timer_type

    def save(self, *args, **kwargs):
        """Keep the timer in line with the structure it belongs to.

        A timer without a structure is linked to the matching Database record,
        or to the aa-structures structure, or a new record is created for it.
        """
        from .sync_policy import require_local_write

        require_local_write()
        notification = structures_bridge.is_notification_timer(self)
        if not notification:
            sync_owner(self)
        if not self.structure_id and not self.structures_structure_id:
            if self.eve_solar_system_id:
                # Friendly structures known to aa-structures stay in that app.
                self.structures_structure_id = structures_bridge.find_structure_id(self)
                if not self.structures_structure_id:
                    self.structure = Structure.objects.find_or_create_for_timer(self)
        if self.structure_id and not notification:
            for field in TIMER_COPY_FIELDS:
                setattr(self, field, getattr(self.structure, field))
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            kwargs["update_fields"] = {
                *update_fields,
                "structure",
                "structures_structure_id",
                *[f.removesuffix("_id") for f in TIMER_COPY_FIELDS],
            }
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        """Replicas accept timer deletion only through the authenticated sync API."""
        from .sync_policy import require_local_write

        require_local_write()
        return super().delete(*args, **kwargs)

    def __str__(self):
        if self.timer_type != Timer.Type.PRELIMINARY and self.date:
            date = f" @ {self.date.strftime(DATETIME_FORMAT)}"
        else:
            date = ""
        timer_type = self.get_timer_type_display()
        structure_name = self.structure_display_name
        return _("%(timer_type)s timer for %(structure)s%(date)s") % {
            "timer_type": timer_type,
            "structure": structure_name,
            "date": date,
        }

    def get_absolute_url(self) -> str:
        """Returns the absolute URL of a timer."""
        return reverse("structuretimers:timer_list")

    @property
    def space_type(self) -> "SpaceType":
        """Return space type of a timer."""
        return self.SpaceType.from_eve_solar_system(self.eve_solar_system)

    def label_type_for_timer_type(self) -> str:
        """returns the Boostrap label type for a timer_type"""
        label_types_map = {
            self.Type.NONE: "secondary",
            self.Type.ARMOR: "danger",
            self.Type.HULL: "danger",
            self.Type.FINAL: "danger",
            self.Type.ANCHORING: "warning",
            self.Type.UNANCHORING: "warning",
            self.Type.MOONMINING: "success",
            self.Type.THEFT: "warning",
        }
        if self.timer_type in label_types_map:
            label_type = label_types_map[self.timer_type]
        else:
            label_type = "secondary"
        return label_type

    def schedule_notification(self, notification_rule: "NotificationRule"):
        """Schedule a notification for this timer."""
        if self.timer_type == Timer.Type.PRELIMINARY:
            raise ValueError(f"Can not schedule preliminary timers: {self}")
        if not self.date:
            raise ValueError(f"Timer has no date: {self}")
        if notification_rule.scheduled_time is None:
            raise ValueError(
                f"Notification rule has no scheduled date: {notification_rule}"
            )
        notification_date = self.date - dt.timedelta(
            minutes=notification_rule.scheduled_time
        )
        scheduled_notification, _ = ScheduledNotification.objects.update_or_create(
            timer=self,
            notification_rule=notification_rule,
            defaults={"timer_date": self.date, "notification_date": notification_date},
        )
        logger.info(
            "Scheduled notification for timer #%d, rule #%d",
            scheduled_notification.timer.pk,
            scheduled_notification.notification_rule.pk,
        )

    def send_notification(
        self, webhook: DiscordWebhook, content: Optional[str] = None
    ) -> None:
        """Send notification related to this timer to a webhook."""
        structure_type_name = (
            self.structure_type.name if self.structure_type else "(unknown)"
        )
        solar_system_name = self.eve_solar_system.name if self.eve_solar_system else ""
        title = f"{structure_type_name} in {solar_system_name}"
        if self.structure_name:
            structure_name_text = f'**{structure_type_name}** "{self.structure_name}"'
        else:
            article = "an" if structure_type_name[0:1].lower() in "aeiou" else "a"
            structure_name_text = f"{article} **{structure_type_name}**"

        region_name = (
            self.eve_solar_system.eve_constellation.eve_region.name
            if self.eve_solar_system
            else ""
        )
        solar_system_link = webhook.create_discord_link(
            name=solar_system_name, url=dotlan.solar_system_url(solar_system_name)
        )
        solar_system_text = f"{solar_system_link} ({region_name})"
        near_text = f" near {self.location_details}" if self.location_details else ""
        owned_text = f" owned by **{self.owner_name}**" if self.owner_name else ""
        elapse_at = self.date.strftime(DATETIME_FORMAT) if self.date else "?"
        description = (
            f"The **{self.get_timer_type_display()}** timer for "
            f"{structure_name_text} in {solar_system_text}{near_text}{owned_text} "
            f"will elapse at **{elapse_at}**. "
            f"Our stance is: **{self.get_objective_display()}**."
        )
        structure_icon_url = (
            self.structure_type.icon_url(size=128) if self.structure_type else None
        )
        if self.objective == self.Objective.FRIENDLY:
            color = int("0x375a7f", 16)
        elif self.objective == self.Objective.HOSTILE:
            color = int("0xd9534f", 16)
        else:
            color = None

        embed = dhooks_lite.Embed(
            title=title,
            url=absolute_url(reverse("structuretimers:timer_list")),
            description=description,
            thumbnail=dhooks_lite.Thumbnail(structure_icon_url),
            color=color,
        )
        if STRUCTURETIMER_NOTIFICATION_SET_AVATAR:
            username = __title__
            avatar_url = default_avatar_url()
        else:
            username = None
            avatar_url = None
        webhook.send_message(
            content=content,
            embeds=[embed],
            username=username,
            avatar_url=avatar_url,
        )


class Structure(StructureDetails):
    """A structure in the Database: everything we know about it.

    Its reinforcement timers are kept as Timer rows linked to it, so a structure
    keeps the history of every time it was reinforced.
    """

    fitting = models.TextField(
        default="",
        blank=True,
        help_text="Fitting of the structure, e.g. copied from EVE",
    )
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    destroyed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    destroyed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="destroyed_structure_records",
    )
    destroyed_by_timer = models.ForeignKey(
        "Timer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="destroyed_structure_records",
        help_text="Battle timer that marked this structure destroyed, if applicable.",
    )

    objects = StructureManager()

    # Database records behave like unscheduled timers in shared table code.
    date = None
    details_image_url = None
    is_important = False
    assigned_to_id = None
    assigned_character_name = ""
    timer_type = "PL"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._original_eve_solar_system_id = self.eve_solar_system_id

    def __str__(self) -> str:
        return str(self.structure_display_name)

    def save(self, *args, **kwargs):
        from .sync_policy import require_local_write

        require_local_write()
        sync_owner(self)
        created = self._state.adding
        super().save(*args, **kwargs)
        # Timers keep a copy of their structure's details.
        self.timers.update(**{f: getattr(self, f) for f in TIMER_COPY_FIELDS})
        if created or self.eve_solar_system_id != self._original_eve_solar_system_id:
            self.distances.all().delete()
            _task_calc_structure_distances().apply_async(args=[self.pk], priority=4)
            if not created:
                # Its timers moved with it.
                for timer_pk in self.timers.values_list("pk", flat=True):
                    DistancesFromStaging.objects.filter(timer_id=timer_pk).delete()
                    _task_calc_timer_distances_for_all_staging_systems().apply_async(
                        args=[timer_pk], priority=4
                    )
            self._original_eve_solar_system_id = self.eve_solar_system_id

    def get_absolute_url(self) -> str:
        """Return the Database tab containing this structure."""
        return reverse("structuretimers:timer_list") + "?tab=preliminary"

    def get_timer_type_display(self) -> str:
        """Provide the Database label for shared timer rendering."""
        return "Database"

    def label_type_for_timer_type(self) -> str:
        """Provide the badge style for a Database record."""
        return "secondary"

    def visible_history(self, user):
        """Keep restricted timer observations out of another user's history."""
        # Deleted timers have no remaining visibility scope. Keep their scheduled
        # outcomes in admin; manual structure observations remain visible here.
        return self.history.filter(
            models.Q(timer__isnull=True, scheduled_at__isnull=True)
            | models.Q(timer__in=Timer.objects.visible_to_user(user))
        ).select_related("user")


class StructureHistory(models.Model):
    """Persistent outcomes, retained even when a timer is edited or removed."""

    class Action(models.TextChoices):
        """Confirmed outcomes and corrections shown in reinforcement history."""

        REINFORCED = "reinforced", _("Armor destroyed / reinforced")
        DESTROYED = "destroyed", _("Structure destroyed")
        RESTORED = "restored", _("Destruction undone")

    structure = models.ForeignKey(
        Structure, on_delete=models.CASCADE, related_name="history"
    )
    timer = models.ForeignKey(
        Timer, null=True, blank=True, on_delete=models.SET_NULL, related_name="outcomes"
    )
    next_timer = models.ForeignKey(
        Timer,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="previous_outcomes",
    )
    action = models.CharField(max_length=16, choices=Action.choices)
    at = models.DateTimeField(default=now)
    scheduled_at = models.DateTimeField(null=True, blank=True)
    user = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ("-at", "-pk")
        verbose_name_plural = "Structure history"

    def __str__(self):
        return f"{self.structure} · {self.get_action_display()}"


#: Structure details a timer copies from its Database record.
TIMER_COPY_FIELDS = (
    "eve_solar_system_id",
    "location_details",
    "structure_type_id",
    "structure_name",
    "owner_corporation_id",
    "owner_name",
    "objective",
    "reinforcement_time",
)


def sync_owner(obj) -> None:
    """Keep owner name and friend or foe in line with the owner corporation."""
    if obj.owner_corporation_id:
        obj.owner_name = obj.owner_corporation.name
    elif obj.owner_name:
        # Entries from other apps only bring a name; link known owners.
        obj.owner_corporation = Organization.objects.filter(
            category=Organization.Category.CORPORATION,
            name__iexact=obj.owner_name.strip(),
        ).first()
        if obj.owner_corporation:
            obj.owner_name = obj.owner_corporation.name
    if obj.owner_corporation_id:
        obj.objective = Organization.objective_for_standing(
            obj.owner_corporation.effective_standing
        )


@receiver(post_save, sender=Timer)
def handle_timer_save(
    sender,  # pylint: disable=unused-argument
    instance: Timer,
    created: bool,
    **kwargs,
):
    """Update timer distances from staging and schedule notifications as needed
    after a timer was saved.
    """
    if kwargs.get("raw"):
        return
    schedule_notifications = (
        STRUCTURETIMERS_NOTIFICATIONS_ENABLED
        and instance.timer_type != Timer.Type.PRELIMINARY
    )
    date_changed = instance.date != instance._original_date
    needs_recalc = (
        created
        or date_changed
        or instance.eve_solar_system_id != instance._original_eve_solar_system_id
    )
    if needs_recalc:
        instance.distances.all().delete()
        _task_calc_timer_distances_for_all_staging_systems().apply_async(
            args=[instance.pk], priority=4
        )
    if (
        instance.timer_type == Timer.Type.PRELIMINARY
        and instance._original_timer_type != Timer.Type.PRELIMINARY
    ):
        instance.scheduled_notifications.all().delete()
    if schedule_notifications and (created or date_changed):
        _task_schedule_notifications_for_timer().apply_async(
            kwargs={"timer_pk": instance.pk, "is_new": created}, priority=3
        )


class NotificationRule(models.Model):
    """A notification rule."""

    class Trigger(models.TextChoices):
        """A trigger choice."""

        NEW_TIMER_CREATED = "TC", _("New timer created")
        SCHEDULED_TIME_REACHED = "TR", _("Scheduled time reached")

    # Minutes choices
    MINUTES_0 = 0
    MINUTES_5 = 5
    MINUTES_10 = 10
    MINUTES_15 = 15
    MINUTES_30 = 30
    MINUTES_45 = 45
    MINUTES_60 = 60
    MINUTES_90 = 90
    MINUTES_120 = 120
    MINUTES_CHOICES = (
        (None, "---------"),
        (MINUTES_0, _("T - 0 minutes")),
        (MINUTES_5, _("T - 5 minutes")),
        (MINUTES_10, _("T - 10 minutes")),
        (MINUTES_15, _("T - 15 minutes")),
        (MINUTES_30, _("T - 30 minutes")),
        (MINUTES_45, _("T - 45 minutes")),
        (MINUTES_60, _("T - 60 minutes")),
        (MINUTES_90, _("T - 90 minutes")),
        (MINUTES_120, _("T - 120 minutes")),
    )

    class PingType(models.TextChoices):
        """Ping type for a notification rule."""

        NONE = "PN", "(no ping)"
        HERE = "PH", "@here"
        EVERYONE = "PE", "@everyone"

        def to_text(self) -> str:
            """returns the text for creating the given ping on Discord"""
            my_map = {self.NONE: "", self.HERE: "@here", self.EVERYONE: "@everyone"}
            try:
                return my_map[self]
            except KeyError:
                return ""

    class Clause(models.TextChoices):
        """A clause in a notification rule."""

        ANY = "AN", "any"
        REQUIRED = "RQ", "required"
        EXCLUDED = "EX", "excluded"

    trigger = models.CharField(
        max_length=2,
        choices=Trigger.choices,
        help_text="Trigger for sending a notification",
    )
    scheduled_time = models.PositiveIntegerField(
        choices=MINUTES_CHOICES,
        null=True,
        default=None,
        blank=True,
        db_index=True,
        help_text=(
            "When to sent a notification in relation to when the timer elapses. "
            "Use together with `Scheduled time reached` trigger."
        ),
    )
    webhook = models.ForeignKey(
        DiscordWebhook,
        on_delete=models.CASCADE,
        help_text="The webhook all notifications are sent to",
    )
    ping_type = models.CharField(
        max_length=2,
        choices=PingType.choices,
        default=PingType.NONE,
        help_text="Options for pinging on notification",
    )
    is_enabled = models.BooleanField(
        default=True,
        help_text="whether this rule is currently active",
    )
    require_timer_types = MultiSelectField(
        choices=Timer.Type.choices_for_notification_rules(),
        max_length=get_max_length(Timer.Type.choices_for_notification_rules(), None),
        blank=True,
        help_text=(
            "Timer must have one of the given timer types "
            "or leave blank to match any."
        ),
    )
    exclude_timer_types = MultiSelectField(
        choices=Timer.Type.choices_for_notification_rules(),
        max_length=get_max_length(Timer.Type.choices_for_notification_rules(), None),
        blank=True,
        help_text="Timer must NOT have one of the given timer types",
    )
    require_objectives = MultiSelectField(
        choices=Timer.Objective.choices,
        max_length=get_max_length(Timer.Objective.choices, None),
        blank=True,
        help_text=(
            "Timer must have one of the given objectives "
            "or leave blank to match any."
        ),
    )
    exclude_objectives = MultiSelectField(
        choices=Timer.Objective.choices,
        max_length=get_max_length(Timer.Objective.choices, None),
        blank=True,
        help_text="Timer must NOT have one of the given objectives",
    )
    require_corporations = models.ManyToManyField(
        EveCorporationInfo,
        blank=True,
        related_name="+",
        help_text=(
            "Timer must be created by one of the given corporations "
            "or leave blank to match any."
        ),
    )
    exclude_corporations = models.ManyToManyField(
        EveCorporationInfo,
        blank=True,
        related_name="notification_rule_exclude_corporations",
        help_text="Timer must NOT be created by one of the given corporations",
    )
    require_alliances = models.ManyToManyField(
        EveAllianceInfo,
        blank=True,
        related_name="+",
        help_text=(
            "Timer must be created by one of the given alliances "
            "or leave blank to match any."
        ),
    )
    exclude_alliances = models.ManyToManyField(
        EveAllianceInfo,
        blank=True,
        related_name="+",
        help_text="Timer must NOT be created by one of the given alliances",
    )
    require_visibility = MultiSelectField(
        choices=Timer.Visibility.choices,
        max_length=get_max_length(Timer.Visibility.choices, None),
        blank=True,
        help_text=(
            "Visibility must be one of the selected or leave blank to match any."
        ),
    )
    exclude_visibility = MultiSelectField(
        choices=Timer.Visibility.choices,
        max_length=get_max_length(Timer.Visibility.choices, None),
        blank=True,
        help_text="Visibility must NOT be one of the selected",
    )
    is_important = models.CharField(
        max_length=2,
        choices=Clause.choices,
        default=Clause.ANY,
        help_text="Wether the timer must be important",
    )
    is_opsec = models.CharField(
        max_length=2,
        choices=Clause.choices,
        default=Clause.ANY,
        help_text="Wether the timer must be OPSEC",
    )
    require_regions = models.ManyToManyField(
        EveRegion,
        blank=True,
        related_name="+",
        help_text=(
            "Timer must be created within one of the given regions "
            "or leave blank to match any."
        ),
    )
    exclude_regions = models.ManyToManyField(
        EveRegion,
        blank=True,
        related_name="+",
        help_text="Timer must NOT be created within one of the given regions",
    )
    require_space_types = MultiSelectField(
        choices=Timer.SpaceType.choices,
        max_length=get_max_length(Timer.SpaceType.choices, None),
        blank=True,
        help_text=(
            "Space type must be one of the selected or leave blank to match any."
        ),
    )
    exclude_space_types = MultiSelectField(
        choices=Timer.SpaceType.choices,
        max_length=get_max_length(Timer.SpaceType.choices, None),
        blank=True,
        help_text="Space Type must NOT be one of the selected",
    )

    objects = NotificationRuleManager()

    def __str__(self) -> str:
        return f"Notification Rule #{self.id}"

    @staticmethod
    def _import_schedule_notifications_for_rule() -> object:
        from .tasks import schedule_notifications_for_rule

        return schedule_notifications_for_rule

    @property
    def ping_type_text(self) -> str:
        """Returns the ping type as string."""
        return self.PingType(self.ping_type).to_text()

    def prepend_ping_text(self, text: str) -> str:
        """prepends ping text to given text and returns it as new text string"""
        return f"{self.ping_type_text} {text}" if self.ping_type_text else text

    # pylint: disable=too-many-branches
    def is_matching_timer(self, timer: "Timer") -> bool:
        """returns True if notification rule is matching the given timer, else False"""
        if timer.date is None:
            return False

        is_matching = True
        if is_matching and self.is_important == self.Clause.REQUIRED:
            is_matching = timer.is_important

        if is_matching and self.is_important == self.Clause.EXCLUDED:
            is_matching = not timer.is_important

        if is_matching and self.is_opsec == self.Clause.REQUIRED:
            is_matching = timer.is_opsec

        if is_matching and self.is_opsec == self.Clause.EXCLUDED:
            is_matching = not timer.is_opsec

        if is_matching and self.require_visibility:
            is_matching = timer.visibility in self.require_visibility

        if is_matching and self.exclude_visibility:
            is_matching = timer.visibility not in self.exclude_visibility

        if is_matching and self.require_timer_types:
            is_matching = timer.timer_type in self.require_timer_types

        if is_matching and self.exclude_timer_types:
            is_matching = timer.timer_type not in self.exclude_timer_types

        if is_matching and self.require_objectives:
            is_matching = timer.objective in self.require_objectives

        if is_matching and self.exclude_objectives:
            is_matching = timer.objective not in self.exclude_objectives

        if is_matching and self.require_corporations.exists():
            is_matching = timer.eve_corporation in self.require_corporations.all()

        if is_matching and self.exclude_corporations.exists():
            is_matching = timer.eve_corporation not in self.exclude_corporations.all()

        if is_matching and self.require_alliances.exists():
            is_matching = timer.eve_alliance in self.require_alliances.all()

        if is_matching and self.exclude_alliances.exists():
            is_matching = timer.eve_alliance not in self.exclude_alliances.all()

        if is_matching and timer.eve_solar_system and self.require_regions.exists():
            is_matching = (
                timer.eve_solar_system.eve_constellation.eve_region
                in self.require_regions.all()
            )

        if is_matching and timer.eve_solar_system and self.exclude_regions.exists():
            is_matching = (
                timer.eve_solar_system.eve_constellation.eve_region
                not in self.exclude_regions.all()
            )
        if is_matching and self.require_space_types:
            is_matching = timer.space_type in self.require_space_types

        if is_matching and self.exclude_space_types:
            is_matching = timer.space_type not in self.exclude_space_types

        return is_matching


@receiver(post_save, sender=NotificationRule)
def handle_rule_save(
    sender,  # pylint: disable=unused-argument
    instance: NotificationRule,
    **kwargs,
):
    """Update scheduled notifications a needed on save."""
    if kwargs.get("raw"):
        return
    if instance.trigger == NotificationRule.Trigger.SCHEDULED_TIME_REACHED:
        if STRUCTURETIMERS_NOTIFICATIONS_ENABLED and instance.is_enabled:
            instance._import_schedule_notifications_for_rule().apply_async(
                kwargs={"notification_rule_pk": instance.pk}, priority=4
            )
        else:
            instance.scheduled_notifications.all().delete()

    if instance.trigger == NotificationRule.Trigger.NEW_TIMER_CREATED:
        instance.scheduled_notifications.all().delete()


class ScheduledNotification(models.Model):
    """A scheduled notification task"""

    timer = models.ForeignKey(
        Timer, on_delete=models.CASCADE, related_name="scheduled_notifications"
    )
    notification_rule = models.ForeignKey(
        NotificationRule,
        on_delete=models.CASCADE,
        related_name="scheduled_notifications",
    )

    timer_date = models.DateTimeField(db_index=True)
    notification_date = models.DateTimeField(db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["timer", "notification_rule"],
                name="unique_notification_schedule",
            )
        ]

    def __repr__(self) -> str:
        return (
            f"ScheduledNotification(timer='{self.timer}', "
            f"notification_rule='{self.notification_rule}', "
            f"timer_date='{self.timer_date}', "
            f"notification_date='{self.notification_date}')"
        )


class StagingSystem(models.Model):
    """A staging system."""

    eve_solar_system = models.OneToOneField(
        EveSolarSystem,
        on_delete=models.SET_DEFAULT,
        default=None,
        null=True,
        blank=True,
        related_name="+",
    )  # TODO: Remove Nullable if possible, because it is causing issues
    is_main = models.BooleanField(default=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._original_eve_solar_system_id = self.eve_solar_system_id

    def __str__(self) -> str:
        return str(self.eve_solar_system)


@receiver(post_save, sender=StagingSystem)
def handle_staging_system_save(
    sender,  # pylint: disable=unused-argument
    instance: StagingSystem,
    created: bool,
    **kwargs,
):
    """Update distances for staging system on save as needed."""
    if kwargs.get("raw"):
        return
    needs_recalc = (
        created
        or instance.eve_solar_system_id != instance._original_eve_solar_system_id
    )
    if instance.is_main:
        StagingSystem.objects.exclude(pk=instance.pk).update(is_main=False)
    if needs_recalc:
        instance.distances.all().delete()
        _task_calc_staging_system().delay(instance.pk)


class DistancesFromStaging(models.Model):
    """A distance from a staging system."""

    timer = models.ForeignKey(Timer, on_delete=models.CASCADE, related_name="distances")
    staging_system = models.ForeignKey(
        StagingSystem, on_delete=models.CASCADE, related_name="distances"
    )

    light_years = models.FloatField(null=True, default=None, blank=True)
    jumps = models.PositiveIntegerField(null=True, default=None, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = DistancesFromStagingManager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["timer", "staging_system"], name="fpk_distances_from_staging"
            )
        ]

    def __str__(self) -> str:
        return f"{self.timer}-{self.staging_system}"

    def calculate(self):
        """Calculate all distances."""
        if self.staging_system.eve_solar_system:
            self.light_years = meters_to_ly(
                self.staging_system.eve_solar_system.distance_to(
                    self.timer.eve_solar_system
                )
            )
            self.jumps = self.staging_system.eve_solar_system.jumps_to(
                self.timer.eve_solar_system
            )


class StructureDistance(models.Model):
    """Distance of a Database record from a staging system."""

    structure = models.ForeignKey(
        Structure, on_delete=models.CASCADE, related_name="distances"
    )
    staging_system = models.ForeignKey(
        StagingSystem, on_delete=models.CASCADE, related_name="structure_distances"
    )
    light_years = models.FloatField(null=True, default=None, blank=True)
    jumps = models.PositiveIntegerField(null=True, default=None, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["structure", "staging_system"],
                name="fpk_structure_distances_from_staging",
            )
        ]

    def __str__(self) -> str:
        return f"{self.structure}-{self.staging_system}"

    def calculate(self):
        """Calculate all distances."""
        origin = self.staging_system.eve_solar_system
        if origin and self.structure.eve_solar_system:
            self.light_years = meters_to_ly(
                origin.distance_to(self.structure.eve_solar_system)
            )
            self.jumps = origin.jumps_to(self.structure.eve_solar_system)


class ReconCampaign(models.Model):
    """Coordinate recon reservations and imports for a group of systems."""

    class ImportStatus(models.TextChoices):
        """States of a campaign systems or stargates import."""

        READY = "ready", "Ready"
        PENDING = "pending", "Importing"
        FAILED = "failed", "Import failed"

    region_ids = models.JSONField(default=list, blank=True)
    import_status = models.CharField(
        max_length=10, choices=ImportStatus.choices, default=ImportStatus.READY
    )
    gates_status = models.CharField(
        max_length=10, choices=ImportStatus.choices, default=ImportStatus.READY
    )
    name = models.CharField(max_length=200)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        """Return the campaign detail page."""
        return reverse("structuretimers:campaign_detail", args=[self.pk])


class ReconCampaignSystem(models.Model):
    """Track one system's reservation and completion within a campaign."""

    campaign = models.ForeignKey(
        ReconCampaign, related_name="systems", on_delete=models.CASCADE
    )
    solar_system = models.ForeignKey(
        EveSolarSystem,
        on_delete=models.PROTECT,
    )
    reserved_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="recon_reservations",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="completed_recon_systems",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["campaign", "solar_system"], name="unique_recon_campaign_system"
            )
        ]
        ordering = ["solar_system__name"]


def default_timerboard_types():
    """All scheduled timer types are selected on a new board."""
    return [value for value, _label in Timer.Type.choices_for_notification_rules()]


class DiscordTimerboard(models.Model):
    """A persistent Discord bot timerboard in one channel."""

    name = models.CharField(max_length=100)
    channel_id = models.CharField(
        max_length=20,
        unique=True,
        validators=[RegexValidator(r"^[0-9]{1,20}$", "Enter a Discord channel ID.")],
    )
    is_enabled = models.BooleanField(default=True)
    include_unflagged = models.BooleanField(
        default=True, help_text="Also post timers without the Discord timerboard flag."
    )
    timer_types = MultiSelectField(
        choices=Timer.Type.choices_for_notification_rules(),
        default=default_timerboard_types,
        max_length=23,
        blank=True,
        help_text="Only selected types are posted. Preliminary timers are always excluded.",
    )

    def __str__(self):
        return self.name


class DiscordTimerboardMessage(models.Model):
    """Saved message state; updated only after Discord accepts a change."""

    board = models.ForeignKey(
        DiscordTimerboard, on_delete=models.CASCADE, related_name="messages"
    )
    channel_id = models.CharField(max_length=20)
    message_id = models.CharField(max_length=20)
    legacy_message_id = models.CharField(max_length=20, blank=True, default="")
    position = models.PositiveIntegerField()
    content = models.TextField()

    class Meta:
        ordering = ("position", "pk")


class MapTimerState(models.Model):
    """Manual battle observations; dates and notification schedules stay intact."""

    timer = models.OneToOneField(
        Timer, on_delete=models.CASCADE, related_name="map_state"
    )
    events = models.JSONField(default=list)
    revision = models.PositiveIntegerField(default=0)


class MapFleetToken(models.Model):
    """Quick battle intelligence shared with regional-map users."""

    creator = models.ForeignKey(User, on_delete=models.CASCADE)
    system_id = models.PositiveIntegerField(db_index=True)
    alliance_name = models.CharField(max_length=200, blank=True)
    alliance_id = models.PositiveIntegerField(null=True, blank=True)
    ship_name = models.CharField(max_length=200, blank=True)
    ship_id = models.PositiveIntegerField(null=True, blank=True)
    dps = models.PositiveIntegerField(null=True, blank=True)
    logi = models.PositiveIntegerField(null=True, blank=True)
    mobility = models.CharField(
        max_length=20,
        default="gate",
        choices=[
            ("super", "Super range"),
            ("carrier", "Carrier"),
            ("conduit", "Conduit carrier"),
            ("blops", "Blops"),
            ("gate", "Gate"),
        ],
    )
    stance = models.CharField(
        max_length=10, default="foe", choices=[("friend", "Friend"), ("foe", "Foe")]
    )
    dscan = models.TextField(blank=True, max_length=50000)
    dscan_url = models.URLField(blank=True, max_length=500)
    note = models.TextField(blank=True, max_length=5000)
    updated_at = models.DateTimeField(auto_now=True)
    revision = models.PositiveIntegerField(default=0)

    def user_can_edit(self, user):
        """Allow the creator or a timer manager to edit this fleet token."""
        return self.creator_id == user.pk or user.has_perm(
            "structuretimers.manage_timer"
        )


class TimerboardImport(models.Model):
    """Durable copy provenance, including source fields without a native equivalent."""

    source_id = models.PositiveBigIntegerField(unique=True)
    timer = models.OneToOneField(
        Timer,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="timerboard_import",
    )
    source_data = models.JSONField()
    imported_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Timerboard #{self.source_id}"


class StructureTimersImport(models.Model):
    """Completion marker for an atomic, non-destructive legacy copy."""

    source = models.CharField(max_length=40, primary_key=True, default="aa_stratcom")
    completed_at = models.DateTimeField(null=True)
    counts = models.JSONField(default=dict)
