"""Clear favourite through clear underdog, and how leaky the opponent is.

Asked for by a reader: "Performance as clear fav, slight fav, 50-50 game and slight dog,
clear dog. Further Corner rating of opponent (high/mid/low)."

WHY THESE TWO AND NOT ANOTHER ADJECTIVE. measure_chase_filter, over 19,738 team-matches,
found the chase and park traits flat inside the random band while the strength gap
separated monotonically — so the gap is the part of `side_verdict` that is actually
measured, and the composite built on top of it points the wrong way (`chase_spot` is the
second-worst bucket, `caution` the best). These expose the gap on its own.

THE SIGN IS THE WHOLE THING. `gap` is the OPPONENT's goal difference per game minus ours,
so NEGATIVE means we are stronger. Getting it backwards labels every favourite an
underdog — the feature exactly inverted, and it would look perfectly plausible on screen.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import game_state as gs  # noqa: E402


class TestTheSignIsNotBackwards:
    def test_a_much_stronger_side_is_the_favourite(self):
        # Opponent is 2.0 goals a game WORSE, so gap is negative.
        assert gs.favouritism(-2.0)["band"] == "clear_fav"
        assert "favourite" in gs.favouritism(-2.0)["label"].lower()

    def test_a_much_weaker_side_is_the_underdog(self):
        assert gs.favouritism(+2.0)["band"] == "clear_dog"
        assert "underdog" in gs.favouritism(+2.0)["label"].lower()

    def test_an_even_game_is_neither(self):
        assert gs.favouritism(0.0)["band"] == "even"


class TestTheBandsMirrorEachOther:
    """The first version was asymmetric and it was invisible.

    Written as ranges with `low <= gap < high` throughout, +1.0 landed in "clear
    underdog" while -1.0 — the same mismatch from the stronger side — landed in "slight
    favourite", because one boundary was closed and its mirror was open.
    """

    def test_each_threshold_behaves_the_same_from_both_sides(self):
        for x in (0.4, 0.5, 1.0, 1.5, 2.0, 9.0):
            fav = gs.favouritism_band(-x)
            dog = gs.favouritism_band(+x)
            assert (fav, dog) in (("slight_fav", "slight_dog"), ("clear_fav", "clear_dog")), \
                f"gap -{x} gave {fav} but +{x} gave {dog}"

    def test_the_exact_mismatch_threshold_is_clear_on_both_sides(self):
        assert gs.favouritism_band(-gs.MISMATCH_GD) == "clear_fav"
        assert gs.favouritism_band(+gs.MISMATCH_GD) == "clear_dog"

    def test_inside_the_close_band_is_even_on_both_sides(self):
        assert gs.favouritism_band(gs.CLOSE_LOW + 0.01) == "even"
        assert gs.favouritism_band(-gs.CLOSE_LOW - 0.01) == "even"

    def test_every_band_is_reachable(self):
        got = {gs.favouritism_band(g) for g in (-3, -0.7, 0, 0.7, 3)}
        assert got == {"clear_fav", "slight_fav", "even", "slight_dog", "clear_dog"}


class TestItCarriesTheMeasurementRatherThanAnAdjective:
    def test_a_favourite_is_marked_as_underrated_by_the_model(self):
        # measure_chase_filter: a side 0.4+ better had its corners overrated by -4.6 to
        # -4.9 points, i.e. the model is UNDER the truth, so overs are better than priced.
        f = gs.favouritism(-1.5)
        assert f["corner_bias"] < 0
        assert "underrates" in f["note"]

    def test_an_underdog_is_marked_as_overrated(self):
        f = gs.favouritism(+2.0)
        assert f["corner_bias"] > 0
        assert "overrates" in f["note"]
        # The actionable half, since this is shown next to a price.
        assert "under" in f["note"]

    def test_an_even_game_claims_nothing(self):
        f = gs.favouritism(0.0)
        assert f["corner_bias"] == 0.0
        assert "about right" in f["note"]

    def test_it_says_it_is_measured_unlike_the_composite_verdict(self):
        assert gs.favouritism(-1.5)["measured"] is True


class TestUnknownIsNotEven:
    def test_no_history_returns_none_rather_than_guessing(self):
        # An unknown gap and a level game are different facts and a reader acts on them
        # differently; defaulting to "50-50" would invent the second from the first.
        assert gs.favouritism(None) is None


class TestTheOpponentRatingIsAgainstItsOwnLeague:
    def test_the_same_count_rates_differently_in_two_divisions(self):
        # Six conceded a game: leaky in a 4.8 league, ordinary in a 6.3 one. A flat
        # threshold would report the competition rather than the opponent.
        assert gs.opponent_corner_rating(6.0, 4.8)["rating"] == "high"
        assert gs.opponent_corner_rating(6.0, 6.3)["rating"] == "mid"

    def test_a_tight_defence_is_low(self):
        assert gs.opponent_corner_rating(4.0, 5.0)["rating"] == "low"

    def test_the_thresholds_are_symmetric_shares(self):
        assert gs.opponent_corner_rating(5.0 * gs.LEAKY_RATIO, 5.0)["rating"] == "high"
        assert gs.opponent_corner_rating(5.0 * gs.TIGHT_RATIO, 5.0)["rating"] == "low"
        assert gs.opponent_corner_rating(5.0, 5.0)["rating"] == "mid"

    def test_missing_data_rates_nothing(self):
        # Silence beats a confident "mid" computed from nothing.
        assert gs.opponent_corner_rating(None, 5.0) is None
        assert gs.opponent_corner_rating(5.0, None) is None
        assert gs.opponent_corner_rating(5.0, 0) is None

    def test_it_shows_its_working(self):
        r = gs.opponent_corner_rating(6.0, 5.0)
        assert r["conceded"] == 6.0 and r["league_avg"] == 5.0 and r["ratio"] == 1.2


class TestZeroCornersIsACountAndNotAGap:
    def test_a_goalless_corner_game_still_counts_towards_the_average(self):
        # shots_per_game filters on truthiness because sync writes `shots or 0`, so a 0
        # there is a provider gap. Corners are stored as they happened, and a side CAN
        # concede none — dropping those would rate the tightest defences as leakier.
        games = [{"corners_against": 0}, {"corners_against": 4}]
        assert gs._avg_field(games, "corners_against") == 2.0

    def test_a_missing_field_is_skipped_rather_than_read_as_zero(self):
        games = [{"corners_against": 4}, {}, {"corners_against": 6}]
        assert gs._avg_field(games, "corners_against") == 5.0

    def test_nothing_to_average_is_none(self):
        assert gs._avg_field([], "corners_against") is None
        assert gs._avg_field(None, "corners_against") is None


class TestItIsOnEverySideVerdict:
    def test_both_keys_are_present_so_the_page_can_rely_on_them(self):
        team = [{"goals_for": 3, "goals_against": 0, "corners_for": 7,
                 "corners_against": 2, "shots_for": 14} for _ in range(10)]
        opp = [{"goals_for": 0, "goals_against": 2, "corners_for": 3,
                "corners_against": 7, "shots_for": 8} for _ in range(10)]
        v = gs.side_verdict(team, opp, league_shots=12.0, league_corners=5.0)
        assert v["favouritism"]["band"] == "clear_fav", "a side 5 goals a game better"
        assert v["opponent_corners"]["rating"] == "high", "opponent concedes 7 in a 5 league"

    def test_they_are_none_rather_than_absent_without_the_league_figure(self):
        team = [{"goals_for": 1, "goals_against": 1, "corners_for": 5,
                 "corners_against": 5, "shots_for": 12} for _ in range(10)]
        v = gs.side_verdict(team, team, league_shots=12.0)
        assert "opponent_corners" in v and v["opponent_corners"] is None
