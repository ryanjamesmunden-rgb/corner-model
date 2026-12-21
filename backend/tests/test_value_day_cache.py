"""The cached value board refiled to one day — exercised, not grepped.

WHY A BEHAVIOURAL TEST AND NOT ANOTHER SOURCE CHECK. The rest of the value board's
coverage reads server.py as text, because the endpoint needs a database. `_value_board_for
_day` needs nothing but rows, so it can be called — and every bug worth catching here is a
behavioural one: an order that leaves the day's rows below a block of other days', a
mutation of the shared payload, a day served that the cache never reached.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server as s  # noqa: E402


def row(fid, date, status="ok", ev=10.0, cred="strong"):
    return {"fixture_id": fid, "date": date, "status": status, "priced_at": None,
            "best": {"ev": ev, "credibility": cred} if status in ("ok", "below_floor") else None}


SAT = "2026-12-19"
SUN = "2026-12-20"


class TestItAnswersTheDayAsked:
    def test_the_days_own_rows_keep_their_status(self):
        out = s._value_board_for_day(
            [row("a", f"{SAT}T15:00:00+00:00"), row("b", f"{SUN}T15:00:00+00:00")], SAT)
        assert [(r["fixture_id"], r["status"]) for r in out][0] == ("a", "ok")

    def test_the_other_days_are_restamped_not_dropped(self):
        out = s._value_board_for_day(
            [row("a", f"{SAT}T15:00:00+00:00"), row("b", f"{SUN}T15:00:00+00:00")], SAT)
        assert len(out) == 2
        assert {r["fixture_id"]: r["status"] for r in out}["b"] == "outside_window"

    def test_the_days_rows_come_first(self):
        """THE WHOLE POINT OF RE-SORTING. The page asks for 40 rows; restamping without
        reordering leaves Saturday's games behind every other day's, and the slice then
        returns a board with none of the asked-for day on it."""
        rows = [row(f"other{i}", f"{SUN}T15:00:00+00:00") for i in range(50)]
        rows.append(row("mine", f"{SAT}T15:00:00+00:00"))
        out = s._value_board_for_day(rows, SAT)
        assert out[0]["fixture_id"] == "mine"

    def test_a_late_kick_off_is_filed_by_london_day(self):
        """A 23:30Z Saturday game is 23:30 Saturday in London in December, but the same
        fixture in summer is Sunday — local_day decides, not the timestamp's first ten
        characters."""
        out = s._value_board_for_day([row("late", f"{SAT}T23:30:00+00:00")], SAT)
        assert out[0]["status"] == "ok"

    def test_it_notes_every_row(self):
        out = s._value_board_for_day(
            [row("a", f"{SAT}T15:00:00+00:00"), row("b", f"{SUN}T15:00:00+00:00")], SAT)
        assert all("note" in r for r in out)
        assert {r["fixture_id"]: r["note"] for r in out}["b"] == \
            s.VALUE_STATUS_NOTE["outside_window"]


class TestItRefusesWhatItCannotAnswer:
    def test_a_day_the_cache_did_not_model_falls_through(self):
        """The board models in kick-off order to VALUE_MODEL_CAP, so a day near the far
        end of the window can be all not_modelled. Answering "what are Saturday's prices"
        with "this board goes as far as the next 60 kick-offs" on every row is worse than
        the minute the live path takes to answer properly."""
        assert s._value_board_for_day(
            [row("a", f"{SAT}T15:00:00+00:00", status="not_modelled")], SAT) is None

    def test_one_unmodelled_row_is_enough_to_refuse(self):
        # A PARTIAL DAY IS THE DANGEROUS CASE, not the empty one: it looks complete.
        assert s._value_board_for_day(
            [row("a", f"{SAT}T15:00:00+00:00"),
             row("b", f"{SAT}T17:00:00+00:00", status="not_modelled")], SAT) is None

    def test_a_day_with_no_rows_falls_through(self):
        """"The cache holds nothing for that day" and "you priced nothing on it" are
        different answers, and only the live path can tell them apart."""
        assert s._value_board_for_day([row("b", f"{SUN}T15:00:00+00:00")], SAT) is None

    def test_an_empty_cache_falls_through(self):
        assert s._value_board_for_day([], SAT) is None

    def test_a_row_with_no_date_never_matches(self):
        # Orphans carry date=None. They cannot be filed under a day, and a board of
        # nothing but orphans must not read as that day's answer.
        assert s._value_board_for_day([row("orphan", None, status="no_fixture")], SAT) is None


class TestItLeavesTheCachedPayloadAlone:
    def test_the_shared_rows_are_not_mutated(self):
        """THE CACHED PAYLOAD IS SHARED BETWEEN REQUESTS. Restamping in place would leave
        one reader's day filter stamped on the next reader's whole board — and the next
        reader would see a correct-looking board with the wrong day marked out."""
        cached = [row("a", f"{SAT}T15:00:00+00:00"), row("b", f"{SUN}T15:00:00+00:00")]
        before = [dict(r) for r in cached]
        s._value_board_for_day(cached, SAT)
        assert [{k: v for k, v in r.items()} for r in cached] == before

    def test_two_days_in_a_row_each_answer_their_own(self):
        cached = [row("a", f"{SAT}T15:00:00+00:00"), row("b", f"{SUN}T15:00:00+00:00")]
        sat = s._value_board_for_day(cached, SAT)
        sun = s._value_board_for_day(cached, SUN)
        assert sat[0]["fixture_id"] == "a" and sat[0]["status"] == "ok"
        assert sun[0]["fixture_id"] == "b" and sun[0]["status"] == "ok"


class TestADayNeverBlocksOnABuild:
    """`_screen` blocks when a screen has never been built, and this screen's build is the
    whole 30-day board. Answering "what is on today" by first building thirty days is
    slower than the live path, which models only that day's fixtures — so the day path
    checks before it asks."""

    def test_the_gate_checks_before_it_asks(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "server.py")).read()
        body = src[src.index('@api_router.get("/value-board")'):]
        body = body[:body.index("@api_router.", 10)]
        i_check = body.index("_screen_exists(VALUE_SCREEN)")
        i_ask = body.index("await _screen(VALUE_SCREEN)")
        assert i_check < i_ask
        assert "_day_hit = False" in body

    def test_the_first_paint_still_blocks(self):
        """There the build and the answer are the same work, so blocking costs nothing and
        leaves the cache populated for everyone after."""
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "server.py")).read()
        body = src[src.index('@api_router.get("/value-board")'):]
        body = body[:body.index("@api_router.", 10)]
        guard = body[body.index("_screen_exists"):body.index("_day_hit = False")]
        assert "_exact" not in guard


class TestAStampedRowIsNotAPayload:
    """_build_screen stamps last_attempt_at BEFORE it builds, so a screen whose first
    build was killed leaves a row with the mark and nothing else. Reading that as "built"
    sends a day request into the very block it is trying to avoid."""

    async def _exists(self, doc):
        class Col:
            async def find_one(self, q=None, proj=None):
                return doc
        class DB:
            screens = Col()
        old, s.db = s.db, DB()
        try:
            return await s._screen_exists("value_board")
        finally:
            s.db = old

    def test_a_finished_build_counts(self):
        import asyncio
        assert asyncio.run(self._exists({"_id": "v", "built_at": "2026-12-19T10:00:00+00:00"}))

    def test_a_killed_build_does_not(self):
        import asyncio
        assert not asyncio.run(self._exists({"_id": "v", "last_attempt_at": "2026-12-19T10:00:00+00:00"}))

    def test_no_row_at_all_does_not(self):
        import asyncio
        assert not asyncio.run(self._exists(None))
