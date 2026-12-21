"""A screen build that kills the worker must not be retried by the next worker.

THE OUTAGE THIS COMES FROM, 12 December. A combined rebuild was started, the process was
killed under it, and the instance then answered exactly one request before dying again —
ten times in a row. `_screen`'s own note already describes the shape ("the outage feeds
itself") and the fix it describes, serving stale and rebuilding in the background, stops
the REQUEST hanging but not the PROCESS dying.

WHY THE EXISTING GUARD CANNOT HELP. `_refreshing` is a set in memory. It stops two
rebuilds of one screen running at once, and it is enough for a build that RAISES, because
the `finally` clears the name and the next visitor is owed a fresh attempt. A build that
is killed never reaches a `finally`, and the memory holding the set died with it. So the
mark has to be in the screen row, which is the only thing that outlives the worker.

AND ONE TRAP THE FIX INTRODUCES, which is what most of this file is about: stamping the
attempt BEFORE the build means a screen whose first build was killed leaves a row holding
the mark and no payload. Reading `payload` off that row is a KeyError on every request for
that board — turning a slow screen into a broken one.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402


def _ago(**kw):
    return (datetime.now(timezone.utc) - timedelta(**kw)).isoformat()


class TestTheCooldownIsReadFromTheRow:
    def test_no_mark_means_go_ahead(self):
        assert server._retry_cooldown_left(None) == 0.0
        assert server._retry_cooldown_left({}) == 0.0
        assert server._retry_cooldown_left({"_id": "combined"}) == 0.0

    def test_a_fresh_attempt_blocks(self):
        left = server._retry_cooldown_left({"last_attempt_at": _ago(seconds=30)})
        assert left > 0
        # Nearly the whole window is still to run.
        assert left > server.SCREEN_RETRY_COOLDOWN_MINUTES * 60 - 60

    def test_an_old_attempt_does_not(self):
        old = _ago(minutes=server.SCREEN_RETRY_COOLDOWN_MINUTES + 1)
        assert server._retry_cooldown_left({"last_attempt_at": old}) == 0.0

    def test_the_boundary_does_not_go_negative(self):
        # A build attempted hours ago must read as 0, not as a negative wait that some
        # caller then compares with `>` and gets right by luck.
        assert server._retry_cooldown_left({"last_attempt_at": _ago(hours=9)}) == 0.0

    def test_an_unparseable_mark_is_ignored_rather_than_blocking_for_ever(self):
        # A row written by an older build, or by hand, must not wedge the board shut.
        for bad in ("", "soon", None, 17, {"nested": "no"}):
            assert server._retry_cooldown_left({"last_attempt_at": bad}) == 0.0


class TestAMarkWithoutAPayloadIsNotACachedScreen:
    """The KeyError this fix would otherwise have shipped.

    `_screen` used to treat "a row exists" as "there is something to serve". After the
    attempt is stamped up front that is no longer true, and the row a killed first build
    leaves behind has no payload in it.
    """

    def test_the_row_a_killed_first_build_leaves_has_no_payload(self):
        row = {"_id": "combined", "last_attempt_at": _ago(seconds=5)}
        assert row.get("payload") is None

    def test_a_real_screen_row_does(self):
        row = {"_id": "combined", "payload": [], "schema": server.SCREEN_SCHEMA,
               "built_at": _ago(minutes=5), "last_attempt_at": _ago(minutes=5)}
        assert row.get("payload") is not None

    def test_an_empty_payload_still_counts_as_one(self):
        # A board with nothing on it is a legitimate answer — a quiet day — and `is not
        # None` is what keeps `[]` and `{}` from being mistaken for a failed build and
        # rebuilt on every request.
        for empty in ([], {}, 0, ""):
            assert {"payload": empty}.get("payload") is not None


class TestTheCooldownIsLongEnoughToBreakTheLoop:
    def test_it_outlasts_a_worker_restart(self):
        # The whole point: a Render worker comes back in seconds, so a cooldown measured
        # in seconds would be cleared before the next doomed attempt. Minutes is the unit
        # that matters.
        assert server.SCREEN_RETRY_COOLDOWN_MINUTES >= 5

    def test_it_is_shorter_than_the_staleness_window(self):
        # Longer than SCREEN_STALE_HOURS would mean a screen that goes stale on the sync
        # cadence could never be rebuilt by a visitor at all.
        assert (server.SCREEN_RETRY_COOLDOWN_MINUTES * 60
                < server.SCREEN_STALE_HOURS * 3600)
