"""Tasks."""

import datetime as dt
from typing import Optional

from celery import shared_task

from django.contrib.auth.models import User
from django.db import DatabaseError, transaction
from django.utils.timezone import now
from esi.decorators import rate_limit_retry_task

from allianceauth.notifications import notify
from allianceauth.services.hooks import get_extension_logger
from allianceauth.services.tasks import QueueOnce

# Re-export the task so Celery autodiscovery registers campaign imports.
from structuretimers import __title__, campaign_jobs, sync_jobs
from structuretimers.app_settings import STRUCTURETIMERS_MAX_AGE_FOR_NOTIFICATIONS
from structuretimers.models import (
    DiscordWebhook,
    DistancesFromStaging,
    NotificationRule,
    ScheduledNotification,
    StagingSystem,
    Structure,
    StructureDistance,
    Timer,
)

prepare_campaign = campaign_jobs.prepare_campaign
deliver_timer_sync = sync_jobs.deliver_timer_sync

logger = get_extension_logger(__name__)
TASK_PRIORITY_HIGH = 4


@shared_task(
    name="structuretimers.tasks.send_messages_for_webhook",
    base=QueueOnce,
    acks_late=True,
)
def send_messages_for_webhook(webhook_pk: int) -> None:
    """Send all currently queued messages for given webhook to Discord."""
    webhook = DiscordWebhook.objects.get(pk=webhook_pk)
    if not webhook.is_enabled:
        logger.info("Tracker %s: DiscordWebhook disabled - skipping sending", webhook)
        return
    logger.info("Started sending messages to webhook %s", webhook)
    webhook.send_queued_messages()
    logger.info("Completed sending messages to webhook %s", webhook)


@shared_task(
    name="structuretimers.tasks.send_scheduled_notification",
    base=QueueOnce,
    bind=True,
    acks_late=True,
)
def send_scheduled_notification(self, scheduled_notification_pk: int) -> None:
    """Send a scheduled notification for a timer based on a notification rule."""
    with transaction.atomic():
        try:
            scheduled_notification = (
                ScheduledNotification.objects.select_for_update().get(
                    pk=scheduled_notification_pk
                )
            )
        except (ScheduledNotification.DoesNotExist, DatabaseError):
            logger.info(
                "ScheduledNotification with pk = %s does not / no longer exist "
                "or is being processed by another task. Discarding.",
                scheduled_notification_pk,
            )
            logger.debug(
                "ScheduledNotification pk = %s. Debug info",
                scheduled_notification_pk,
                exc_info=True,
            )
            return

        scheduled_notification.delete()
        logger.debug(
            "Deleted scheduled_notification in task_id = %s: %r",
            self.request.id,
            scheduled_notification,
        )

    notification_rule = scheduled_notification.notification_rule
    if not notification_rule.is_enabled:
        logger.info(
            "Discarded scheduled notification based on disabled rule: %r",
            scheduled_notification,
        )
        return

    webhook = notification_rule.webhook
    if not webhook.is_enabled:
        logger.warning(
            "Webhook not enabled for %r. Discarding.", scheduled_notification
        )
        return

    timer = scheduled_notification.timer
    if timer.structure_id and timer.structure.destroyed_at:
        logger.info(
            "Discarding notification for destroyed structure: %s", timer.structure_id
        )
        return
    grace_cutoff = now() - dt.timedelta(
        minutes=STRUCTURETIMERS_MAX_AGE_FOR_NOTIFICATIONS
    )
    if (
        not timer.date
        or timer.date < grace_cutoff
        or scheduled_notification.timer_date < grace_cutoff
    ):  # fix issue #28
        logger.warning(
            "Discarding scheduled notification %r for outdated timer.",
            scheduled_notification,
        )
        return

    logger.info(
        "Sending notifications for timer '%s' and rule '%s'",
        timer,
        notification_rule,
    )
    minutes = round((timer.date - now()).total_seconds() / 60)
    mod_text = "**important** " if timer.is_important else ""
    if minutes > 0:
        content = (
            f"The following {mod_text}structure timer will elapse "
            f"in less than **{minutes:,}** minutes:"
        )
    else:
        content = f"The following {mod_text}structure timer has already elapsed:"
    timer.send_notification(
        webhook=webhook,
        content=notification_rule.prepend_ping_text(content),
    )
    send_messages_for_webhook.apply_async(
        args=[webhook.pk], priority=TASK_PRIORITY_HIGH
    )


@shared_task(name="structuretimers.tasks.notify_about_new_timer")
def notify_about_new_timer(timer_pk: int, notification_rule_pk: int) -> None:
    """Send notification about new timer."""
    timer = Timer.objects.get(pk=timer_pk)
    if timer.structure_id and timer.structure.destroyed_at:
        return
    notification_rule = NotificationRule.objects.select_related("webhook").get(
        pk=notification_rule_pk
    )
    if not notification_rule.is_enabled or not notification_rule.webhook.is_enabled:
        return

    author_text = f" by **{timer.eve_character}**" if timer.eve_character else ""
    content = f"New timer added{author_text}:"
    timer.send_notification(
        webhook=notification_rule.webhook,
        content=notification_rule.prepend_ping_text(content),
    )
    send_messages_for_webhook.apply_async(
        args=[notification_rule.webhook.pk], priority=TASK_PRIORITY_HIGH
    )


@shared_task(
    name="structuretimers.tasks.dispatch_scheduled_notifications",
    base=QueueOnce,
    acks_late=True,
)
def dispatch_scheduled_notifications() -> None:
    """Dispatch all scheduled notifications that are currently due."""
    pks = ScheduledNotification.objects.filter(
        notification_date__lte=now()
    ).values_list("pk", flat=True)
    for pk in pks:
        send_scheduled_notification.apply_async(
            kwargs={"scheduled_notification_pk": pk}, priority=TASK_PRIORITY_HIGH
        )


@shared_task(
    name="structuretimers.tasks.schedule_notifications_for_timer",
    base=QueueOnce,
    acks_late=True,
)
def schedule_notifications_for_timer(timer_pk: int, is_new: bool = False) -> None:
    """Schedule notifications for this timer based on notification rules."""
    timer: Timer = Timer.objects.select_related_for_matching().get(pk=timer_pk)
    if timer.structure_id and timer.structure.destroyed_at:
        return
    if not timer.date:
        raise ValueError(f"Not supported for preliminary timers: {timer}")

    if timer.date < now():
        logger.warning("Can not schedule notification for past timer: %s", timer)
        return

    # trigger: newly created
    if is_new:
        rules = (
            NotificationRule.objects.select_related("webhook")
            .filter(
                is_enabled=True,
                trigger=NotificationRule.Trigger.NEW_TIMER_CREATED,
                webhook__is_enabled=True,
            )
            .conforms_with_timer(timer)
        )
        if rules:
            for rule in rules:
                notify_about_new_timer.apply_async(
                    kwargs={"timer_pk": timer.pk, "notification_rule_pk": rule.pk},
                    priority=TASK_PRIORITY_HIGH,
                )

    # trigger: scheduled time reached
    with transaction.atomic():
        # remove existing scheduled notifications if date has changed
        obj: ScheduledNotification
        for obj in timer.scheduled_notifications.exclude(timer_date=timer.date):
            obj.delete()
            logger.info(
                "Removed stale notification for timer #%d, rule #%d",
                obj.timer.pk,
                obj.notification_rule.pk,
            )

        # schedule new notifications
        for notification_rule in NotificationRule.objects.filter(
            is_enabled=True,
            trigger=NotificationRule.Trigger.SCHEDULED_TIME_REACHED,
        ).conforms_with_timer(timer):
            timer.schedule_notification(notification_rule=notification_rule)


@shared_task(
    name="structuretimers.tasks.schedule_notifications_for_rule",
    base=QueueOnce,
    acks_late=True,
)
def schedule_notifications_for_rule(notification_rule_pk: int) -> None:
    """Schedule notifications for all timers confirming with this rule.

    Will recreate all existing and still pending notifications
    """
    notification_rule = NotificationRule.objects.get(pk=notification_rule_pk)
    if notification_rule.trigger == NotificationRule.Trigger.NEW_TIMER_CREATED:
        logger.error(
            "NotificationRule with pk = %s has the wrong trigger. Aborting.",
            notification_rule_pk,
        )
        return

    logger.debug("Checking scheduled notifications for: %s", notification_rule)
    with transaction.atomic():
        obj: ScheduledNotification
        for obj in notification_rule.scheduled_notifications.filter(
            timer_date__gt=now()
        ):
            obj.delete()
            logger.info(
                "Removed stale notification for timer #%d, rule #%d",
                obj.timer.pk,
                obj.notification_rule.pk,
            )

        timer: Timer
        for timer in Timer.objects.filter(
            date__gt=now()
        ).conforms_with_notification_rule(notification_rule):
            timer.schedule_notification(notification_rule=notification_rule)


@shared_task(name="structuretimers.tasks.send_test_message_to_webhook")
def send_test_message_to_webhook(
    webhook_pk: int, user_pk: Optional[int] = None
) -> None:
    """Send a test message to given webhook.
    Optionally inform user about result if user ok is given
    """
    webhook = DiscordWebhook.objects.get(pk=webhook_pk)
    user = User.objects.get(pk=user_pk) if user_pk else None
    logger.info("Sending test message to webhook %s", webhook)
    error_text, success = webhook.send_test_message(user)

    if not user:
        return

    message = (
        f"Error text: {error_text}\nCheck log files for details."
        if not success
        else "No errors"
    )
    level = "success" if success else "error"
    notify(
        user=user,
        title=(
            f"{__title__}: Result of test message to webhook {webhook}: "
            f"{level.upper()}"
        ),
        message=message,
        level=level,
    )


@shared_task(name="structuretimers.tasks.housekeeping")
def housekeeping() -> None:
    """Perform housekeeping tasks"""
    logger.info("Performing housekeeping")
    deleted_count = Timer.objects.delete_obsolete()
    logger.info("Deleted %d obsolete timers.", deleted_count)


@shared_task(name="structuretimers.tasks.calc_staging_system")
def calc_staging_system(staging_system_pk: int, force_update: bool = False) -> None:
    """Recalc distances from a staging system for all timers and structures."""
    for timer_pk in Timer.objects.values_list("pk", flat=True):
        calc_timer_distances_for_staging_system.delay(
            timer_pk, staging_system_pk, force_update
        )
    for structure_pk in Structure.objects.values_list("pk", flat=True):
        calc_structure_distances.delay(structure_pk, force_update)


@shared_task(name="structuretimers.tasks.calc_structure_distances")
@rate_limit_retry_task
def calc_structure_distances(structure_pk: int, force_update: bool = False) -> None:
    """Calc distances of a Database record from every staging system."""
    structure = Structure.objects.get(pk=structure_pk)
    for staging_system in StagingSystem.objects.all():
        obj, created = StructureDistance.objects.get_or_create(
            structure=structure, staging_system=staging_system
        )
        if force_update or created:
            obj.calculate()
            obj.save()


@shared_task(name="structuretimers.tasks.calc_timer_distances_for_all_staging_systems")
def calc_timer_distances_for_all_staging_systems(
    timer_pk: int, force_update: bool = False
) -> None:
    """Recalc distances for a timer from a staging system."""
    timer = Timer.objects.get(pk=timer_pk)
    for staging_system_pk in StagingSystem.objects.values_list("pk", flat=True):
        calc_timer_distances_for_staging_system.apply_async(
            kwargs={
                "timer_pk": timer.pk,
                "staging_system_pk": staging_system_pk,
                "force_update": force_update,
            },
            priority=TASK_PRIORITY_HIGH,
        )


@shared_task(name="structuretimers.tasks.calc_timer_distances_for_staging_system")
@rate_limit_retry_task
def calc_timer_distances_for_staging_system(
    timer_pk: int, staging_system_pk: int, force_update: bool = False
) -> None:
    """Calc distances for a timer from a staging system."""
    timer = Timer.objects.get(pk=timer_pk)
    staging_system = StagingSystem.objects.get(pk=staging_system_pk)
    DistancesFromStaging.objects.calc_timer_for_staging_system(
        timer=timer, staging_system=staging_system, force_update=force_update
    )


@shared_task(
    name="structuretimers.tasks.refresh_discord_timerboards",
    base=QueueOnce,
    acks_late=True,
)
def refresh_discord_timerboards():
    """Poll database state; unchanged boards make no Discord requests."""
    from django.db.models import Q

    from .models import DiscordTimerboard

    for pk in (
        DiscordTimerboard.objects.filter(Q(is_enabled=True) | Q(messages__isnull=False))
        .values_list("pk", flat=True)
        .distinct()
    ):
        refresh_discord_timerboard.delay(pk)


@shared_task(
    name="structuretimers.tasks.refresh_discord_timerboard",
    bind=True,
    max_retries=5,
    acks_late=True,
)
def refresh_discord_timerboard(self, board_pk):
    """Synchronize a locked timerboard and retry failed Discord operations."""
    from discordproxy.exceptions import DiscordProxyException

    from .models import DiscordTimerboard
    from .timerboard import sync_board

    error = None
    with transaction.atomic():
        board = (
            DiscordTimerboard.objects.select_for_update().filter(pk=board_pk).first()
        )
        if board is None:
            return
        try:
            sync_board(board)
        except DiscordProxyException as exc:
            # Commit successful message operations before retrying the remainder.
            error = exc
    if error is not None:
        raise self.retry(exc=error, countdown=60)


@shared_task(
    name="structuretimers.tasks.sync_standings", base=QueueOnce, acks_late=True
)
def sync_standings():
    """Refresh automatic owner standings from the alliance contacts."""
    from . import standings  # pylint: disable=import-outside-toplevel

    standings.sync_all()


@shared_task(
    name="structuretimers.tasks.sync_alliance_directory", base=QueueOnce, acks_late=True
)
def sync_alliance_directory():
    """Refresh public fleet autocomplete; schedule daily in Celery Beat."""
    from .alliance_directory import sync_alliances

    count = sync_alliances()
    logger.info("Alliance directory refreshed: %s active alliances resolved", count)
    return count
