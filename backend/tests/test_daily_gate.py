"""The morning posts go out in the morning, once, and never in the middle of a sync.

GitHub was starting the 07:00 slate at 14:00 and the 09:00 bets card at 16:00, and the
slate failed on every day it overlapped a real sync. Neither showed up as a bug in any one
file: the times were right, the code was right, and the posts were late or missing.
"""
import importlib.util
import os
import re
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("daily_gate", os.path.join(ROOT, "tools", "daily_gate.py"))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


JOBS = {"daily_slip.yml": "Build today's slate",
        "daily_bets.yml": "Freeze and build today's bets",
        "free_results.yml": "Settle and post",
        "digest.yml": "Build it",
        "streak_finder.yml": "Build the finder"}


def at(hhmm, day=28):
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, day, h, m, tzinfo=timezone.utc)


def decide(hhmm):
    go, wait, _ = gate.decide(at(hhmm), "07:30", "15:00", 285)
    return go, wait // 60


def workflow(name):
    with open(os.path.join(ROOT, ".github", "workflows", name), encoding="utf-8") as f:
        return f.read()


class TestWhenItGoes:
    def test_an_early_run_holds_until_the_hour(self):
        assert decide("04:30") == (True, 180)

    def test_one_that_lands_far_too_early_leaves_it_to_the_next(self):
        assert decide("00:10")[0] is False
        assert decide("23:10")[0] is False

    def test_a_late_one_goes_at_once(self):
        assert decide("09:12") == (True, 0)

    def test_the_afternoon_is_too_late(self):
        assert decide("15:01")[0] is False

    def test_the_hold_fits_inside_the_job(self):
        """A hold longer than the job's own limit is killed just before it posts."""
        for name in JOBS:
            limit = int(re.search(r"timeout-minutes: (\d+)   # most", workflow(name))[1])
            assert 285 + 30 <= limit <= 360, name


class TestTheWholeNightIsCovered:
    """28 December: the 01:43 arrival was turned away as too early and the slate, bets and
    digest went at about 10:00, whenever the next cron happened to land."""

    def goes_at(self, now, target):
        now += timedelta(seconds=gate.lead_seconds(now, target, "15:00"))
        go, wait, _ = gate.decide(now, target, "15:00", gate.HOLD_MINUTES)
        return (now + timedelta(seconds=wait)).strftime("%d %H:%M") if go else None

    def test_any_arrival_from_the_first_cron_on_posts_on_time(self):
        for name in JOBS:
            src = workflow(name)
            target = re.search(r"hold --target (\d\d:\d\d)", src)[1]
            now = at("22:%02d" % int(re.search(r'cron: "(\d+) 22,23,0-7', src)[1]), day=27)
            due = at(target)
            while now <= due:
                assert self.goes_at(now, target) == f"28 {target}", (name, now)
                now += timedelta(minutes=7)

    def test_a_late_arrival_still_goes_at_once(self):
        assert self.goes_at(at("09:56"), "07:30") == "28 09:56"

    def test_one_stuck_until_the_afternoon_does_not_wait_for_tomorrow(self):
        assert gate.lead_seconds(at("15:30"), "07:30", "15:00") == 0
        assert self.goes_at(at("15:30"), "07:30") is None

    def test_both_jobs_wait_for_the_same_hour(self):
        for name in JOBS:
            src = workflow(name)
            lead = re.search(r"lead --target (\S+) --until (\S+)", src).groups()
            assert lead == re.search(r"hold --target (\S+) --until (\S+)", src).groups(), name
            assert "needs: wait" in src and gate.LEAD_MINUTES < 355


class TestItWaitsForTheSync:
    def test_a_sync_in_progress_is_busy(self):
        run = {"started_at": at("07:00").isoformat(), "finished_at": None}
        assert gate.sync_running([run], at("07:04"))

    def test_a_finished_one_is_not(self):
        run = {"started_at": at("07:00").isoformat(), "finished_at": at("07:06").isoformat()}
        assert not gate.sync_running([run], at("07:07"))

    def test_one_killed_by_a_restart_does_not_block_for_ever(self):
        run = {"started_at": at("07:00").isoformat(), "finished_at": None}
        assert not gate.sync_running([run], at("07:00") + timedelta(minutes=30))

    def test_every_job_waits_before_they_ask_for_anything(self):
        for name, build in JOBS.items():
            src = workflow(name)
            assert src.index("daily_gate.py hold") < src.index("daily_gate.py quiet") \
                < src.index(f"- name: {build}"), name


class TestItGoesOnce:
    def test_the_marker_is_read_after_the_hold_and_written_after_the_send(self):
        """Read before the hold, two overlapping runs would both see "not sent yet"."""
        for name, build in JOBS.items():
            src = workflow(name)
            assert src.index("daily_gate.py hold") < src.index("cache/restore@v4") \
                < src.index(f"- name: {build}") < src.index("cache/save@v4"), name

    def test_each_marker_written_is_the_one_looked_up(self):
        for name in JOBS:
            src = workflow(name)
            keys = re.findall(r"key: (\S+-sent-\$\{\{ steps\.gate\.outputs\.day \}\})", src)
            assert keys and len(keys) == 2 * len(set(keys)), name

    def test_a_run_for_another_day_does_not_use_up_today(self):
        for name in ("daily_slip.yml", "daily_bets.yml", "free_results.yml"):
            for block in workflow(name).split("- name: Remember")[1:]:
                assert "!inputs.day" in block, name


class TestResultsAreYesterdays:
    def test_results_are_read_and_never_frozen(self):
        """Freezing a day that is over would record a bet after its game was played."""
        with open(os.path.join(ROOT, "tools", "bets_card.mjs"), encoding="utf-8") as f:
            src = f.read()
        assert "day: RESULTS_DAY, days: 1, freeze: false" in src


class TestARefusedMessageIsNotGreen:
    def test_free_results_fails_when_telegram_did_not_take_them(self):
        """The backend answers 200 with sent=false, which used to be a green run."""
        src = workflow("free_results.yml")
        assert 'd.get("bets") and not d.get("note")' in src
        assert src.index('if d.get("sent")') < src.index("sent=true")
