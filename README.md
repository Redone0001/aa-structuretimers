# Structure Timers

This fork of `aa-structuretimers` includes StratCom’s operations, recon campaigns,
regional battle map, Discord boards and timer federation. The Python package,
Django app label and URL namespace are `structuretimers` again. The board is at
`/structuretimers/`.

## Alliance Auth 5.6 and 6.0 preview

This branch is **Structure Timers 4.3.0a2**. It supports AA 5.6 and later 5.x
releases and targets the [AA 6.0.0a2 preview](https://pypi.org/project/allianceauth/6.0.0a2/).
Use the [4.2 master branch](https://github.com/Redone0001/aa-structuretimers/tree/master)
for the current AA 5 deployment.

**Keep AA 5 for automatic aa-structures notifications.** The published
[aa-structures 4.2.1](https://pypi.org/project/aa-structures/4.2.1/) requires
AA below 6. Timer creation, viewing and sharing work without that optional app.
Test AA 6 on a separate instance with compatible plugins.

### Before moving an existing board to AA 6

1. On AA 5.6 or later 5.x, finish any StratCom transfer described below. Keep
   a separate backup. The raw StratCom tables refer to AA 5 database IDs.
2. Install this branch on AA 5, run migrations and verify permissions, timers
   and notification rules. For federated boards, coordinate the
   [sharing upgrade](docs/timer-sync.md#install-and-configure) on all peers.
3. Rehearse the AA 6 upgrade on a backup. Follow Auth’s upgrade instructions
   for all installed apps. Resolve any removed-app migration records flagged by
   Auth, including a retired StratCom installation, before continuing. Keep
   Auth’s integrity checks enabled.
4. Check restricted timers, operations and notifications again after migrating.
   AA 6 moves character, corporation and alliance references to EVE IDs.
   The app uses Auth’s migration for these references.

## Restoring Structure Timers on AA 5

Back up your database, configuration and environment. Stop Auth web processes,
Celery workers and Beat before changing packages or copying data.

- **Existing Structure Timers or the 4.0 compatibility rename** uses the original
  `structuretimers_*` tables. Keep those tables, migrations and permissions.
  If you installed the 4.0 shim, uninstall `aa-stratcom` **before** reinstalling
  this fork. Follow [installation](#installation) and run normal migrations.
  No import or migration reset is required.
- **Independent StratCom 4.1** uses `aa_stratcom_*` tables. Replace
  `"aa_stratcom"` in `INSTALLED_APPS` with `"structuretimers"` and install this
  fork. Keep the source tables and their Auth permissions until verified.
  Run the copy below after migrations and before restarting services.
- **Both boards already contain data**. This version upgrades the existing
  Structure Timers board in place. The copy refuses to combine nonempty boards
  because unrelated records can have the same IDs. Keep the separate StratCom
  data and reconcile those records before retiring that board.

Keep one set of `structuretimers.*` Celery schedules. Move custom
`AA_STRATCOM_*` settings to the corresponding `STRUCTURETIMERS_*` names
(the avatar setting is `STRUCTURETIMER_NOTIFICATION_SET_AVATAR`). Update
`APPS_WITH_PUBLIC_VIEWS` and federation endpoints if used. If your aa-structures
fork sets `STRUCTURES_COMMUNITY_TIMER_DESTINATION`, use `"structuretimers"`
or remove the override. Stock aa-structures discovers the app automatically.
Only newly processed notifications produce timers.

### Copy an independent StratCom 4.1 board

The source app can be uninstalled. The command reads its tables in the same
database. Check the dry-run counts first. Include expired records to keep
scheduled history, or omit `--include-expired` for current and future timers.

```bash
python manage.py migrate
python manage.py structuretimers_import_stratcom --include-expired --dry-run
python manage.py structuretimers_import_stratcom --include-expired
python manage.py collectstatic --noinput
python manage.py check
python -m pip check
```

The copy preserves IDs, links, operations, recon, privacy and matching user and
group permission grants. It leaves the source intact. A completed copy is
idempotent. Dry runs and errors roll back the target changes. To copy just the
Database, use `--recon-only` instead of `--include-expired`. The additional
`--replace-structuretimers-data` option **deletes all target app data** before
a recon-only reimport. Never use that option to combine boards.

Copied Discord boards, webhooks, notification rules and federation connections
start disabled. Review permissions and re-enable only the intended destinations.
Copied boards create their own messages. The target has its own instance UUID.
Reissue receiving keys and configure outbound credentials for the new endpoint
as described in [Timer sharing](docs/timer-sync.md). Verify timers, recon and
roles before restarting Auth, workers and Beat.

## Contents

- [Overview](#overview)
- [Features](#features)
- [Screenshots](#screenshots)
- [Installation](#installation)
- [Settings](#settings)
- [Notification Rules](#notification-rules)
- [Staging system](#staging-system)
- [Permissions](#permissions)
- [Management commands](#management-commands)

## Overview

**Structure Timers** is an enhanced version of the Alliance Auth's Structure Timers app. It offers many additional and useful features and an improved UI. It also provides integrations with several other community apps, e.g. aa-structures.

## Features

Here is an overview of **Structure Timers**'s main features.

- Create and edit timers for structure and moon mining events
- Add notes and screenshots to timers (e.g. with the structure's fitting)
- Get automatic notifications about upcoming timers on Discord
- Restrict timer access to your corporation, alliance or users with special clearance ("OPSEC")
- Find timers quickly with filters and full text search
- Automatic cleanup of elapsed timers
- Integrated with several other community apps

With [aa-structures](https://github.com/AllianceAuth-Apps/aa-structures)
installed, friendly structures appear in the Database directly from that app.
Its notification processor writes timers to this board via
`structuretimers.models.Timer`. Keep that processor running on a writable
instance. A read-only replica receives timers through federation.

## Screenshots

### List of timers

![timerboard](https://i.imgur.com/MNa2IGl.png)

### Details for a timer

![timerboard](https://i.imgur.com/ZEbl2Vc.png)

### Creating a new timer

![timerboard](https://i.imgur.com/LPCEQNr.png)

### Notification on Discord

![notification](https://i.imgur.com/Knq2bif.png)

## Installation

### Step 1 - Check Preconditions

This preview requires `allianceauth>=5.6,<6.1`. The CI matrix covers the
following combinations and upgrades a populated AA 5.6 SQLite database to AA 6.

| Alliance Auth | Django | Python tested |
| --- | --- | --- |
| 5.6.0 | 5.2 | 3.10, 3.11, 3.12 |
| Latest compatible 5.x | 5.2 | 3.12 |
| 6.0.0a2 (alpha) | 6.1 | 3.12, 3.14 |

Structure Timers supports the SDE dependency range `>=0.2.0,<=2.0.0`, with
CI explicitly testing both 0.2.0 and 2.0.0. Existing installations can keep 0.2.0.
Upgrading to 2.0.0 requires its dependency updates, database migrations and an
SDE reload; see the [SDE upgrade notes](docs/releases/3.5.1.md).

Please make sure you meet all preconditions before proceeding:

1. Structure Timers is a plugin for [Alliance Auth](https://gitlab.com/allianceauth/allianceauth). If you don't have Alliance Auth running already, please install it first before proceeding. (see the official [AA installation guide](https://allianceauth.readthedocs.io/en/latest/installation/auth/allianceauth/) for details)

2. Structure Timers needs the app [django-eveuniverse](https://github.com/AllianceAuth-Apps/django-eveuniverse) to function. Please make sure it is installed, before continuing.

Alliance Auth’s built-in `allianceauth.timerboard` can also be installed. It keeps its own records.

### Step 2 - Install app

Activate the virtual environment of the target Auth installation. Keep your
site’s existing dependency constraints. Pin the installed Auth version to
avoid changing it when installing the timer app.

```bash
auth_version=$(python -c 'from importlib.metadata import version; print(version("allianceauth"))')
python -m pip install "allianceauth==$auth_version" \
  "aa-structuretimers @ git+https://github.com/Redone0001/aa-structuretimers.git@codex/aa-5.6-6.0"
python -m pip check
```

On an AA 6 preview instance the command pins the already installed alpha.
Install and migrate Auth itself separately following the instructions for that
release. Check the Python, Redis and plugin requirements first.

### Step 3 - Configure Structure Timers in local.py

Add `"structuretimers"` once to `INSTALLED_APPS`. Ensure `modeltranslation` is
first and enable `eve_sde` once for the regional map. Retain the following
periodic tasks, adding any that are missing.

```python
from celery.schedules import crontab

CELERYBEAT_SCHEDULE["structuretimers_housekeeping"] = {
    "task": "structuretimers.tasks.housekeeping",
    "schedule": crontab(minute=0, hour="*/3"),
}
CELERYBEAT_SCHEDULE["structuretimers_dispatch_scheduled_notifications"] = {
    "task": "structuretimers.tasks.dispatch_scheduled_notifications",
    "schedule": crontab(minute="*"),
}
CELERYBEAT_SCHEDULE["structuretimers_sync_standings"] = {
    "task": "structuretimers.tasks.sync_standings",
    "schedule": crontab(minute=0),
}
CELERYBEAT_SCHEDULE["structuretimers_sync_alliances"] = {
    "task": "structuretimers.tasks.sync_alliance_directory",
    "schedule": crontab(minute=0, hour=0),
}
CELERYBEAT_SCHEDULE["structuretimers_discord_timerboards"] = {
    "task": "structuretimers.tasks.refresh_discord_timerboards",
    "schedule": crontab(minute="*/5"),
}
```

Standings tokens are explicitly selected on the Standing tab or in its
**Standings sources** admin page; they are not automatically selected from other
apps. See [Settings](#settings) for optional notification and retention settings.

For federation, add `"structuretimers"` to the existing `APPS_WITH_PUBLIC_VIEWS` list,
keep the other entries, and configure `STRUCTURETIMERS_SYNC_*` settings and the
`structuretimers.sync_jobs.deliver_timer_sync` schedule. The endpoint is
`/structuretimers/api/v1/sync/timers/`. See [Timer sharing](docs/timer-sync.md).

### Step 4 - Finalize installation

Run migrations & copy static files

```bash
python manage.py migrate
python manage.py collectstatic --noinput
```

Restart your supervisor services for Auth

### Step 5 - Preload Eve Universe data

In order to be able to select solar systems and structure types for timers you need to preload some data from ESI once. If you already have run those commands previously you can skip this step.

Load Eve Online map:

```bash
python manage.py eveuniverse_load_data map
```

```bash
python manage.py structuretimers_load_eve
```

You may want to wait until the data loading is complete before starting to create new timers.

### Step 6 - Copy classic timerboard data (optional)

Keep `allianceauth.timerboard` installed alongside `structuretimers`, then run:

```bash
python manage.py structuretimers_import_timerboard --dry-run
python manage.py structuretimers_import_timerboard
```

This copies **past and future timers**, creator/organization, corporation visibility,
notes, location and important flags. It also copies direct and group timerboard
view/manage permission grants to the equivalent Structure Timers permissions. Source data
and permission assignments stay untouched. Repeated runs only copy new source IDs;
edits and deletions are not synchronized.
Unknown systems/types and unsupported timer types are retained in the original
field archive under **Structure Timers → Timerboard imports** in Django admin; unresolved
system/type links remain empty for an administrator to repair. Load EVE data first.
The import emits no notifications, federation exports or background jobs and is
blocked on read-only replicas. Existing timers in Structure Timers are never overwritten or
merged just because system/time match. Back up your database before upgrading.

### Step 7 - Setup notification rules

If you want to receive notifications about timers on Discord you can setup notification rules on the admin site. e.g. you can setup a rule to send notifications 60 minutes before a timer elapses. Please see [Notification Rules](#notification-rules) for details.

### Step 8 - Setup permissions

Another important step is to setup permissions, to ensure the right people have access features. Please see [Permissions](#permissions) for an overview of all permissions.

## Settings

Here is a list of available settings for this app. They can be configured by adding them to your Auth settings file (`local.py`).

> [!TIP]
> All settings are optional and the app will use the documented default settings if they are not used.

Name | Description | Default
-- | -- | --
`STRUCTURETIMERS_MAX_AGE_FOR_NOTIFICATIONS` | Grace period in minutes. A scheduled notification will still be sent if its timer elapsed less than this many minutes ago, and discarded as outdated otherwise | `15`
`STRUCTURETIMERS_NOTIFICATIONS_ENABLED` | Whether notifications for timers are scheduled at all | `True`
`STRUCTURETIMERS_TIMERS_OBSOLETE_AFTER_DAYS` | Minimum age in days for a timer to be considered obsolete. Obsolete timers will automatically be deleted. If you want to keep all timers, set to `None` | `30`
`STRUCTURETIMERS_DEFAULT_PAGE_LENGTH` | Default page size for timerboard. Must be an integer value from the available options in the app. | `10`
`STRUCTURETIMERS_PAGING_ENABLED` | Whether paging is enabled on the timerboard. | `True`
`STRUCTURETIMER_NOTIFICATION_SET_AVATAR` | Whether structuretimers sets the name and avatar icon of a webhook. When False the webhook will use its own values as set on the platform. | `True`

## Notification Rules

In **Structure Timers** you can receive automatic notifications on Discord for timers by setting up notification rules. Notification rules allow you to define in detail what event and which kind of timers should trigger notifications.

> [!NOTE]
> In general all rules are independent from each other and all enabled rules will be executed for every timer one by one.

### Example setup

Here is an example for a basic setup of rules:

#### Example 1: Notify about every newly created timer without ping (e.g. into a scouts channel)

- Trigger: New timer created
- Scheduled Time: -
- Webhook: YOUR-WEBHOOK
- Ping Type: (no ping)

#### Example 2: Notify 45 minutes before any timer elapses with ping (e.g. into the FC channel)

- Trigger: Scheduled time reached
- Scheduled Time: T - 45 minutes
- Webhook: YOUR-WEBHOOK
- Ping Type: @here

### Key concepts

Here are some key concepts. For all details please see the onscreen help text when creating rules.

#### Triggers

Notifications can be triggered by two kinds of events:

- When a new timers is created
- When the remaining time of timer has reached a defined threshold (e.g. 10 minutes before timer elapses)

#### Webhooks

Each rule has exactly one webhook. You can of course define multiple rules for the same webhook or define rules for different webhooks.

#### Timer clauses

Almost every property of a timer can be used to define rules. For example you can define to get notifications only for timers which hostile objective or only for final timers.

Setting a timer clause is optional - clauses that aren't set will always match any timer.

## Staging system

You can define one or multiple staging systems. Then you can see the distance in jumps and LY from your currently selected staging system to any timer (except for WH systems).

Staging systems can be added or modified on the admin site under: Structure Timers/Staging Systems.

## Permissions

Here are all relevant permissions:

Codename | Description
-- | --
`general - Can access this app and see timers` | Basic permission required by anyone to access this app. Gives access to the list of timers (which timers a user sees can depend on other permissions and settings for a timers)
`general - Can create new timers and edit own timers` | Users with this permission can create new timers and edit or delete their own timers.
`general - Can edit and delete any timer` | Users with this permission can edit and delete any timer.
`general - Can create and see opsec timers` | Users with this permission can create and view timers that are opsec restricted.
`general - Can create, edit and coordinate operations` (`structuretimers.op_coordinator`) | Create and edit operations, see coordinator-only operations, and control selected timers' battle observations within an operation.
`general - Can view shared operations` (`structuretimers.op_viewer`) | Read operations shared with coordinators and viewers; cannot edit operations or control their battle observations.

## Management commands

Use `python manage.py <command> --help` for details.

- **structuretimers_import_stratcom** copies independent StratCom 4.1 records and grants into an empty board. See [the upgrade instructions](#upgrade-to-42).
- **structuretimers_load_eve**: Preload all eve objects required for this app to function
- **structuretimers_import_timerboard**: Copy all classic timerboard timers and access grants without changing source data; supports `--dry-run`
- **structuretimers_migrate_timers**: Legacy importer for supported pending timers only


### Operations

The tabs are ordered **Database, Current, Past, Standing, Recon Campaigns, Ops**.
Regular data views refresh every minute while visible; Ops keeps two-second updates.
Past has a **Show destroyed structures** checkbox, saved per user in a cookie.
Destroyed records remain hidden by default and retain their information and history.
Each tab still requires its existing access permission. The Ops tab requires
`structuretimers.basic_access` plus either `structuretimers.op_coordinator` or
`structuretimers.op_viewer`. Run `python manage.py migrate` after upgrading to add
the operation tables and permissions, then assign these roles to the appropriate
groups. Operations are independent of recon coordinator permissions.

Coordinators create an operation with a name, optional description, an audience
(coordinators only, or coordinators and viewers), and one or more Current timers.
The picker uses Current's presentation and filters, with selection checkboxes on
the right. **Select all matching filters** includes every matching page; changing
filters does not discard previous selections. Coordinators can edit the operation
and its selected timers later. Stale simultaneous edits are rejected for review.

Timer **Assigned to** links now refer to operations, and a timer can belong to
several operations. Only operation viewers and coordinators see links they may
open; coordinator-only operations stay hidden from viewers. Coordinators can
change membership directly on Current. The former per-timer user picker is no
longer offered; existing legacy user assignment data is retained in the backend.

In Django admin, **Operation role templates** defines reusable roles (FC, Recon
coord, Cyno alt, etc.) with zero or more known solar systems. The operation editor
can add one template, **Add all roles**, or add temporary roles. Imported role names
and system lists are snapshots: editing the operation or adding unknown system
names never updates a template or the global system database. Later template
changes apply only to future copies.

The operation roster is shown as **Operation → Roles → Users**. A role may be
unfilled or contain multiple users, and a user may have several roles. Each role
can cover multiple systems; each user can be assigned one or more of that role's
systems independently. Unassigned coverage is shown explicitly and is never
assumed to mean all systems. Roles with no systems (such as FC) need no system
assignment. Other participants appear under **No role**. Coordinators manage roles,
participants and per-person system coverage while creating or editing an
operation; viewers receive live, read-only roster updates. Planning roles never
create AA groups, grant permissions, or give an assigned participant access.
Admin can also repair local role coverage using the operation's inline roster.

Opened **Ops maps** include fleet intelligence, token placement/editing and fleet
range overlays. These use the existing shared regional-map intelligence and token
edit permissions; tokens are not private to an operation. Fleet controls remain
hidden on Current, Database and the operation selection editor.

Opening an operation shows the Current layout with only its selected, permitted
timers. Selection references the original timers, so pause, resume, adjustments and
kill observations are shared with other operations and maps. Timer visibility and
OPSEC rules still apply; sharing an operation never grants extra timer access.
Selected timers remain in an operation's history after expiring or being destroyed.

Visible operation pages and the Ops list check for changes every two seconds;
unchanged responses use ETags. Timer observations update without a page refresh,
and connection failures are shown beside the board. Polling pauses in hidden tabs
and resumes immediately when they become visible. Enabled battle maps also sync
timer observations every two seconds. Forces in the area also refresh every two
seconds in an opened Ops map while the fleet overlay is enabled and the browser
tab is visible. Additions, edits and moves from other users appear automatically.
Polling pauses during local saves or drags and refreshes immediately when returning
to the tab. No additional Celery schedule is required.

### Destroyed structures

Armor timers offer **Mark reinforced**, which records armor destruction and prompts for an optional new Final timer in UTC. A later timer linked to the same Database record or external structure ID is detected before the prompt and checked again when saving; an existing entry is kept rather than duplicated. **Record without new timer** saves the armor outcome alone. Only Final timers (including legacy Hull records) offer **Mark killed**; anchoring and other timer types do not.

Reinforcement history includes dated armor destruction, structure destruction and undo records with the acting user and original scheduled date. These records survive changes to a timer's date and deletion of the timer, and are available in Django admin. The migration also copies existing battle kill/undo observations and manual destruction markers into this history.

Destroyed structures are archived rather than deleted. **Mark killed** on the battle
timeline also archives the linked Database record, preserving fittings, notes,
reinforcement timers and battle observations. Enable **Show destroyed structures and
timers** on the Database tab to browse archived records and their history. **Restore**
undoes the destruction marker and outstanding map kills; Django admin also provides
archive and restore actions under **Structures**. Archived records are excluded from
active lists and Discord timerboards. Apply migrations after upgrading: migration
0024 also archives existing current-schedule map kills.

### Recon campaigns

The **Recon campaigns** navigation link lists active and finished campaigns.
Grant `structuretimers.recon_coordinator` and `structuretimers.basic_access`
to a coordinator user or group in Alliance Auth to enable campaign creation and
coordination. Coordinators enter system names (commas or new lines) and/or select
regions. Region systems are imported from ESI; overlapping selections are deduplicated.
System imports run in the background; failures leave a retryable campaign without
publishing partial region membership.

Users with basic access can reserve multiple systems, release their reservations,
and mark their reserved systems complete. Within reserved systems they can add,
edit, refresh, or delete visible preliminary timers, including another scout's
recon. Existing OPSEC visibility is respected. Coordinators can work on any campaign
system and see reservation identities. Everyone sees reservation and completion
status on the campaign page; reservations and recon update every minute while the page is visible.

A campaign finishes automatically once every system is marked complete, including
systems with no structures. Coordinators may reopen systems, which reactivates the
campaign. Completed systems are read-only within the campaign until reopened.

After upgrading, run `python manage.py migrate` to install the campaign tables and
permission, then assign the coordinator permission to the appropriate group.


Campaigns also offer a **Map view** with one schematic per region. Bundled DOTLAN regional
positions drive the layout; no external map service is contacted. Each selectable system
shows its name and visible preliminary-timer count, with reservation/completion
colors. Selections are shared with the list and use the same bulk actions.
Use the zoom controls and scroll within each map to inspect larger regions.
The chosen view is remembered in the current browser tab. Hold the left mouse
button and drag to pan.

New campaigns import gate connections in the background. For existing campaigns, coordinators can
use **Load / refresh gate connections** in Map view. Missing gate data is shown
explicitly; disconnected campaign systems remain selectable. Maps include only
campaign systems and their SDE stargates region by region. The campaign map shares the
regional map's responsive SVG renderer, schematic placement, structure icons,
spacing controls and keyboard/pan/zoom support. Bulk selection remains synchronized
with List view. Missing SDE positions remain accessible in the system selector.
The sidebar shows the same permitted recon and actions as List view.

See [SDE setup and map behaviour](docs/regional-map.md). Campaign maps now use SDE
coordinates; the old bundled DOTLAN assets are no longer used by the campaign UI.

#### Campaign responsiveness

Campaign creation saves and redirects immediately, without waiting for ESI. Explicit
systems are available immediately; selected regions show **Preparing** until the
Celery worker finishes importing their systems. Completed region membership is
cached for one hour for subsequent campaigns. Maps read gates from the installed SDE; new campaigns do not queue ESI gate imports.
Import failures and broker errors show a retry control. Pending system imports
cannot be reserved or marked complete. Pages poll a small status endpoint and
refresh on completion unless the user has selected systems.

Map data is requested only on opening Map view. Visible timer counts are aggregated
in the database, and SDE normalization is based on the complete region. No recon
visibility restrictions are bypassed or shared between users.

This update requires `python manage.py migrate` and restarting Celery workers so
they discover the campaign import task. The regular Alliance Auth Celery worker
and broker must be running for region imports to finish.


#### Campaign administration

Django admin lists campaigns under **Structure Timers → Recon campaigns**.
Administrators can search by name or creator, filter import/completion status,
rename campaigns, and delete individual or multiple campaigns. Deletion removes
the campaign's reservations and progress, while keeping recon timers and universe
systems. System rows allow adding/removing systems, changing reservations, and
toggling completion; campaign completion is recalculated automatically.

Import metadata is read-only. System editing is disabled during pending/failed
system imports, and the **Retry failed campaign imports** action queues retries.
Create new campaigns through the regular campaign creation page. Non-superuser
staff need the appropriate Django campaign and campaign-system model permissions.

### Timerboard federation API

Timerboards can push timers to other instances, with separate permissions for
API keys and outbound sharing. Destinations choose non-OPSEC or all timers.
A receiver can become a read-only replica of a specific master. See the
[setup, API contract and security design](docs/timer-sync.md) before enabling it.

### D-scan fleet imports

The fleet token editor in an operation map accepts either a public
`https://dscan.info/v/…` URL or a full D-scan copied directly from EVE. They are
separate inputs; pasted text takes priority when both are entered. Saving imports
the largest non-logistics class count as DPS, the larger of Logistics and
Logistics Frigate as logi (not their sum), and the most numerous individual ship
as the token ship. Ties use alphabetical ship names. Other classes are not added
to DPS. A new scan replaces the ship and counts; an invalid scan leaves the token
unchanged. URL imports read the public scan once on save, with no periodic fetch.

When editing, **Reinforcement** starts unchecked. Check it to add the new imported
or manually entered DPS/logi counts to the existing counts. Unknown existing
counts count as zero when adding a known number. Empty incoming manual counts
keep the corresponding saved count. Saved scan inputs are kept in the backend,
but are not automatically replayed during unrelated edits: enter a fresh scan to
import again. The token's other fields, including ship, update normally.

Pasted scans use the existing EVE SDE to identify ships and their classes. Keep
the SDE current; missing type IDs produce an error instead of a partial import.
The standalone parser follows the type-ID counting and SDE classification
approach used by [AA Intel Tool](https://github.com/ppfeufer/aa-intel-tool);
that app does not need to be installed. Apply migrations and collect static files
when upgrading. No new `local.py` or Celery settings are required.

### Discord timerboard bot

Discord timerboards reuse bot messages, splitting rows across messages when needed.
Each timer appears on one line that wraps to fit the screen.

`YYYY-MM-DD HH:MM` • Discord live relative timestamp • System (LY • Range) • Structure type "Name" • Timer type • Objective

The board shows the timer’s saved structure name in quotes after the type, as in **Fortizar** "North Gate" • Armor • Hostile. If the name is blank, only the type appears. Names are limited to 160 characters on Discord.

Dates are EVE time (UTC), in inline code for consistent formatting. Discord updates the relative time automatically without bot edits. Objectives are Friendly, Hostile, Neutral, or Undefined. Distance is from the main staging system (falling back to the first configured staging system), named above each message. Cached distances round up to one decimal place. Range tags use the unrounded distance: Super below 6 LY, Cap from 6 to below 7 LY, Command carrier from 7 to below 7.5 LY, and no tag at 7.5 LY or above. Missing distances display `? LY`. System names link to their Dotlan map using `/map/region/system-name`, with website previews suppressed. Location details are omitted. Standard racial control towers display as `POS`, `POS Small`, or `POS Medium`. Towers without a size suffix are large. Fortizar, Tatara, and Sotiyo names appear in bold. Keepstar appears in bold with a 🏰 beside it. Stored structure names are unchanged.

Upcoming timers appear next due first. Blank lines separate rolling 24-hour groups measured from refresh time; recently elapsed timers form a separate group at the bottom and disappear after one hour without being deleted from the app. Empty groups add no extra spacing. Messages split only between timers and stay within Discord’s 2,000-character limit. Text fields are bounded and Discord markup is escaped. The bot uses discordproxy to edit existing messages only when their content changes; there is no countdown footer.

1. Apply migrations with `python manage.py migrate`. The data migration flags all existing non-preliminary timers.
2. Run [Redone0001/discordproxy 1.6.0](https://github.com/Redone0001/discordproxy) on the proxy server. This app pins the compatible client commit as a dependency. With `--no-deps`, install that client separately only if it is missing or incompatible. Upgrade and restart the proxy server first if it runs in a separate environment. Only the proxy server needs the bot token. Give its bot View Channel, Send Messages, and Read Message History permissions in the target channel. Configure `STRUCTURETIMERS_DISCORD_PROXY_TARGET` in Auth settings if the proxy is not at `localhost:50051` (for Docker, use the proxy service hostname). `STRUCTURETIMERS_DISCORD_PROXY_TIMEOUT` defaults to 30 seconds.
3. In Django admin, add a **Discord timerboard** with the channel ID. All scheduled timer types and **Include unflagged** are selected by default. Deselect Include unflagged to require the per-timer flag. Preliminary timers are always excluded, even if flagged.
4. Add this periodic task and restart Celery workers/beat:

```python
CELERYBEAT_SCHEDULE['structuretimers_discord_timerboards'] = {
    'task': 'structuretimers.tasks.refresh_discord_timerboards',
    'schedule': 300.0, # Every five minutes (seconds)
}
```

Quick Add sets the Discord timerboard flag automatically. Add Timer starts unchecked; editing a timer lets you change the flag. Recon does not expose the flag and always clears it for preliminary timers.

Boards publish the selected timers to everyone who can read the configured Discord channel, including any timers with restricted Auth visibility or OPSEC. Choose channel permissions accordingly. No mentions are sent. Disable a board to remove its messages on the next refresh; wait for that refresh before deleting its configuration. Changing its channel removes the old messages before posting in the new channel.

Existing app housekeeping retention is controlled by `STRUCTURETIMERS_TIMERS_OBSOLETE_AFTER_DAYS` (currently 30 days by default, minimum one day). Discord independently hides timers more than one hour past due on the next refresh, without changing app retention. If you already configured this Celery Beat task, update its interval to 300 seconds; if it is managed in Django admin, update that periodic task there too.

#### Upgrading from the direct Discord transport (3.4.0)

All timerboard message creation, editing, and deletion now use Discord Proxy.
Use the same bot identity that authored existing messages; saved message IDs are
preserved. `STRUCTURETIMERS_DISCORD_BOT_TOKEN` is no longer used by this app and
can be removed from Auth settings after configuring the proxy server.

If the proxy server has a separate virtualenv, upgrade there first and restart
its service using the existing bot configuration:

```bash
python -m pip install --upgrade --no-deps "discordproxy @ git+https://github.com/Redone0001/discordproxy.git@41b0bbd0377bcb426f11675d59e45ddf14f0827a"
```

In the Auth virtualenv, follow [Step 2](#step-2---install-app), run the following
commands and restart Auth, Celery workers and Beat.

```bash
python manage.py migrate
python manage.py collectstatic --noinput
```

For a shared virtualenv, upgrading this app installs the proxy dependency there
as well; restart the proxy before restarting Auth workers. Existing webhook notifications
continue to use their configured webhooks.

### Regional system map

Expand **Map** on Current, Database or an operation to see the rows in that table on the regional map. The map follows the table’s search and filters. It requires `eve_sde` and an imported SDE. See [setup, payload contract, verification and limitations](docs/regional-map.md).
