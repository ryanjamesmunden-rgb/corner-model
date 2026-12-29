"""The streaks board must not ship ladder rungs the page discards on arrival.

"Streaks isn't loading" on 29 Dec 2026 was not a failure. The endpoint answered 200 with
265 real rows, from its PREBUILT screen, and Cloudflare compressed the reply to 114 KB on
the wire. Time to first byte was 12.1-12.8s across seven measurements — identical with
and without compression, identical on a cache-busted URL — so the cost is the server
building and serialising a 1,221,186-byte document on a 0.1 CPU instance.

436,011 of those bytes (35.7%) were ladder rungs that frontend/src/lib/ladder.js throws
away in `isOwnRung` before `rung()` or `bestRung` sees them:
2,096 discarded of 2,620 shipped. These tests pin that the server now applies the same
rule, and — more importantly — that it keeps every rung the page actually draws.
"""
import inspect
import os
import re
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402

LADDER_JS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "frontend", "src", "lib", "ladder.js")


def _step(**kw):
    s = {"subject": "team", "line": 5, "label": "5+", "market_key": "home_over_4.5",
         "about": "FC Luzern", "prob": 72.8, "fair_odds": 1.37, "book_odds": None,
         "book_name": None, "ev": None}
    s.update(kw)
    return s


def _row(ladder, name="FC Luzern"):
    return {"team_id": "sui-sl-644", "name": name, "line": 5, "hits": 5,
            "projection": {"lambda": 10.4, "prob": 72.8, "ladder": ladder}}


class TestItKeepsWhatThePageDraws:
    def test_the_sides_own_team_rungs_survive(self):
        # The one thing that must never break: StreakFinder renders bestRung(row) off
        # this list, and an empty ladder means the price, fair odds and EV columns go
        # blank on every row.
        row = _row([_step(line=n, label=f"{n}+") for n in (3, 4, 5, 6)])
        out = server._own_rungs_only([row])[0]
        assert len(out["projection"]["ladder"]) == 4
        assert [s["line"] for s in out["projection"]["ladder"]] == [3, 4, 5, 6]

    def test_a_rung_with_no_subject_survives(self):
        # isOwnRung treats absent and null subject as the side's own. A stricter server
        # rule would silently empty the ladder for any builder that omits the field.
        for missing in ({}, {"subject": None}):
            s = _step(**missing) if missing else _step()
            s.pop("subject", None) if not missing else None
            out = server._own_rungs_only([_row([s])])[0]
            assert len(out["projection"]["ladder"]) == 1

    def test_a_rung_with_no_about_survives(self):
        s = _step()
        s.pop("about")
        out = server._own_rungs_only([_row([s])])[0]
        assert len(out["projection"]["ladder"]) == 1

    def test_everything_else_on_the_row_is_untouched(self):
        row = _row([_step()])
        out = server._own_rungs_only([row])[0]
        assert out["name"] == "FC Luzern" and out["hits"] == 5
        assert out["projection"]["lambda"] == 10.4 and out["projection"]["prob"] == 72.8


class TestItDropsWhatThePageDiscards:
    def test_a_match_total_rung_goes(self):
        out = server._own_rungs_only([_row([_step(subject="total", about=None)])])[0]
        assert out["projection"]["ladder"] == []

    def test_the_opponents_rung_goes(self):
        out = server._own_rungs_only([_row([_step(about="FC ST. Gallen")])])[0]
        assert out["projection"]["ladder"] == []

    def test_the_measured_mix(self):
        # The shape of the real board: four own rungs to sixteen that are not.
        ladder = ([_step(line=n) for n in (3, 4, 5, 6)]
                  + [_step(subject="total", about=None, line=n) for n in range(8, 16)]
                  + [_step(about="FC ST. Gallen", line=n) for n in (3, 4, 5, 6, 7, 8, 9, 10)])
        out = server._own_rungs_only([_row(ladder)])[0]
        assert len(ladder) == 20 and len(out["projection"]["ladder"]) == 4


class TestItMatchesTheClientRule:
    def test_the_js_filter_still_reads_subject_and_about(self):
        # If isOwnRung changes, this server-side copy is wrong and the page starts
        # missing rungs it means to draw. Fails loudly rather than drifting.
        js = open(LADDER_JS).read()
        fn = js[js.index("export const isOwnRung"):]
        fn = fn[:fn.index("export const ladderOf")]
        assert 'subject !== "team"' in fn, "isOwnRung's subject rule changed"
        assert re.search(r"about\s*&&\s*name\s*&&\s*about\s*!==\s*name", fn), \
            "isOwnRung's about rule changed"

    def test_ladder_of_still_applies_it_before_anything_reads_a_rung(self):
        js = open(LADDER_JS).read()
        fn = js[js.index("export const ladderOf"):js.index("export const bestRung")]
        assert ".filter((s) => isOwnRung(s, row))" in fn
        assert fn.index("isOwnRung") < fn.index("rung(s, row)")


class TestItSurvivesOddRows:
    def test_no_projection(self):
        assert server._own_rungs_only([{"name": "X"}]) == [{"name": "X"}]

    def test_no_ladder(self):
        r = {"name": "X", "projection": {"prob": 50.0}}
        assert server._own_rungs_only([r]) == [r]

    def test_projection_is_not_a_dict(self):
        r = {"name": "X", "projection": None}
        assert server._own_rungs_only([r]) == [r]

    def test_none_and_empty(self):
        assert server._own_rungs_only(None) == []
        assert server._own_rungs_only([]) == []

    def test_the_input_rows_are_not_mutated(self):
        # The cached path hands rows straight out of the screen document; mutating them
        # would trim an in-process cache that another caller may read in full.
        row = _row([_step(), _step(subject="total", about=None)])
        server._own_rungs_only([row])
        assert len(row["projection"]["ladder"]) == 2

    def test_running_it_twice_changes_nothing(self):
        row = _row([_step(), _step(about="Other")])
        once = server._own_rungs_only([row])
        assert server._own_rungs_only(once) == once


class TestBothPathsTrim:
    def test_the_endpoint_trims_on_the_cached_path_and_the_walk(self):
        src = inspect.getsource(server.streaks)
        assert src.count("_own_rungs_only(") == 2, (
            "both returns must trim — the cached one for readers, the walk because "
            "_screen_streaks_for calls it to BUILD the screen the cached path serves")

    def test_the_screen_builder_goes_through_the_endpoint(self):
        assert "streaks(" in inspect.getsource(server._screen_streaks_for)

    def test_the_fixture_ladder_builder_is_not_trimmed(self):
        # The fixture page needs the totals and the opponent's rungs; they are most of
        # what that page is for. Only the streaks board discards them.
        assert "_own_rungs_only" not in inspect.getsource(server.fixture_detail)


class TestALeagueIsAFilterNotARebuild:
    """`?league_id=eng-pl` left the prebuilt screens entirely and walked the database.

    Measured 29 Dec 2026: 26.4 SECONDS for a 3 KB result, against 8.0s for the whole
    265-row board that result is a subset of. Every row is one team's own run from that
    team's own matches, so narrowing which teams are scanned cannot change a row it
    keeps — which is the same argument already accepted for `within_days`.
    """

    def test_a_known_league_now_reaches_the_cache(self):
        src = inspect.getsource(server.streaks)
        assert "_league_subset" in src
        # The screen-name clause must admit it, or the filter below never runs.
        clause = src[src.index("_screen_name = ("):src.index("else None)")]
        assert "_league_subset" in clause

    def test_it_filters_on_the_same_field_the_walk_queries(self):
        # The walk builds `{"league_id": league_id}`; if the cached branch matched on
        # anything else the two paths could return different teams for one request.
        src = inspect.getsource(server.streaks)
        assert 'r.get("league_id") == league_id' in src
        assert '{"league_id": league_id}' in src

    def test_an_unknown_league_still_walks(self):
        # A cup id is NOT a subset of this board: those fixtures sit under the clubs'
        # league ids, so the cached board holds no row whose league_id is "ucl" and
        # filtering it would answer an empty list instead of walking.
        src = inspect.getsource(server.streaks)
        assert "league_id in LEAGUE_META" in src, (
            "the subset must be restricted to real leagues, or a cup filter silently "
            "returns nothing instead of taking the slow path that can answer it")

    def test_every_added_league_qualifies_as_a_subset(self):
        # The three added on 29 December, so a reader filtering to one of them gets the
        # cached board rather than a 26-second walk.
        import leagues_meta
        for key in ("ger-l3", "bel-cpl", "pol-ek"):
            assert key in leagues_meta.LEAGUE_META
