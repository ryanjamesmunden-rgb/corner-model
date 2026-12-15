"""The goal-events projection writes to the array the fixture page actually reads.

WHY THIS FILE EXISTS. backfill_goal_events ran for the first time on 15 December. It
reported "filled 60/383 fixtures ... projected goal detail onto 120 matches across 46
teams", exit 0, no errors — and the fixture page still showed `first_goal_min` on 0 of
40 games.

The script was written when `real_matches` was a team's only history. The forty-game
`history_matches` came later, and server.py's `recent()` reads it FIRST:

    rms = team.get("history_matches") or team.get("real_matches") or []

So every synced team — which carries both — got the detail written to the array nobody
on that page reads. Nothing failed. The counters were honest about what they had done
and useless as a check that it had landed.

That is the whole class of bug these tests guard: a projection that succeeds loudly
into the wrong field.
"""
import os
import sys

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
# backfill_goal_events imports sync_real, which reads the provider key at import
# time. Nothing here makes an API call; this only lets the module load.
os.environ.setdefault("API_FOOTBALL_KEY", "test-key-not-used")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backfill_goal_events as bge  # noqa: E402

AID = 4242
DAY = "2026-12-01"


def cached_fixture(home_id=AID, away_id=999):
    """One fixture_stats document as the fetch half leaves it."""
    return {
        "_id": "f1", "date": f"{DAY}T15:00:00+00:00",
        "home_id": home_id, "away_id": away_id,
        "events_at": "2026-12-15T09:45:00+00:00",
        "cards_at": "2026-12-15T09:45:00+00:00",
        # The shape parse_goal_events produces: a `side`, a `kind`, and a minute.
        "goal_events": [{"minute": 23, "extra": 0, "side": "home", "player": "P",
                         "assist": None, "kind": "Normal Goal", "own_goal": False}],
        "home_goal_minutes": {"leading": 67, "level": 23, "trailing": 0},
        "away_goal_minutes": {"leading": 0, "level": 23, "trailing": 67},
        "home_first_goal_min": 23, "away_first_goal_min": None,
        "first_scorer_side": "home",
        "home_reds": 0, "away_reds": 1,
        "home_yellows": 2, "away_yellows": 3,
        "home_first_red_min": None, "away_first_red_min": 71,
    }


def match(date=DAY):
    return {"date": f"{date}T15:00:00+00:00", "home": True,
            "corners_for": 6, "corners_against": 3}


class FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def __aiter__(self):
        async def gen():
            for d in self._docs:
                yield d
        return gen()


class FakeCollection:
    def __init__(self, docs):
        self.docs = docs
        self.updates = []

    def find(self, _query=None, _projection=None):
        return FakeCursor(self.docs)

    async def update_one(self, flt, update):
        self.updates.append((flt, update))


class FakeDB:
    def __init__(self, fixtures, teams):
        self.fixture_stats = FakeCollection(fixtures)
        self.teams = FakeCollection(teams)


@pytest.fixture
def db(monkeypatch):
    def build(teams):
        d = FakeDB([cached_fixture()], teams)
        monkeypatch.setattr(bge, "db", d)
        return d
    return build


def run(coro):
    import asyncio
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


def written(fake):
    """{field: matches} from the single $set the projection issued."""
    assert len(fake.teams.updates) == 1, fake.teams.updates
    return fake.teams.updates[0][1]["$set"]


class TestItReachesThePageSArray:
    """server.py:7605 reads `history_matches` first. A write that misses it is invisible
    on the fixture page however many matches the counter claims."""

    def test_a_team_with_both_arrays_gets_history_matches_filled(self, db):
        fake = db([{"_id": "t1", "api_team_id": AID,
                    "history_matches": [match()], "real_matches": [match()]}])
        run(bge.project_onto_teams())
        got = written(fake)
        assert "history_matches" in got, (
            "the forty-game array the fixture page reads was not written — this is the "
            "exact failure of the 15 December run")
        assert got["history_matches"][0]["first_goal_min"] == 23

    def test_and_real_matches_too(self, db):
        # Verified, the value board and the harnesses read real_matches. Filling only
        # the page's array would move the bug rather than fix it.
        fake = db([{"_id": "t1", "api_team_id": AID,
                    "history_matches": [match()], "real_matches": [match()]}])
        run(bge.project_onto_teams())
        got = written(fake)
        assert got["real_matches"][0]["first_goal_min"] == 23

    def test_a_team_with_only_real_matches_still_works(self, db):
        fake = db([{"_id": "t1", "api_team_id": AID, "real_matches": [match()]}])
        run(bge.project_onto_teams())
        got = written(fake)
        assert "real_matches" in got
        assert "history_matches" not in got, "an absent array must not be created empty"


class TestWhatLands:
    def test_the_card_detail_rides_along(self, db):
        fake = db([{"_id": "t1", "api_team_id": 999, "real_matches": [match()]}])
        run(bge.project_onto_teams())
        row = written(fake)["real_matches"][0]
        # The team here is the AWAY side (api_team_id 999), which took the sending-off
        # on 71 — so it is their own red, and the home side's is the one against.
        assert row["first_red_min_for"] == 71
        assert row["first_red_min_against"] is None
        assert row["red_cards_for"] == 1 and row["red_cards_against"] == 0

    def test_a_fixture_never_fetched_for_cards_projects_no_zeros(self, db):
        # A zero red count on an unfetched fixture reads as a clean match rather than a
        # gap, and quietly dilutes every rate computed from it.
        stale = cached_fixture()
        del stale["cards_at"]
        fake = FakeDB([stale], [{"_id": "t1", "api_team_id": AID,
                                 "real_matches": [match()]}])
        bge.db = fake
        run(bge.project_onto_teams())
        row = written(fake)["real_matches"][0]
        assert "red_cards_for" not in row and "first_red_min_for" not in row
        # The GOAL detail still lands: only the card half is withheld. This team is the
        # HOME side, which scored on 23, so it is their own first goal.
        assert row["first_goal_min"] == 23

    def test_a_match_on_another_day_is_left_alone(self, db):
        fake = db([{"_id": "t1", "api_team_id": AID,
                    "real_matches": [match("2026-11-02")]}])
        run(bge.project_onto_teams())
        assert not fake.teams.updates, "a team with no matching day must not be written"

    def test_a_team_with_no_provider_id_is_skipped(self, db):
        fake = db([{"_id": "t1", "api_team_id": None, "real_matches": [match()]}])
        run(bge.project_onto_teams())
        assert not fake.teams.updates


class TestTheCount:
    def test_both_arrays_are_counted(self, db):
        # Two arrays, one match each, one fixture: the counter says 2. Worth pinning so
        # the number in the run log means matches written and not fixtures matched.
        db([{"_id": "t1", "api_team_id": AID,
             "history_matches": [match()], "real_matches": [match()]}])
        out = run(bge.project_onto_teams())
        assert out == {"teams": 1, "matches": 2}
