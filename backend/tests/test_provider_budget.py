"""Unit tests for the provider call budget.

The important ones guard the two refusals: a /status response that is not the shape
expected must come back as "unknown" rather than a made-up limit, and an unknown budget
must leave every cap alone rather than substituting a number. A fabricated limit here
would be used to SET caps, so it is worse than having none."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import provider_budget as pb  # noqa: E402


def status(limit=7500, current=1200, plan="Pro", active=True):
    return {"subscription": {"plan": plan, "active": active, "end": "2027-01-01"},
            "requests": {"current": current, "limit_day": limit}}


# --- read_status ---
def test_reads_the_plan_and_the_days_allowance():
    got = pb.read_status(status())
    assert got == {"plan": "Pro", "active": True, "limit_day": 7500,
                   "used_day": 1200, "left_day": 6300}


@pytest.mark.parametrize("payload", [
    None, {}, {"requests": {}}, {"requests": {"limit_day": 0}},
    {"requests": {"limit_day": -5}}, {"requests": {"limit_day": "7500"}},
    {"requests": {"limit_day": None}}, {"subscription": {"plan": "Pro"}},
])
def test_an_unexpected_shape_is_unknown_not_a_guess(payload):
    assert pb.read_status(payload) is None


def test_a_missing_or_odd_usage_figure_reads_as_zero_spent():
    """The limit is the number caps are set from; usage is only reported. A missing
    `current` must not make the whole status unusable."""
    assert pb.read_status({"requests": {"limit_day": 100}})["used_day"] == 0
    assert pb.read_status({"requests": {"limit_day": 100, "current": -3}})["used_day"] == 0
    assert pb.read_status({"requests": {"limit_day": 100, "current": "x"}})["used_day"] == 0


def test_usage_over_the_limit_leaves_nothing_rather_than_a_negative():
    assert pb.read_status(status(limit=100, current=140))["left_day"] == 0


def test_an_inactive_subscription_is_reported_not_hidden():
    assert pb.read_status(status(active=False))["active"] is False


# --- per_run_cap ---
def test_a_bigger_plan_buys_a_bigger_cap():
    small = pb.per_run_cap(7500, runs_per_day=24)
    big = pb.per_run_cap(150000, runs_per_day=24)
    assert big > small > 0


def test_a_job_that_runs_less_often_gets_a_bigger_per_run_cap():
    hourly = pb.per_run_cap(7500, runs_per_day=24)
    daily = pb.per_run_cap(7500, runs_per_day=1)
    assert daily > hourly


@pytest.mark.parametrize("bad", [0, -1, None, "7500"])
def test_a_missing_limit_gives_no_cap(bad):
    assert pb.per_run_cap(bad, runs_per_day=24) == 0


def test_zero_runs_is_not_a_division_by_zero():
    assert pb.per_run_cap(7500, runs_per_day=0) == 0


def test_a_cap_is_never_zero_for_a_real_plan():
    """Rounding a tiny allowance down to zero would silently switch a job off."""
    assert pb.per_run_cap(10, runs_per_day=24) >= 1


def test_the_share_is_honoured_and_clamped():
    base = pb.per_run_cap(10000, 4, share=0.6)
    assert pb.per_run_cap(10000, 4, share=0.3) < base
    assert pb.per_run_cap(10000, 4, share=5.0) == pb.per_run_cap(10000, 4, share=1.0)
    assert pb.per_run_cap(10000, 4, share=-1.0) >= 1


# --- plan ---
def test_the_planned_spend_stays_inside_the_safe_share():
    """The whole point of the arithmetic: what the crons intend to spend must sit under
    the fraction of the day's allowance this repo claims."""
    for limit in (7500, 75000, 150000):
        p = pb.plan(pb.read_status(status(limit=limit)))
        assert p["planned_spend_day"] <= limit * pb.SAFE_SHARE + len(pb.JOBS)
        assert p["planned_spend_day"] > 0


def test_every_job_gets_a_cap():
    p = pb.plan(pb.read_status(status()))
    assert set(p["caps"]) == {name for name, _ in pb.JOBS}
    assert all(v >= 1 for v in p["caps"].values())


def test_an_unknown_budget_leaves_every_cap_alone():
    """None means "keep whatever default you had" — never a substituted number."""
    p = pb.plan(None)
    assert p["known"] is False
    assert set(p["caps"]) == {name for name, _ in pb.JOBS}
    assert all(v is None for v in p["caps"].values())


def test_the_plan_reports_what_it_was_computed_from():
    p = pb.plan(pb.read_status(status(limit=75000, current=4000, plan="Mega")))
    assert p["plan"] == "Mega"
    assert p["limit_day"] == 75000 and p["used_day"] == 4000 and p["left_day"] == 71000
    assert p["safe_share"] == pb.SAFE_SHARE
