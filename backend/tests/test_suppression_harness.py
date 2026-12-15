"""The suppression harness's pure parts, and the two things its output must not get wrong.

WHY THIS FILE IS SMALL AND STILL WORTH HAVING. The harness needs the live database, so
its loop cannot run here. What CAN run is the classifier that decides which bucket a
fixture lands in, and the venue filter that feeds it — and those are exactly where a
measurement goes wrong silently. A harness that confidently prints "BOTH TIGHT suppresses
by 0.4" having put the wrong fixtures in that bucket is worse than one that crashes.

The thresholds are imported from game_state rather than restated, in BOTH the harness and
the site's note, so a measurement can never score a rule the site does not apply.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import game_state as gs  # noqa: E402
import measure_suppression as m  # noqa: E402


def games(n, conceded, at_home):
    return [{"home": at_home, "corners_for": 5, "corners_against": conceded,
             "goals_for": 1, "goals_against": 1, "fh_goals_for": 0,
             "fh_goals_against": 0, "shots_for": 12} for _ in range(n)]


class TestTheHarnessScoresTheSiteSRule:
    """If these drift apart, the harness measures one rule and the page prints another,
    and a green result would licence a note nobody tested."""

    def test_the_ratio_is_the_one_game_state_uses(self):
        assert m.TIGHT_RATIO == gs.TIGHT_RATIO

    def test_the_venue_floor_matches_the_note(self):
        # lib/suppression.js MIN_GAMES. Five is the floor the rest of the site uses for a
        # venue record, and a harness with a looser floor would count samples the note
        # refuses.
        assert m.MIN_VENUE_GAMES == 5

    def test_the_window_is_the_ladder_s(self):
        # The note reads splits[venue]["10"], so the harness must read ten too. Twenty
        # would measure a defence the page never shows.
        assert m.VENUE_WINDOW == 10


class TestVenueConceded:
    def test_reads_only_the_venue_asked_for(self):
        rows = games(8, 2.0, True) + games(8, 9.0, False)
        assert m.venue_conceded(rows, True) == 2.0
        assert m.venue_conceded(rows, False) == 9.0

    def test_refuses_a_record_thinner_than_the_floor(self):
        assert m.venue_conceded(games(m.MIN_VENUE_GAMES - 1, 2.0, True), True) is None

    def test_accepts_one_exactly_at_the_floor(self):
        assert m.venue_conceded(games(m.MIN_VENUE_GAMES, 2.0, True), True) == 2.0

    def test_takes_the_most_recent_window_only(self):
        # Ten old leaky games then ten recent tight ones: the answer is the recent ten,
        # or the harness scores a defence the side no longer has.
        rows = games(10, 9.0, True) + games(10, 2.0, True)
        assert m.venue_conceded(rows, True) == 2.0

    def test_an_empty_history_is_unmeasurable_not_perfect(self):
        # Zero conceded in zero games is the tightest ratio arithmetic can produce and
        # the least informative. It must not land in the BOTH TIGHT bucket.
        assert m.venue_conceded([], True) is None


class TestTheProbabilityIsTheRightWayRound:
    def test_a_bigger_total_is_harder_to_clear(self):
        for lam in (8.0, 11.0):
            vals = [m.nb_ge(L, lam) for L in sorted(m.LINES)]
            assert vals == sorted(vals, reverse=True), vals

    def test_a_busier_game_clears_a_line_more_often(self):
        for L in m.LINES:
            assert m.nb_ge(L, 12.0) > m.nb_ge(L, 8.0)

    def test_a_dead_game_clears_nothing(self):
        assert m.nb_ge(10, 0.0) == 0.0


class TestTheGapBandMatchesTheOtherHarnesses:
    """measure_chase_filter's finding is the control this harness is built around, so the
    bands have to be the same bands or the two outputs cannot be put side by side."""

    def test_an_unknown_gap_has_no_band(self):
        assert m.gap_band(None) is None

    def test_the_sign_means_what_the_docstring_says(self):
        # Positive gap = the OPPONENT is better. Inverted, every mismatch bucket would
        # hold the wrong half of the fixtures and the control would be meaningless.
        assert "opp" in m.gap_band(2.0)
        assert "we are" in m.gap_band(-2.0)

    def test_a_level_game_is_level(self):
        assert m.gap_band(0.0) == "level (+/-0.4)"
