"""How many API calls a day this account actually has, read from the provider.

WHY THIS EXISTS RATHER THAN A CONSTANT. Every per-fixture cap in this repo — the odds
window, the week-ahead pass, the closing capture, the formation backfill — was chosen
against a call budget nobody could see from the code. fetch_odds.py's header says "check
the printed call count before widening it" and odds.yml says "narrow it if it is more
than the plan allows", which is the right instinct and leaves the reader doing arithmetic
against a number they have to go and look up on a billing page.

The provider publishes it. /status returns the plan name, the day's limit and how much of
it has been spent, and it does NOT count against the limit itself. So the caps can be set
against the real figure, and a plan change takes effect without anybody editing a YAML
default and getting it wrong.

WHAT IT IS NOT. It is not a guard. Nothing here blocks a fetch, because a fetcher that
silently declined to price a Saturday because an estimate said it was near a ceiling would
be a far worse failure than going over — the board would just be empty, with no error, on
the day it matters most. This reports; the caller decides.

Pure except for the one HTTP call, which is injected, so the arithmetic is testable.
"""
from typing import Dict, Optional

#: Fraction of a day's allowance this repo's scheduled jobs may plan to spend. The rest is
#: head-room for the sync, a manual re-run, and the fact that a "call" that 429s and is
#: retried is still a call. Deliberately not 1.0: a budget spent exactly to the limit has
#: no room for the day somebody runs a backfill by hand.
SAFE_SHARE = 0.6

#: What the scheduled jobs cost per day at a given per-run cap, as (runs per day, name).
#: Kept here rather than in each workflow so the total can be computed in one place and
#: printed. Mirrors the crons in .github/workflows.
JOBS = (
    ("odds window", 24),        # odds.yml, hourly
    ("odds closing", 24),       # odds.yml, hourly
    ("odds ahead", 4),          # odds_ahead.yml, 4x daily
    ("formations", 1),          # lineups.yml, daily
)


def read_status(payload) -> Optional[Dict]:
    """The provider's /status response -> {plan, limit_day, used_day, left_day}.

    Returns None rather than guessing when the shape is not what is expected. A made-up
    limit is worse than no limit here: it would be used to set caps.
    """
    sub = ((payload or {}).get("subscription") or {})
    reqs = ((payload or {}).get("requests") or {})
    limit = reqs.get("limit_day")
    used = reqs.get("current")
    if not isinstance(limit, int) or limit <= 0:
        return None
    used = used if isinstance(used, int) and used >= 0 else 0
    return {
        "plan": sub.get("plan") or "unknown",
        "active": bool(sub.get("active", True)),
        "limit_day": limit,
        "used_day": used,
        "left_day": max(0, limit - used),
    }


def per_run_cap(limit_day: int, runs_per_day: int, share: float = SAFE_SHARE) -> int:
    """How many calls one run of one job may make, splitting the safe share between jobs.

    Split EVENLY across the jobs rather than weighted, because weighting them would be a
    claim about which matters most and nothing has measured that. A caller that wants a
    different split passes its own number; this is the default a cron can rely on.
    """
    if not isinstance(limit_day, int) or limit_day <= 0 or runs_per_day <= 0:
        return 0
    total_runs = sum(r for _, r in JOBS) or 1
    # Each job's share of the daily allowance, then divided by how often it runs.
    budget = limit_day * max(0.0, min(share, 1.0)) / len(JOBS)
    return max(1, int(budget / runs_per_day))


def plan(status: Optional[Dict], share: float = SAFE_SHARE) -> Dict:
    """A readable budget: the limit, what is left, and a per-run cap for each job.

    With no status (the probe failed, or the key is unset) every cap is None and the
    caller keeps whatever default it already had — see the module note on not guarding.
    """
    if not status:
        return {"known": False, "caps": {name: None for name, _ in JOBS}}
    limit = status["limit_day"]
    return {
        "known": True,
        "plan": status["plan"],
        "limit_day": limit,
        "used_day": status["used_day"],
        "left_day": status["left_day"],
        "safe_share": share,
        "caps": {name: per_run_cap(limit, runs, share) for name, runs in JOBS},
        "planned_spend_day": sum(per_run_cap(limit, runs, share) * runs
                                 for _, runs in JOBS),
    }
