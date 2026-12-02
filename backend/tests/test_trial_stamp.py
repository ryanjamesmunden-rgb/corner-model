"""Stamping the moment an account's free week began.

WHY IT IS A STORED FIELD AND NOT A QUESTION ASKED OF STRIPE. trial_cap counts the week's
trials on every /api/config, and asking Stripe to list subscriptions on a page load would
be an API call per visitor. So apply_subscription writes it down once, and the whole
correctness of "ten a week" rests on these four cases.

THE ONE THAT WILL BREAK IF ANYBODY SIMPLIFIES IT is the reconcile sweep: it re-applies
every subscription it finds, every twenty minutes, so it is routinely the first thing to
see a trial that began days ago on an instance that was asleep when the webhook arrived.
Stamping "now" there would file an old trial under this week and eat a slot from it.
"""
import asyncio
import os
import sys
from datetime import datetime, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import billing      # noqa: E402
import trial_cap    # noqa: E402

FIELD = trial_cap.STARTED_FIELD
# 2026-11-24T00:00:00Z — a Tuesday, deliberately in a DIFFERENT week from "now".
TRIAL_START_TS = 1795478400
# A week later, for the trial_end that makes started_trial true.
TRIAL_END_TS = 1796083200


class FakeUsers:
    def __init__(self, rows):
        self.rows = rows

    async def find_one(self, query, projection=None):
        for r in self.rows:
            if all(r.get(k) == v for k, v in query.items()):
                return dict(r)
        return None

    async def update_one(self, query, update):
        for r in self.rows:
            if all(r.get(k) == v for k, v in query.items()):
                r.update(update["$set"])
                return
        raise AssertionError(f"update_one matched nothing: {query}")


class FakeDb:
    def __init__(self, rows):
        self.users = FakeUsers(rows)


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def account(**extra):
    return [{"user_id": "u1", "stripe_customer_id": "cus_1", **extra}]


def sub(status="trialing", **extra):
    return {"id": "sub_1", "status": status, "customer": "cus_1",
            "current_period_end": 1893456000, "cancel_at_period_end": False,
            "metadata": {"user_id": "u1"}, **extra}


def test_a_trial_is_stamped_with_stripes_own_start_not_now():
    """The sweep case. A trial that began last Tuesday must be filed under last Tuesday,
    whatever day we happened to notice it."""
    rows = account()
    run(billing.apply_subscription(FakeDb(rows), sub(trial_start=TRIAL_START_TS,
                                                     trial_end=TRIAL_END_TS)))
    assert rows[0][FIELD] == "2026-11-24T00:00:00+00:00"


def test_a_trial_with_no_start_timestamp_falls_back_to_now():
    """Stripe should always send trial_start on a trialing subscription, but a missing one
    must not leave the account uncounted — that would be a free slot given away twice."""
    rows = account()
    run(billing.apply_subscription(FakeDb(rows), sub(trial_end=TRIAL_END_TS)))
    stamped = datetime.fromisoformat(rows[0][FIELD])
    assert abs((datetime.now(timezone.utc) - stamped).total_seconds()) < 30


def test_an_existing_stamp_is_never_moved():
    """The reconcile sweep re-applies the same subscription every twenty minutes. If each
    pass rewrote the date, one account would occupy a slot in every week forever."""
    rows = account(**{FIELD: "2026-11-24T00:00:00+00:00"})
    run(billing.apply_subscription(FakeDb(rows), sub(status="active",
                                                     trial_start=TRIAL_START_TS,
                                                     trial_end=TRIAL_END_TS)))
    assert rows[0][FIELD] == "2026-11-24T00:00:00+00:00"


def test_a_subscription_with_no_trial_is_not_stamped():
    """Somebody who paid from day one has not spent one of the week's free slots."""
    rows = account()
    run(billing.apply_subscription(FakeDb(rows), sub(status="active")))
    assert FIELD not in rows[0]


def test_a_cancelled_trial_still_counted_against_its_week():
    """Taking the free week and leaving is exactly the thing the cap is rationing. A
    cancellation must not hand the slot back."""
    rows = account()
    run(billing.apply_subscription(FakeDb(rows), sub(status="canceled",
                                                     trial_start=TRIAL_START_TS,
                                                     trial_end=TRIAL_END_TS)))
    assert rows[0][FIELD] == "2026-11-24T00:00:00+00:00"


def test_the_stamp_sorts_the_way_the_count_compares_it():
    """trial_cap.taken compares these strings with $gte, which is only correct because
    isoformat on a UTC-aware datetime is fixed-width with a constant offset. A stamp
    written in any other shape would break the count silently."""
    rows = account()
    run(billing.apply_subscription(FakeDb(rows), sub(trial_start=TRIAL_START_TS,
                                                     trial_end=TRIAL_END_TS)))
    assert rows[0][FIELD].endswith("+00:00")
    assert rows[0][FIELD] > "2026-11-23T00:00:00+00:00"
    assert rows[0][FIELD] < "2026-11-25T00:00:00+00:00"
