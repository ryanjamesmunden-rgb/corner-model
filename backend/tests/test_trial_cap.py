"""The weekly trial allowance, and the ways a cap goes quietly wrong.

Four of them, each with money on one side:

  · counting checkouts rather than trials that started, so ten people who opened Stripe
    and wandered off hold the door shut against every real buyer behind them
  · the week boundary read in UTC, which rolls the allowance over an hour early for half
    the year — British Summer Time — and nobody ever works out why
  · a full week refusing the SALE rather than the free days, which is the mistake
    signup.py's own default was turned off for making
  · the reconcile sweep re-applying an old subscription and filing last week's trial under
    this week, eating a slot from it
"""
import asyncio
import importlib
import os
import sys
from datetime import datetime, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _cap(value="10"):
    os.environ["TRIAL_CAP"] = value
    import trial_cap
    return importlib.reload(trial_cap)


def run(coro):
    return asyncio.get_event_loop().run_until_complete(coro)


def utc(y, m, d, hh=12, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=timezone.utc)


class FakeUsers:
    """Enough of Mongo's matcher for one $gte on a string field."""

    def __init__(self, stamps):
        # Each entry is one account's trial_started_at, or None for an account with none.
        self.rows = [{"trial_started_at": s} if s else {} for s in stamps]

    async def count_documents(self, query):
        field, cond = next(iter(query.items()))
        floor = cond["$gte"]
        return sum(1 for r in self.rows if r.get(field) and r[field] >= floor)


class FakeDb:
    def __init__(self, stamps=()):
        self.users = FakeUsers(list(stamps))


class Broken:
    class users:
        @staticmethod
        async def count_documents(query):
            raise RuntimeError("mongo is down")


class TestTheWeek:
    def test_the_week_starts_on_the_monday_in_london(self):
        t = _cap()
        # Wednesday 2 December 2026 -> Monday 30 November.
        assert t.week_start(utc(2026, 12, 2, 14)).isoformat() == "2026-11-30T00:00:00+00:00"
        assert t.week_end(utc(2026, 12, 2, 14)).isoformat() == "2026-12-07T00:00:00+00:00"

    def test_a_monday_is_its_own_week_start_not_the_one_before(self):
        """A visitor at 9am on the Monday must be inside the week that just began, with a
        full allowance — not the tail of last week's, already spent."""
        t = _cap()
        assert t.week_start(utc(2026, 11, 30, 9)).date().isoformat() == "2026-11-30"

    def test_british_summer_time_is_why_this_is_not_utc(self):
        """00:30 BST on a Monday is still Sunday in UTC. A UTC boundary would hand that
        half-hour the previous week's spent allowance."""
        t = _cap()
        # 2026-06-29 is a Monday; 00:30 London is 23:30 UTC on the Sunday.
        start = t.week_start(utc(2026, 6, 28, 23, 30))
        assert start.date().isoformat() == "2026-06-29", "BST Monday fell into the wrong week"

    def test_a_sunday_night_still_belongs_to_the_week_that_is_ending(self):
        t = _cap()
        assert t.week_start(utc(2026, 12, 6, 23)).date().isoformat() == "2026-11-30"


class TestTheCount:
    def test_only_this_weeks_trials_count(self):
        t = _cap()
        now = utc(2026, 12, 2)
        db = FakeDb(["2026-12-01T10:00:00+00:00",     # this week
                     "2026-11-30T00:00:00+00:00",     # this week, the boundary itself
                     "2026-11-29T23:59:00+00:00",     # last week
                     None])                           # never had one
        assert run(t.taken(db, now)) == 2

    def test_full_at_the_cap_and_not_before(self):
        t = _cap("3")
        now = utc(2026, 12, 2)
        two = FakeDb(["2026-12-01T10:00:00+00:00"] * 2)
        three = FakeDb(["2026-12-01T10:00:00+00:00"] * 3)
        assert run(t.full(two, now)) is False
        assert run(t.full(three, now)) is True

    def test_overshooting_still_reads_as_full_rather_than_wrapping(self):
        """A burst can land eleven trials in a ten-slot week — the cap is checked before
        Stripe confirms. That has to read as full, not as one left over."""
        t = _cap("10")
        db = FakeDb(["2026-12-01T10:00:00+00:00"] * 11)
        state = run(t.state(db, utc(2026, 12, 2)))
        assert state["full"] is True and state["left"] == 0 and state["taken"] == 11


class TestItFailsOpen:
    def test_a_database_failure_leaves_the_trial_available(self):
        """A Mongo blip must not present every visitor with a waiting list. An
        unavailable free week is a far cheaper mistake than an unavailable product."""
        t = _cap()
        assert run(t.taken(Broken(), utc(2026, 12, 2))) == 0
        assert run(t.full(Broken(), utc(2026, 12, 2))) is False

    def test_cap_off_asks_the_database_nothing(self):
        """Uncapped is the state every deployment was in before this existed, and it must
        not start costing a query per /api/config."""
        t = _cap("0")
        assert t.enabled() is False
        assert run(t.taken(Broken())) == 0
        assert run(t.full(Broken())) is False
        assert run(t.state(Broken()))["enabled"] is False

    def test_a_junk_value_turns_the_cap_off_rather_than_to_zero(self):
        """A shop that has accidentally capped itself at nothing because of a typo is
        worse than one with no cap. Same reasoning as signup.SIGNUP_DAY."""
        for junk in ("ten", "", "abc"):
            assert _cap(junk).enabled() is False, junk
        assert _cap("-4").TRIAL_CAP == 0


class TestWhatCountsAsATrial:
    def test_a_trialing_subscription_counts(self):
        assert _cap().started_trial({"status": "trialing"}) is True

    def test_a_converted_trial_still_counts(self):
        """The reconcile sweep can be the first thing to see a subscription, by which time
        the status reads "active". trial_end survives the conversion, and a trial that
        converted is still a trial that was taken."""
        t = _cap()
        assert t.started_trial({"status": "active", "trial_end": 1764547200}) is True

    def test_a_plain_subscription_does_not(self):
        t = _cap()
        assert t.started_trial({"status": "active"}) is False
        assert t.started_trial({}) is False
        assert t.started_trial(None) is False


class TestTheStateServedToThePage:
    def test_it_carries_everything_the_page_needs(self):
        t = _cap("10")
        s = run(t.state(FakeDb(["2026-12-01T10:00:00+00:00"] * 4), utc(2026, 12, 2)))
        assert s == {"enabled": True, "cap": 10, "taken": 4, "left": 6,
                     "full": False, "resets_at": "2026-12-07T00:00:00+00:00"}

    def test_resets_at_names_the_next_monday(self):
        t = _cap("1")
        s = run(t.state(FakeDb(["2026-12-01T10:00:00+00:00"]), utc(2026, 12, 2)))
        assert s["full"] is True
        assert s["resets_at"].startswith("2026-12-07")
