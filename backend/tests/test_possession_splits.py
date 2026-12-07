"""Unit tests for the possession-by-opponent-strength split: points from stored scores,
tercile banding inside a league, the coverage floor, and the two honest refusals (an
unrated opponent, a bucket too thin to average). Pure functions — no API, no database."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from possession_splits import (  # noqa: E402
    MIN_BUCKET_GAMES, MIN_LEAGUE_TEAMS, MIN_PPG_GAMES, MIDDLE, STRONG, WEAK,
    name_key, possession_splits, shape_label, strength_index, team_ppg,
)


def match(opponent="Someone", home=True, poss=50, cf=5, ca=5, gf=1, ga=1):
    return {"opponent": opponent, "home": home, "possession_for": poss,
            "possession_against": None if poss is None else 100 - poss,
            "corners_for": cf, "corners_against": ca, "goals_for": gf, "goals_against": ga}


def team(name, ppg_games, league_id="eng-pl", **kw):
    """A team whose record produces a known points-per-game."""
    return {"name": name, "league_id": league_id, "team_id": name.lower(),
            "real_matches": ppg_games, **kw}


def wins(n):
    return [match(gf=2, ga=0) for _ in range(n)]


def draws(n):
    return [match(gf=1, ga=1) for _ in range(n)]


def losses(n):
    return [match(gf=0, ga=2) for _ in range(n)]


# --- points per game ---
def test_points_come_from_the_stored_scores():
    ppg, n = team_ppg(wins(2) + draws(1) + losses(1))
    assert n == 4
    assert ppg == pytest.approx(7 / 4)


def test_a_match_missing_a_score_is_dropped_not_read_as_a_draw():
    """Reading a missing score as 0-0 would hand out a point that was never won."""
    pool = wins(2) + [{"opponent": "X", "goals_for": None, "goals_against": None}]
    ppg, n = team_ppg(pool)
    assert n == 2 and ppg == 3.0


def test_no_usable_games_is_none_not_zero():
    assert team_ppg([]) == (None, 0)
    assert team_ppg([{"goals_for": None, "goals_against": 1}]) == (None, 0)


# --- banding ---
def _league(n, league_id="eng-pl"):
    """n teams, strictly descending strength: team0 best, team(n-1) worst."""
    out = []
    for i in range(n):
        w = n - i
        out.append(team(f"Team{i}", wins(w) + losses(n - w) + draws(MIN_PPG_GAMES),
                        league_id=league_id))
    return out


def test_bands_are_terciles_of_the_league():
    idx = strength_index(_league(9))
    bands = [idx[f"team{i}"]["band"] for i in range(9)]
    assert bands == [STRONG] * 3 + [MIDDLE] * 3 + [WEAK] * 3


@pytest.mark.parametrize("n", range(MIN_LEAGUE_TEAMS, 25))
def test_every_league_size_bands_every_team_and_never_overlaps(n):
    """The tercile cut is a float, so each size is its own chance to put one team in two
    bands or in none."""
    idx = strength_index(_league(n))
    bands = [idx[f"team{i}"]["band"] for i in range(n)]
    assert len(bands) == n
    assert set(bands) <= {STRONG, MIDDLE, WEAK}
    # strongest is always strong, weakest always weak, and the order never inverts
    assert bands[0] == STRONG and bands[-1] == WEAK
    order = {STRONG: 0, MIDDLE: 1, WEAK: 2}
    assert [order[b] for b in bands] == sorted(order[b] for b in bands)


def test_a_team_with_too_few_games_is_left_out_entirely():
    short = team("Thin", wins(MIN_PPG_GAMES - 1))
    idx = strength_index(_league(MIN_LEAGUE_TEAMS) + [short])
    assert "thin" not in idx


def test_a_league_too_small_for_thirds_is_skipped():
    idx = strength_index(_league(MIN_LEAGUE_TEAMS - 1, league_id="tiny"))
    assert idx == {}


def test_leagues_are_ranked_separately():
    idx = strength_index(_league(MIN_LEAGUE_TEAMS, "a") + _league(MIN_LEAGUE_TEAMS, "b"))
    assert idx["team0"]["of"] == MIN_LEAGUE_TEAMS
    # same names in two leagues collide on the name key — the fuller record wins, and the
    # point of the assertion is that banding never mixes the two tables together
    assert all(r["of"] == MIN_LEAGUE_TEAMS for r in idx.values())


def test_a_duplicate_name_keeps_the_fuller_record():
    full = team("Rangers", wins(10))
    stub = team("Rangers", wins(MIN_PPG_GAMES))
    idx = strength_index(_league(MIN_LEAGUE_TEAMS) + [stub, full])
    assert idx["rangers"]["games"] == 10


def test_name_key_normalises_case_and_space_only():
    assert name_key("  West Ham  ") == name_key("west ham") == "west ham"
    # and nothing more: a near-miss must fail rather than be attributed to another club
    assert name_key("West Ham United") != name_key("West Ham")


# --- the split ---
def _idx(strong="Strong", weak="Weak"):
    """A minimal index: one strong opponent, one weak, nothing else rated."""
    return {name_key(strong): {"band": STRONG, "ppg": 2.5, "games": 10,
                               "rank": 1, "of": 9, "league_id": "eng-pl"},
            name_key(weak): {"band": WEAK, "ppg": 0.4, "games": 10,
                             "rank": 9, "of": 9, "league_id": "eng-pl"}}


def test_splits_possession_by_the_opponents_band():
    games = ([match("Strong", poss=38, cf=4) for _ in range(MIN_BUCKET_GAMES)]
             + [match("Weak", poss=62, cf=8) for _ in range(MIN_BUCKET_GAMES)])
    out = possession_splits(games, _idx())
    assert out[STRONG]["possession"] == 38.0
    assert out[WEAK]["possession"] == 62.0
    assert out[STRONG]["corners_for"] == 4.0 and out[WEAK]["corners_for"] == 8.0
    assert out["delta"] == -24.0


def test_an_unrated_opponent_is_counted_not_guessed():
    """A thin index must show up as a large unrated count, not as quietly smaller buckets."""
    games = [match("Nobody", poss=55) for _ in range(6)]
    out = possession_splits(games, _idx())
    assert out["unrated"] == 6
    assert out[STRONG]["games"] == 0 and out[WEAK]["games"] == 0
    assert out["delta"] is None and out["shape"] == "unknown"


def test_a_bucket_under_the_floor_reports_its_count_but_no_average():
    games = [match("Strong", poss=30) for _ in range(MIN_BUCKET_GAMES - 1)]
    out = possession_splits(games, _idx())
    assert out[STRONG]["games"] == MIN_BUCKET_GAMES - 1
    assert out[STRONG]["enough"] is False
    assert out[STRONG]["possession"] is None
    # corners are still averaged: they are covered on every fixture, possession is not
    assert out[STRONG]["corners_for"] == 5.0


def test_coverage_is_counted_separately_from_games():
    """Twelve games with possession on three is not a twelve-game average, and the panel
    has to be able to say so."""
    games = ([match("Strong", poss=None) for _ in range(8)]
             + [match("Strong", poss=40) for _ in range(MIN_BUCKET_GAMES)])
    out = possession_splits(games, _idx())
    assert out[STRONG]["games"] == 8 + MIN_BUCKET_GAMES
    assert out[STRONG]["covered"] == MIN_BUCKET_GAMES
    assert out[STRONG]["possession"] == 40.0


def test_venue_split_narrows_the_pool():
    games = ([match("Strong", home=True, poss=40) for _ in range(MIN_BUCKET_GAMES)]
             + [match("Strong", home=False, poss=20) for _ in range(MIN_BUCKET_GAMES)])
    assert possession_splits(games, _idx(), "home")[STRONG]["possession"] == 40.0
    assert possession_splits(games, _idx(), "away")[STRONG]["possession"] == 20.0
    assert possession_splits(games, _idx(), "overall")[STRONG]["possession"] == 30.0


# --- labels ---
@pytest.mark.parametrize("delta,expected", [
    (None, "unknown"), (2.0, "holds_the_ball"), (-14.0, "holds_the_ball"),
    (-14.1, "normal"), (-23.9, "normal"), (-24.0, "cedes_the_ball"), (-40.0, "cedes_the_ball"),
])
def test_shape_label(delta, expected):
    assert shape_label(delta) == expected


def test_the_counter_attacking_side_is_the_one_this_exists_to_find():
    """The whole point: two sides on the same corner average, told apart. Both win 6.0
    against weak teams; one keeps that going against strong teams while the other's
    possession collapses."""
    dominant = ([match("Weak", poss=61, cf=6) for _ in range(MIN_BUCKET_GAMES)]
                + [match("Strong", poss=55, cf=6) for _ in range(MIN_BUCKET_GAMES)])
    counter = ([match("Weak", poss=58, cf=6) for _ in range(MIN_BUCKET_GAMES)]
               + [match("Strong", poss=29, cf=6) for _ in range(MIN_BUCKET_GAMES)])
    a, b = possession_splits(dominant, _idx()), possession_splits(counter, _idx())
    assert a[STRONG]["corners_for"] == b[STRONG]["corners_for"] == 6.0
    assert a["shape"] == "holds_the_ball"
    assert b["shape"] == "cedes_the_ball"
