"""A fixture page should say at the top what the boards already know about the game.

Reported: the page is long, and a reader meets eight sections before finding out this
game is second on the projected-corners board. The boards are prebuilt, so a placement
is a lookup -- and that is the point. A badge that recomputed the rank could disagree
with the board it sends the reader to, which destroys the only thing the badge is worth.
"""

import importlib
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

placements = importlib.import_module("placements")
server = importlib.import_module("server")


def team_row(fid):
    """A streaks/perfect-games shaped row, which names its fixture under next_fixture."""
    return {"team_id": "t-" + str(fid), "next_fixture": {"fixture_id": fid}}


class TestReadingAFixtureOutOfARow:
    def test_a_fixture_shaped_row_names_it_directly(self):
        assert placements._fixture_id({"fixture_id": "eng-pl-1"}) == "eng-pl-1"

    def test_a_team_shaped_row_names_it_under_its_next_fixture(self):
        assert placements._fixture_id(team_row("eng-pl-1")) == "eng-pl-1"

    def test_a_row_with_neither_is_skipped_rather_than_guessed_at(self):
        assert placements._fixture_id({"team_id": "t1"}) is None
        assert placements._fixture_id({"next_fixture": None}) is None
        assert placements._fixture_id({}) is None
        assert placements._fixture_id(None) is None

    def test_an_id_is_compared_as_text(self):
        # Board rows and URL params disagree about type often enough that a numeric id
        # would silently never match.
        assert placements._fixture_id({"fixture_id": 77}) == "77"


class TestRankingOneBoard:
    def test_the_rank_is_the_position_on_the_board(self):
        rows = [team_row("a"), team_row("b"), team_row("c")]
        out = placements.rank_board(rows, "streak", "streaks", "/streaks")
        assert out["a"]["rank"] == 1 and out["c"]["rank"] == 3

    def test_the_board_order_is_not_second_guessed(self):
        # The rank promised is the position the reader will find when they open the
        # board, so re-sorting here by any field of our own would produce a number that
        # is right about the data and wrong about the page.
        rows = [{"fixture_id": "a", "ev": 1.0}, {"fixture_id": "b", "ev": 99.0}]
        out = placements.rank_board(rows, "projected", "projected corners", "/scanner")
        assert out["a"]["rank"] == 1, "the board's own order is the only quotable one"

    def test_of_counts_the_whole_board_not_the_truncated_top(self):
        # "3rd of 41" is a claim about a field of 41. "3rd of 20" overstates it.
        rows = [team_row(str(i)) for i in range(41)]
        out = placements.rank_board(rows, "streak", "streaks", "/streaks")
        assert out["0"]["of"] == 41

    def test_nothing_past_the_top_gets_a_badge(self):
        rows = [team_row(str(i)) for i in range(41)]
        out = placements.rank_board(rows, "streak", "streaks", "/streaks")
        assert "19" in out and "20" not in out, "a chip on every fixture is a chip on none"

    def test_both_sides_of_one_game_produce_one_placement(self):
        # A board is a list of TEAMS, so a fixture can appear twice. Two chips saying the
        # same thing is noise; the better placement is the one worth saying.
        rows = [team_row("x"), team_row("y"), team_row("x")]
        out = placements.rank_board(rows, "streak", "streaks", "/streaks")
        assert out["x"]["rank"] == 1

    def test_the_first_ten_are_marked_strong_and_the_rest_are_not(self):
        rows = [team_row(str(i)) for i in range(20)]
        out = placements.rank_board(rows, "streak", "streaks", "/streaks")
        assert out["9"]["strong"] is True
        assert out["10"]["strong"] is False

    def test_an_empty_or_broken_board_produces_nothing_rather_than_raising(self):
        assert placements.rank_board(None, "b", "l", "/h") == {}
        assert placements.rank_board(["not a row", 7], "b", "l", "/h") == {}


class TestDayGroupedBoards:
    def test_the_days_are_concatenated_in_the_order_shown(self):
        board = {"days": [{"day": "2026-12-16", "fixtures": [{"fixture_id": "a"}]},
                          {"day": "2026-12-17", "fixtures": [{"fixture_id": "b"}]}]}
        assert [r["fixture_id"] for r in placements.flatten_days(board)] == ["a", "b"]

    def test_a_flat_board_is_left_alone(self):
        rows = [{"fixture_id": "a"}]
        assert placements.flatten_days(rows) == rows

    def test_a_board_shaped_like_neither_is_empty_not_an_error(self):
        assert placements.flatten_days(None) == []
        assert placements.flatten_days({"rows": [{"fixture_id": "a"}]}) == []


class TestEverythingOneFixtureHolds:
    @staticmethod
    def _boards():
        return [
            {"board": "streak", "label": "streaks", "href": "/streaks",
             "rows": [team_row("other"), team_row("ours")]},
            {"board": "projected", "label": "projected corners", "href": "/scanner",
             "rows": {"days": [{"fixtures": [{"fixture_id": "ours"}]}]}},
        ]

    def test_the_best_placement_leads(self):
        got = placements.placements_for("ours", self._boards())
        assert [p["board"] for p in got] == ["projected", "streak"]
        assert got[0]["rank"] == 1 and got[1]["rank"] == 2

    def test_a_fixture_on_no_board_gets_an_empty_list(self):
        # The normal answer for most games, and not an error.
        assert placements.placements_for("nowhere", self._boards()) == []

    def test_no_fixture_id_is_an_empty_list(self):
        assert placements.placements_for("", self._boards()) == []
        assert placements.placements_for(None, self._boards()) == []

    def test_ties_break_on_the_board_name_so_the_order_is_stable(self):
        boards = [{"board": "zeta", "label": "z", "href": "/z", "rows": [team_row("x")]},
                  {"board": "alpha", "label": "a", "href": "/a", "rows": [team_row("x")]}]
        assert [p["board"] for p in placements.placements_for("x", boards)] == ["alpha", "zeta"]


class TestTheBoardsItReads:
    def test_every_href_is_a_route_the_site_actually_has(self):
        # A badge linking to a page that does not exist makes the feature look broken.
        # These are the routes declared in frontend/src/App.js.
        routes = {"/", "/account", "/bets", "/calendar", "/combined", "/dashboard",
                  "/evidence", "/faq", "/form", "/join", "/my-teams", "/projections",
                  "/quick-scan", "/results", "/review", "/saved", "/scanner",
                  "/streaks", "/verified", "/week-card"}
        for spec in server.PLACEMENT_BOARDS:
            assert spec["href"] in routes, f"{spec['board']} links to {spec['href']}"

    def test_every_board_names_a_screen_that_is_prebuilt(self):
        # Reading a screen that nothing builds would block the first caller on a full
        # board build, which is the outage shape `_screen` exists to avoid.
        for spec in server.PLACEMENT_BOARDS:
            assert spec["screen"] in server.SCREENS, spec["screen"]


class TestTheIndexItBuilds:
    """The wiring: screen names, day-flattening, merging and the memo.

    `_screen` is replaced so this never touches a database and never triggers a build.
    """

    @staticmethod
    def _run(coro):
        import asyncio
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    @staticmethod
    def _fake_screens(monkeypatch, payloads):
        async def fake(name):
            if name not in payloads:
                raise KeyError(name)
            return payloads[name]
        monkeypatch.setattr(server, "_screen", fake)
        monkeypatch.setattr(server, "_placement_cache", (0.0, {}))

    def test_a_fixture_is_found_across_boards_of_different_shapes(self, monkeypatch):
        self._fake_screens(monkeypatch, {
            "fixture_board": {"days": [{"fixtures": [{"fixture_id": "f9"},
                                                     {"fixture_id": "ours"}]}]},
            "perfect_7d_4of5": [team_row("ours")],
            "streaks_overall": [team_row("x"), team_row("y"), team_row("ours")],
            "mismatches": [],
        })
        got = self._run(server._placement_index())["ours"]
        assert [(p["board"], p["rank"]) for p in got] == [
            ("perfect", 1), ("projected", 2), ("streak", 3)]

    def test_a_missing_board_is_skipped_rather_than_failing_the_lot(self, monkeypatch):
        # A screen that has never been built must not cost the reader the other three.
        self._fake_screens(monkeypatch, {"streaks_overall": [team_row("ours")]})
        assert [p["board"] for p in self._run(server._placement_index())["ours"]] == ["streak"]

    def test_the_index_is_memoised_rather_than_rebuilt_per_fixture(self, monkeypatch):
        calls = []

        async def fake(name):
            calls.append(name)
            return [team_row("ours")] if name == "streaks_overall" else []
        monkeypatch.setattr(server, "_screen", fake)
        monkeypatch.setattr(server, "_placement_cache", (0.0, {}))
        self._run(server._placement_index())
        first = len(calls)
        self._run(server._placement_index())
        assert len(calls) == first, "the boards were read again for the second fixture"

    def test_the_endpoint_answers_an_unplaced_fixture_with_an_empty_list(self, monkeypatch):
        self._fake_screens(monkeypatch, {"streaks_overall": [team_row("ours")]})
        got = self._run(server.fixture_placements("nowhere", user={}))
        assert got == {"placements": []}

    def test_the_endpoint_never_raises_at_the_reader(self, monkeypatch):
        # A badge strip must not be able to take a fixture page down.
        async def boom(name):
            raise RuntimeError("storage down")
        monkeypatch.setattr(server, "_screen", boom)
        monkeypatch.setattr(server, "_placement_cache", (0.0, {}))
        assert self._run(server.fixture_placements("ours", user={})) == {"placements": []}
