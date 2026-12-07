"""Unit tests for formation parsing and the formation split.

The parser is strict on purpose — a formation string is printed as a fact about how a
side set up, next to a corner average — so most of these guard a refusal. The split's
tests guard the denominators, because a four-game bucket beside a twelve-game one is the
specific way this panel could mislead."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import formations as f  # noqa: E402


# --- normalise ---
@pytest.mark.parametrize("raw,expected", [
    ("4-4-2", "4-4-2"), ("4-2-3-1", "4-2-3-1"), ("3-4-2-1", "3-4-2-1"),
    ("5-3-2", "5-3-2"), ("4-3-3", "4-3-3"), ("4-1-4-1", "4-1-4-1"),
    (" 4-4-2 ", "4-4-2"), ("4 - 4 - 2", "4-4-2"),
    # the provider sometimes includes the goalkeeper
    ("1-4-4-2", "4-4-2"), ("1-4-2-3-1", "4-2-3-1"),
    # en and em dashes come through some feeds
    ("4–4–2", "4-4-2"), ("4—3—3", "4-3-3"),
])
def test_a_real_shape_normalises(raw, expected):
    assert f.normalise(raw) == expected


@pytest.mark.parametrize("raw", [
    None, "", "   ", "unknown", "TBD", "4-4", "4", "diamond", "4-4-2 (diamond)",
    "44-2", "-4-4-2", "4-4-2-", "n/a", 0, False, [], {},
])
def test_anything_that_is_not_a_shape_is_refused(raw):
    assert f.normalise(raw) is None


def test_a_shape_that_does_not_add_up_to_ten_is_refused():
    """A mis-parse printed beside a corner average discredits the numbers next to it."""
    assert f.normalise("4-4-3") is None
    assert f.normalise("3-3-3") is None
    assert f.normalise("4-4-2") == "4-4-2"


def test_a_single_digit_is_not_a_formation():
    assert f.normalise("9") is None


# --- from_lineups ---
def lineup(tid, shape):
    return {"team": {"id": tid, "name": f"T{tid}"}, "formation": shape, "startXI": []}


def test_sides_are_matched_on_id_not_position():
    """The provider's order is not documented as home-first, and transposing two
    formations would be invisible in every downstream number."""
    resp = [lineup(50, "3-4-3"), lineup(42, "4-2-3-1")]
    assert f.from_lineups(resp, home_id=42, away_id=50) == {"home": "4-2-3-1", "away": "3-4-3"}


def test_an_empty_or_partial_response_gives_nones():
    assert f.from_lineups([], 42, 50) == {"home": None, "away": None}
    assert f.from_lineups(None, 42, 50) == {"home": None, "away": None}
    assert f.from_lineups([lineup(42, "4-4-2")], 42, 50) == {"home": "4-4-2", "away": None}


def test_a_team_not_in_the_fixture_is_ignored():
    resp = [lineup(99, "4-4-2")]
    assert f.from_lineups(resp, 42, 50) == {"home": None, "away": None}


def test_a_junk_formation_comes_back_as_unknown_not_as_junk():
    resp = [lineup(42, "TBD"), lineup(50, "")]
    assert f.from_lineups(resp, 42, 50) == {"home": None, "away": None}


# --- usage ---
def game(shape, cf=6, ca=4, date="2026-01-01", home=True):
    return {"formation": shape, "corners_for": cf, "corners_against": ca,
            "date": date, "home": home}


def test_usage_ranks_by_how_often_a_shape_was_used():
    games = ([game("4-2-3-1", cf=7, date=f"2026-01-{i:02d}") for i in range(1, 10)]
             + [game("3-5-2", cf=4, date=f"2026-02-{i:02d}") for i in range(1, 6)])
    rows = f.usage(games)
    assert [r["formation"] for r in rows] == ["4-2-3-1", "3-5-2"]
    assert rows[0]["games"] == 9 and rows[1]["games"] == 5


def test_usage_reports_corners_in_each_shape():
    games = ([game("4-2-3-1", cf=7, date=f"2026-01-{i:02d}") for i in range(1, 10)]
             + [game("3-5-2", cf=4, date=f"2026-02-{i:02d}") for i in range(1, 6)])
    rows = {r["formation"]: r for r in f.usage(games)}
    assert rows["4-2-3-1"]["corners_for"] == 7.0
    assert rows["3-5-2"]["corners_for"] == 4.0


def test_a_bucket_under_the_floor_reports_its_count_but_no_average():
    games = ([game("4-4-2", date=f"2026-01-{i:02d}") for i in range(1, 10)]
             + [game("5-4-1", cf=11, date="2026-03-01")])
    rows = {r["formation"]: r for r in f.usage(games)}
    assert rows["5-4-1"]["games"] == 1
    assert rows["5-4-1"]["corners_for"] is None, "one game is not an average"


def test_a_bucket_between_the_two_floors_is_flagged_thin():
    games = [game("4-4-2", date=f"2026-01-{i:02d}")
             for i in range(1, f.MIN_TRUST_GAMES)]
    row = f.usage(games)[0]
    assert row["corners_for"] is not None, "it clears the reporting floor"
    assert row["thin"] is True, "...but not the trust floor"


def test_a_well_covered_bucket_is_not_thin():
    games = [game("4-4-2", date=f"2026-01-{i:02d}")
             for i in range(1, f.MIN_TRUST_GAMES + 2)]
    assert f.usage(games)[0]["thin"] is False


def test_games_with_no_formation_fall_out_entirely():
    games = [game("4-4-2") for _ in range(5)] + [game(None) for _ in range(20)]
    rows = f.usage(games)
    assert len(rows) == 1
    assert rows[0]["games"] == 5, "unknown shapes are not a bucket of their own"


def test_usage_caps_the_tail():
    games = []
    for i, shape in enumerate(["4-4-2", "4-3-3", "3-5-2", "5-3-2", "4-2-3-1"]):
        games += [game(shape, date=f"2026-0{i + 1}-01") for _ in range(5 - i)]
    assert len(f.usage(games)) == f.TOP_SHAPES


def test_usage_of_nothing_is_empty():
    assert f.usage([]) == []
    assert f.usage(None) == []
    assert f.usage([game(None)]) == []


def test_corners_against_has_its_own_coverage_count():
    games = [game("4-4-2", cf=6, ca=None) for _ in range(6)]
    row = f.usage(games)[0]
    assert row["corners_for"] == 6.0
    assert row["corners_against"] is None


# --- expected ---
def test_expected_reads_the_recent_games_not_the_season():
    """A side that changed shape in November has a season record describing a team that
    no longer plays that way."""
    games = ([game("4-4-2", date=f"2026-01-{i:02d}") for i in range(1, 16)]
             + [game("3-4-3", date=f"2026-03-{i:02d}") for i in range(1, 7)])
    out = f.expected(games, recent=6)
    assert out["formation"] == "3-4-3"
    assert out["games"] == 6 and out["of"] == 6
    assert out["settled"] is True


def test_expected_says_how_settled_it_is_rather_than_asserting():
    games = ([game("4-4-2", date="2026-03-01"), game("3-4-3", date="2026-03-08"),
              game("4-3-3", date="2026-03-15"), game("5-3-2", date="2026-03-22"),
              game("4-2-3-1", date="2026-03-29"), game("3-5-2", date="2026-04-05")])
    out = f.expected(games, recent=6)
    assert out["games"] == 1 and out["of"] == 6
    assert out["settled"] is False, "six shapes in six games is not an expectation"


def test_expected_ignores_games_with_no_lineup():
    games = [game(None) for _ in range(10)] + [game("4-4-2", date="2026-05-01")]
    out = f.expected(games)
    assert out["formation"] == "4-4-2"
    assert out["of"] == 1


def test_expected_of_nothing_is_none():
    assert f.expected([]) is None
    assert f.expected([game(None)]) is None
    assert f.expected(None) is None


# --- coverage ---
def test_coverage_counts_what_the_backfill_actually_reached():
    games = [game("4-4-2") for _ in range(4)] + [game(None) for _ in range(16)]
    assert f.coverage(games) == {"games": 20, "known": 4, "pct": 20.0}


def test_coverage_of_an_empty_record():
    assert f.coverage([]) == {"games": 0, "known": 0, "pct": 0.0}
