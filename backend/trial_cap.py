"""How many free trials a week, and what happens to the eleventh person.

WHY A CAP AND NOT A CLOSED DOOR. signup.py already had a gate — one open day a week — and
its own comment records why that default was turned off: "six days in seven, a brand-new
visitor could not subscribe at all", and most people who are told to come back do not. A
count is the same scarcity without that cost. The door is open every day; what runs out is
the free week, and running out leaves something to do rather than a date to remember.

WHAT IS CAPPED IS THE TRIAL, NOT THE SALE. Somebody who arrives when the week's ten are
gone can still subscribe, that minute, at full price — monthly without the free days, or
weekly, which never had any. This is the distinction the whole design rests on: a cap that
turned away paying customers would be a worse version of the window it replaces.

WHAT COUNTS IS A TRIAL THAT STARTED, NOT A CHECKOUT THAT OPENED, and this is the one
decision here with money on both sides of it. Counting checkouts is tempting because it is
immediate, and it is wrong: ten people who open Stripe and wander off would hold the door
shut against real buyers, invisibly, and nothing on the site would explain why signups had
stopped. So the count comes from `trial_started_at`, stamped by apply_subscription when
Stripe confirms a subscription that actually has a trial on it.

THE PRICE OF THAT CHOICE, STATED. Between somebody reaching Stripe and their webhook
landing, the count does not yet include them — so a burst can overshoot by a few. That is
the right direction to be wrong in: eleven trials in a week costs one more free week, where
ten abandoned checkouts costs every sale behind them.

LONDON, NOT UTC, for the same reason signup.py is: the backend runs in UTC, and at 00:30
on a British Summer Time Monday it is still Sunday there. A UTC week boundary would roll
the allowance over an hour early for half the year and nobody would work out why.
"""
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

TZ = ZoneInfo("Europe/London")

# How many trials a week. 0 turns the cap off entirely, which is the state every deployment
# was in before this existed.
#
# A JUNK VALUE FALLS BACK TO OFF, matching signup.SIGNUP_DAY's reasoning exactly: a shop
# that has accidentally capped itself at zero because of a typo in an environment variable
# is worse than one with no cap at all. "0" and "" and "ten" all mean uncapped; only a
# positive integer turns it on.
try:
    TRIAL_CAP = max(0, int(os.environ.get("TRIAL_CAP", "10") or 0))
except ValueError:
    logger.warning("TRIAL_CAP is not a number — the weekly trial cap is off")
    TRIAL_CAP = 0

# The field apply_subscription stamps, once, on the account whose trial began. Named here
# because three modules read it and a typo in any one of them is a silently wrong count.
STARTED_FIELD = "trial_started_at"


def enabled() -> bool:
    return TRIAL_CAP > 0


def _local(now=None) -> datetime:
    """Now, in the zone the week is defined in."""
    if now is None:
        return datetime.now(TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(TZ)


def week_start(now=None) -> datetime:
    """Midnight on the Monday of the current week, London.

    Monday because that is the week every other weekly thing here runs on — the signup
    window's open day, the results the channel publishes — and an allowance that reset on
    a different day from the record it is advertised beside would need explaining.
    """
    local = _local(now)
    monday = local - timedelta(days=local.isoweekday() - 1)
    return monday.replace(hour=0, minute=0, second=0, microsecond=0)


def week_end(now=None) -> datetime:
    """Midnight on the next Monday — when the allowance refills."""
    return week_start(now) + timedelta(days=7)


def _since(now=None) -> str:
    """The week's start as the string the stored field is compared against.

    STRING COMPARISON IS DELIBERATE AND SAFE HERE, because both sides are produced by
    `datetime.isoformat()` on a UTC-aware datetime — the format is fixed-width and the
    offset is always `+00:00`, which is the property ISO-8601 exists for: lexicographic
    order is chronological order. The stored field is written the same way by
    apply_subscription, beside `member_since`, which is how the rest of this codebase
    stores a timestamp.
    """
    return week_start(now).astimezone(timezone.utc).isoformat()


async def taken(db, now=None) -> int:
    """How many trials have started since Monday.

    FAILS OPEN. If the count cannot be taken — no database, a dropped connection — the
    answer is 0, which leaves the trial available. The alternative is a database blip
    presenting every visitor with a waiting list, and an unavailable free week is a far
    cheaper mistake than an unavailable product.
    """
    if not enabled():
        return 0
    try:
        return int(await db.users.count_documents({STARTED_FIELD: {"$gte": _since(now)}}))
    except Exception:                                   # noqa: BLE001 - reported, not raised
        logger.exception("trial cap: could not count this week's trials")
        return 0


async def state(db, now=None) -> dict:
    """The whole allowance, for /api/config.

    Shaped so the join page can render the full state without recomputing the rule — the
    same contract signup.state() has, for the same reason: the page explaining a closed
    door and the endpoint enforcing it must not be able to disagree about it.
    """
    if not enabled():
        return {"enabled": False, "cap": 0, "taken": 0, "left": 0,
                "full": False, "resets_at": None}
    used = await taken(db, now)
    left = max(0, TRIAL_CAP - used)
    return {"enabled": True, "cap": TRIAL_CAP, "taken": used, "left": left,
            "full": left == 0, "resets_at": week_end(now).isoformat()}


async def full(db, now=None) -> bool:
    """Has this week's allowance gone?"""
    if not enabled():
        return False
    return await taken(db, now) >= TRIAL_CAP


def started_trial(sub: dict) -> bool:
    """Did this Stripe subscription actually begin on a trial?

    TWO SIGNALS, EITHER OF WHICH IS ENOUGH. `status == "trialing"` is the obvious one and
    it is not sufficient on its own: the reconcile sweep and a late webhook can both show
    up after the trial has converted, by which time the status reads "active" — and a
    trial that converted is still a trial that was taken. `trial_end` survives the
    conversion, so it is what catches that case.

    Belongs here rather than in billing.py because it defines what the count counts, and
    the count is this module's subject.
    """
    sub = sub or {}
    return bool(sub.get("trial_end")) or sub.get("status") == "trialing"
