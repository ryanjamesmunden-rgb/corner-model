"""The euro_away harness's pure parts, and the one thing its output must not get backwards.

WHY THIS FILE IS SMALL AND STILL WORTH HAVING. The harness itself needs the live database,
so its loop cannot run here. What CAN run is the arithmetic the headline number is made
of — the under probability and the sign of the gap — and those are exactly where a
measurement goes wrong silently. A harness that prints a confident table with the gap
inverted is worse than one that crashes: the crash gets fixed.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import game_state as gs  # noqa: E402
import measure_euro_away as m  # noqa: E402


class TestTheUnderIsTheComplementOfTheOver:
    def test_under_and_over_sum_to_one(self):
        for lam in (3.0, 5.0, 6.66, 9.0):
            for line in m.LINES:
                assert abs(m.nb_under(line, lam) + m.nb_ge(line, lam) - 1.0) < 1e-9

    def test_a_higher_line_is_easier_to_stay_under(self):
        # Monotone, or the table reads as though a side that cannot stay under 3 somehow
        # also cannot stay under 6.
        for lam in (4.0, 7.0):
            vals = [m.nb_under(L, lam) for L in sorted(m.LINES)]
            assert vals == sorted(vals)

    def test_a_bigger_lambda_makes_the_under_less_likely(self):
        assert m.nb_under(5, 4.0) > m.nb_under(5, 8.0)

    def test_zero_lambda_is_certain_to_stay_under(self):
        assert m.nb_under(3, 0.0) == 1.0


class TestTheGapBandNamesTheRightSide:
    """`gap` is the OPPONENT's goal difference minus ours, so NEGATIVE means we are better.

    The claim under test is about the away side being the STRONGER one, so a band that
    named the wrong side would put Juventus in the same bucket as the team it is beating
    and the headline row would be measuring the opposite of the question.
    """

    def test_negative_gap_says_we_are_better(self):
        assert m.gap_band(-0.8).startswith("we are")
        assert m.gap_band(-2.0).startswith("we are")

    def test_positive_gap_says_the_opponent_is_better(self):
        assert m.gap_band(1.8).startswith("opp")
        assert m.gap_band(0.6).startswith("opp")

    def test_a_close_game_is_level(self):
        assert m.gap_band(0.0) == "level (+/-0.4)"
        assert m.gap_band(-0.3) == "level (+/-0.4)"

    def test_the_favourite_threshold_matches_the_bucket_the_harness_builds(self):
        # The harness puts a row in "away FAVOURITE" when gap < gs.CLOSE_LOW. Anything
        # that band still calls level must not be in it, or the bucket is diluted with
        # even games and the gap it reports is nobody's angle.
        assert m.gap_band(gs.CLOSE_LOW) == "level (+/-0.4)"
        assert m.gap_band(gs.CLOSE_LOW - 0.01).startswith("we are")

    def test_no_history_has_no_band(self):
        assert m.gap_band(None) is None


class TestTheEuropeanBucketHoldsOnlyEurope:
    def test_the_three_uefa_competitions_are_in(self):
        assert m.EURO_IDS == {"ucl", "uel", "uecl"}

    def test_the_efl_trophy_is_not(self):
        # It is a cup in CUP_META and it is not European. In the European bucket it would
        # put League One reserve sides alongside Juventus.
        assert "eflt" not in m.EURO_IDS

    def test_a_domestic_league_is_not(self):
        for lid in ("eng-pl", "esp-ll", "ita-sa", "ger-bl"):
            assert lid not in m.EURO_IDS
