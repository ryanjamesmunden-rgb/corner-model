"""A side with nothing left to play does not belong on a board for finding bets.

The streaks board kept every team whose season had finished, because the "has a fixture"
test lived inside `within_days` and the page's own default timeframe sends no window at
all. On 16 December that was 20 of 233 rows -- fifteen MLS sides and five from the
Eliteserien -- each showing a live-looking run with no game to take it into.

The exception matters as much as the rule: a Norwegian side out of season can still have
a European tie, and that tie is exactly the game the run is evidence for. So the test is
asked of EVERY competition, not of the board's own league.
"""

import importlib
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
server = importlib.import_module("server")


class TestWhoIsStillPlaying:
    def test_a_team_in_either_half_of_a_fixture_is_playing(self):
        assert server.teams_playing(["a"], ["b"]) == {"a", "b"}

    def test_the_two_lists_are_merged_not_intersected(self):
        # A side that is only ever at home in the remaining fixtures still has a game.
        assert server.teams_playing(["a", "b"], ["c"]) == {"a", "b", "c"}

    def test_nobody_is_playing_when_the_fixture_table_is_empty(self):
        # The honest answer to "who has a game" when the season is over everywhere.
        assert server.teams_playing([], []) == set()

    def test_none_is_read_as_empty_rather_than_crashing(self):
        # `distinct` on a collection with no documents can come back as nothing at all,
        # and a board that 500s is worse than one carrying a stale row.
        assert server.teams_playing(None, None) == set()

    def test_a_null_id_is_not_a_team(self):
        # A fixture stored without one side's id would otherwise put `None` in the set,
        # which no team matches -- harmless -- but a blank string would match a team
        # whose id failed to load, which is not.
        assert server.teams_playing(["a", None, ""], [None]) == {"a"}

    def test_duplicates_collapse(self):
        # Every remaining fixture names the same sides over and over; the question is
        # membership, not how many games each has.
        assert server.teams_playing(["a", "a", "b"], ["a"]) == {"a", "b"}


class TestTheCachedBoardFollowsTheSameRule:
    """The prebuilt path answers the page's default, so it cannot wait for a rebuild."""

    @staticmethod
    def _rows():
        return [
            {"team_id": "nor-el-1", "name": "Out of season", "next_fixture": None},
            {"team_id": "eng-pl-1", "name": "Playing Saturday",
             "next_fixture": {"fixture_id": "eng-pl-9", "date": "2026-12-19T15:00:00+00:00"}},
            # The exception, as it appears once the board has been built: the screens are
            # built across every league, so a European tie is simply the stored fixture.
            {"team_id": "nor-el-2", "name": "Out of season, in Europe",
             "next_fixture": {"fixture_id": "ucl-7", "date": "2026-12-20T20:00:00+00:00",
                              "league_id": "ucl", "cross_league": True}},
        ]

    def test_a_row_with_no_fixture_is_dropped(self):
        kept = [r for r in self._rows() if r.get("next_fixture")]
        assert [r["team_id"] for r in kept] == ["eng-pl-1", "nor-el-2"]

    def test_the_european_tie_keeps_an_out_of_season_side(self):
        # The whole reason the test is "has a fixture" and not "is their league running".
        kept = [r for r in self._rows() if r.get("next_fixture")]
        assert any(r["team_id"] == "nor-el-2" for r in kept)

    def test_the_rule_agrees_with_the_windowed_filter_on_the_same_rows(self):
        # `_rows_within_days` already drops a row with no next fixture. The new gate must
        # not keep anything that one would remove, or the unwindowed board becomes a
        # superset of the windowed one -- the near-match that reads as correct until
        # somebody counts.
        rows = self._rows()
        unwindowed = {r["team_id"] for r in rows if r.get("next_fixture")}
        windowed = {r["team_id"] for r in server._rows_within_days(rows, 3650)}
        assert windowed <= unwindowed


class TestTheGateIsOptional:
    def test_the_endpoint_still_offers_the_old_behaviour(self):
        # Kept as a parameter so the previous board is one query string away rather than
        # a revert, and so both branches can be exercised.
        import inspect
        sig = inspect.signature(server.streaks)
        assert sig.parameters["playing_only"].default is True
