#!/usr/bin/env python3
"""When a once-a-day post should go, for jobs GitHub starts hours late.

WHY THIS EXISTS. GitHub was starting the 07:00 slate at about 14:00 and the 09:00 bets card
at about 16:00, every day, after some of the games on them had finished. The delay is
GitHub's and cannot be configured away, so the jobs stop trusting the cron for the time:
they are started through the night, and the first one to land HOLDS until the hour the post
is for. The repo is public, so a runner sitting idle costs nothing.

THREE COMMANDS, all stdlib only, because they run before anything is installed.

  lead   the first half of a long wait, in a job of its own
  hold   decide go / skip for this run, sleeping first if it is early
  quiet  wait until the backend is not in the middle of a sync

`quiet` is the slate's actual fix. The backend is one small instance: a full sync takes
five to nine minutes, and a board request landing inside one timed out or got a 502. Both
jobs were on the same 07:00 cron as the sync, so on every day the sync had real work to do,
the slate failed.

`lead` exists because a job may live six hours and GitHub's evening crons land at about
01:30, up to seven hours before a post is due. `hold` alone turned those away as too early
and left the morning to whichever later cron arrived next, which on 28 December was 09:56.
Two jobs in a row, each with its own six hours, cover the whole night.
"""
import argparse
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

LONDON = ZoneInfo("Europe/London")
#: A sync still marked as running after this long was killed by a restart, not slow.
DEAD_SYNC_MINUTES = 25


def _at(now, hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


#: Longest first half, inside a job's six-hour limit, and the longest second half.
LEAD_MINUTES, HOLD_MINUTES = 340, 285


def lead_seconds(now, target, until):
    """How long the first job sleeps before handing over to the one that posts."""
    start = _at(now, target)
    if now > _at(now, until):
        start += timedelta(days=1)          # this evening, waiting for tomorrow's post
    wait = max(0, int((start - now).total_seconds()))
    # Further off than both halves together can cover: not this run's to wait for.
    return 0 if wait > (LEAD_MINUTES + HOLD_MINUTES) * 60 else min(wait, LEAD_MINUTES * 60)


def decide(now, target, until, max_wait):
    """(go, seconds to wait first, why). Times are UTC, like the crons and the sync."""
    start, end = _at(now, target), _at(now, until)
    if now > end:
        return False, 0, f"past {until} UTC, too late to be a morning post"
    wait = max(0, int((start - now).total_seconds()))
    if wait > max_wait * 60:
        return False, 0, f"too early to hold for {target} UTC, a later run will take it"
    return True, wait, f"holding {wait // 60} min for {target} UTC" if wait else "due now"


def sync_running(runs, now):
    """Whether any recorded sync is still going."""
    for run in runs or []:
        if run.get("finished_at") or not run.get("started_at"):
            continue
        started = datetime.fromisoformat(run["started_at"])
        if now - started < timedelta(minutes=DEAD_SYNC_MINUTES):
            return True
    return False


def emit(**values):
    lines = "".join(f"{k}={v}\n" for k, v in values.items())
    print(lines, end="", flush=True)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(lines)


def lead(a):
    wait = lead_seconds(datetime.now(timezone.utc), a.target, a.until)
    print(f"::notice::first wait {wait // 60} min, for {a.target} UTC", flush=True)
    time.sleep(wait)


def hold(a):
    if a.manual:
        go, why = True, "started by hand"
    else:
        go, wait, why = decide(datetime.now(timezone.utc), a.target, a.until, a.max_wait)
        print(f"::notice::{why}", flush=True)
        if go and wait:
            time.sleep(wait)
    # Read AFTER the hold, so a run that started before midnight still names the right day.
    today = datetime.now(LONDON).date()
    emit(go=str(go).lower(), day=today, yesterday=today - timedelta(days=1))


def quiet(a):
    deadline = time.monotonic() + a.minutes * 60
    while True:
        try:
            with urllib.request.urlopen(f"{a.backend}/api/sync/runs?limit=3", timeout=60) as r:
                busy = sync_running(json.load(r), datetime.now(timezone.utc))
            state = "a sync is running" if busy else "quiet"
        except Exception as err:  # noqa: BLE001 - asleep, restarting or overloaded: all "wait"
            busy, state = True, f"not answering ({err})"
        print(f"backend: {state}", flush=True)
        if not busy:
            return
        if time.monotonic() + a.every > deadline:
            # NOT A FAILURE. The request after this has its own retries and its own error.
            print("::warning::backend still busy, carrying on anyway")
            return
        time.sleep(a.every)


def main(argv=None):
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("hold")
    h.add_argument("--target", required=True, help="HH:MM UTC the post is for")
    h.add_argument("--until", required=True, help="HH:MM UTC after which it is not worth it")
    h.add_argument("--max-wait", type=int, default=HOLD_MINUTES, help="longest hold, in minutes")
    h.add_argument("--manual", action="store_true")
    w = sub.add_parser("lead")
    w.add_argument("--target", required=True)
    w.add_argument("--until", required=True)
    q = sub.add_parser("quiet")
    q.add_argument("--backend", required=True)
    q.add_argument("--minutes", type=int, default=15)
    q.add_argument("--every", type=int, default=30)
    a = p.parse_args(argv)
    {"lead": lead, "hold": hold, "quiet": quiet}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
