"""Everything the site has published, graded, week by week.

WHAT THIS PINS. The export's job is to be readable as a record, and the ways a record
goes wrong are not arithmetic ones:

  - a REPLAY must never use a game at or after the fixture it is grading. That is the
    whole discipline, and it fails silently: an off-by-one reads as a better model.
  - a rate must not exist without its denominator (recordCard.js).
  - a week with no snapshot must not look like a week with nothing on.
  - the published rows and the whole frozen board are different populations, and
    counting the second as the record counts claims the site never made.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import history_export as hx  # noqa: E402
from server import LOSS, WIN  # noqa: E402


def m(date, cf, opponent="X", home=True):
    return {"date": date, "corners_for": cf, "corners_against": 4,
            "goals_for": 1, "goals_against": 1, "opponent": opponent, "home": home}


class TestTheWeekKey:
    def test_an_iso_date_becomes_its_iso_week(self):
        assert hx.iso_week("2026-10-08") == "2026-W41"

    def test_a_timestamp_works_too(self):
        assert hx.iso_week("2026-10-08T19:45:00+00:00") == "2026-W41"

    def test_nothing_is_not_a_week(self):
        assert hx.iso_week(None) == "unknown"
        assert hx.iso_week("not a date") == "unknown"


class TestARateRefusesToExistWithoutADenominator:
    """recordCard.js: a rate without its denominator is unfalsifiable, and 0% is a claim
    about a record that has not been made yet."""

    def test_no_settled_games_has_no_rate(self):
        t = hx.tally([{"result": "pending"}, {"result": "pending"}])
        assert t["hit_rate"] is None and t["rows"] == 2 and t["settled"] == 0

    def test_a_rate_arrives_with_its_denominator(self):
        t = hx.tally([{"result": WIN}, {"result": LOSS}, {"result": "pending"}])
        assert (t["landed"], t["missed"], t["settled"], t["pending"]) == (1, 1, 2, 1)
        assert t["hit_rate"] == 50.0

    def test_everything_missing_is_zero_not_absent(self):
        # "nothing settled" and "everything missed" have to be distinguishable.
        assert hx.tally([{"result": LOSS}])["hit_rate"] == 0.0


class TestTheReplayNeverSeesTheResult:
    """The one that fails silently. An off-by-one here reads as a better model, and
    nothing in the output would say so."""

    # Nine at every game, then a 2. A window ending BEFORE the 2 is a clean 9-of-9.
    ROWS = [m(f"2026-08-{d:02d}", 9) for d in range(1, 10)] + [m("2026-08-10", 2)]
    TEAM = {"team_id": "t", "name": "T", "league_id": "l", "real_matches": ROWS}

    def test_the_window_is_strictly_before_the_graded_game(self):
        rows = hx.consistency_replay([self.TEAM], window=9)
        assert len(rows) == 1
        r = rows[0]
        assert r["played_at"] == "2026-08-10"
        assert r["line"] == 9, "the window must be the nine NINES, not include the 2"
        assert r["corners"] == 2 and r["result"] == LOSS

    def test_a_graded_game_is_never_inside_its_own_window(self):
        # Every row's line is the minimum of games strictly before it, so a row whose
        # own value is below its line MUST be possible. If the graded game leaked into
        # the window the line could never exceed it and nothing would ever lose.
        rows = hx.consistency_replay([self.TEAM], window=9)
        assert any(r["corners"] < r["line"] for r in rows)

    def test_the_line_is_the_highest_rung_all_of_them_cleared(self):
        team = {"team_id": "u", "name": "U", "league_id": "l",
                "real_matches": [m("2026-08-01", 9), m("2026-08-02", 6),
                                 m("2026-08-03", 8), m("2026-08-04", 7)]}
        rows = hx.consistency_replay([team], window=3)
        assert rows[0]["line"] == 6, "6 is the minimum of 9, 6, 8"
        assert rows[0]["result"] == WIN and rows[0]["corners"] == 7

    def test_a_window_longer_than_the_history_produces_nothing(self):
        assert hx.consistency_replay([self.TEAM], window=50) == []

    def test_a_run_that_only_clears_a_trivial_rung_is_not_a_row(self):
        # Below OVER_LINE_FLOOR there is no rung worth reporting — every side in
        # football clears 2+ every week.
        quiet = {"team_id": "q", "name": "Q", "league_id": "l",
                 "real_matches": [m(f"2026-08-{d:02d}", 2) for d in range(1, 8)]}
        assert hx.consistency_replay([quiet], window=5) == []

    def test_a_missing_corner_count_skips_rather_than_counts_as_zero(self):
        gappy = [m("2026-08-01", 9), {"date": "2026-08-02", "opponent": "X"},
                 m("2026-08-03", 9), m("2026-08-04", 9)]
        team = {"team_id": "g", "name": "G", "league_id": "l", "real_matches": gappy}
        rows = hx.consistency_replay([team], window=3)
        assert rows == [], "a gap is not a zero-corner game"

    def test_it_walks_in_date_order_whatever_order_the_matches_arrive_in(self):
        # Stored out of order on purpose. At window=1 every game after the first is
        # gradeable, so the sort is what decides which game precedes which — and if the
        # list were walked as stored, 2026-08-03 would be graded against nothing and
        # 2026-08-01 against the 8.
        shuffled = {"team_id": "s", "name": "S", "league_id": "l",
                    "real_matches": [m("2026-08-03", 8), m("2026-08-01", 9),
                                     m("2026-08-02", 6)]}
        rows = hx.consistency_replay([shuffled], window=1)
        assert [r["played_at"] for r in rows] == ["2026-08-02", "2026-08-03"]
        assert rows[0]["line"] == 9 and rows[0]["result"] == LOSS   # 6 against the 9
        assert rows[1]["line"] == 6 and rows[1]["result"] == WIN    # 8 against the 6

    def test_a_game_is_only_gradeable_once_the_window_exists_behind_it(self):
        # Three matches at window=2 leaves exactly one gradeable game, not two: the
        # second game has only one game behind it.
        team = {"team_id": "s2", "name": "S2", "league_id": "l",
                "real_matches": [m("2026-08-01", 9), m("2026-08-02", 6),
                                 m("2026-08-03", 8)]}
        rows = hx.consistency_replay([team], window=2)
        assert [r["played_at"] for r in rows] == ["2026-08-03"]


class TestTheRecordedRows:
    E = {"kickoff": "2026-10-08T19:45:00+00:00", "rank": 1, "lambda_total": 10.4,
         "home": "A", "away": "B", "league_name": "L"}

    def test_it_reads_the_key_the_grader_actually_returns(self):
        # THE ONE THAT FAILED SILENTLY. projection_record.grade returns `actual_total`;
        # the first version read `total` and therefore reported every fixture in the
        # database as ungraded — indistinguishable from a season with no results yet.
        graded = {"actual_total": 11, "error": 0.6, "abs_error": 0.6, "band": "10-11"}
        r = hx.projection_row("2026-10-07", self.E, graded)
        assert r["actual_total"] == 11 and r["settled"] is True
        assert r["error"] == 0.6 and r["band"] == "10-11"

    def test_an_ungraded_fixture_is_pending_not_zero(self):
        r = hx.projection_row("2026-10-07", self.E, {})
        assert r["actual_total"] is None and r["settled"] is False
        assert r["beat_projection"] is None, "unknown is not 'did not beat it'"

    def test_beat_projection_is_plainly_named_and_not_a_bet(self):
        assert hx.projection_row("t", self.E, {"actual_total": 11})["beat_projection"]
        assert not hx.projection_row("t", self.E, {"actual_total": 9})["beat_projection"]

    def test_a_projection_keeps_its_rank_so_the_top_row_is_findable(self):
        assert hx.projection_row("t", self.E, {})["rank"] == 1


class TestProjectionsAreSummarisedAsCalibrationNotAsARecord:
    """A projection is a number about a game, not a bet. A hit rate would need a line,
    and no line was published — so the summary is bias and accuracy."""

    ROWS = [{"week": "2026-W41", "settled": True, "error": 1.0, "abs_error": 1.0,
             "beat_projection": True},
            {"week": "2026-W41", "settled": True, "error": -3.0, "abs_error": 3.0,
             "beat_projection": False},
            {"week": "2026-W41", "settled": False, "error": None, "abs_error": None,
             "beat_projection": None}]

    def test_mean_error_is_signed_so_bias_is_visible(self):
        t = hx.projection_tally(self.ROWS)
        assert t["mean_error"] == -1.0, "the board ran high on balance"

    def test_mean_absolute_error_is_not_cancelled_out_by_the_sign(self):
        assert hx.projection_tally(self.ROWS)["mean_abs_error"] == 2.0

    def test_pending_rows_are_counted_but_never_averaged(self):
        t = hx.projection_tally(self.ROWS)
        assert t["rows"] == 3 and t["settled"] == 2 and t["pending"] == 1

    def test_nothing_settled_has_no_numbers_rather_than_zeroes(self):
        t = hx.projection_tally([{"week": "x", "settled": False, "error": None}])
        assert t["mean_error"] is None and t["over_rate"] is None

    def test_a_streak_row_carries_the_mismatch_it_rested_on(self):
        # opp_conceded, opp_bar and weak_opponent are not recomputable later — the
        # opponent's leakiness moves every time their league plays. If they are not
        # carried through here the record cannot say why a row qualified.
        g = {"kickoff": "2026-10-08", "name": "T", "line": 5, "result": WIN, "value": 7,
             "support": {"opp_conceded": 7.1, "opp_bar": 6.3, "league_avg": 5.2,
                         "weak_opponent": True, "lambda": 6.4}}
        r = hx.streak_row("2026-10-07", g)
        assert (r["opp_conceded"], r["opp_bar"], r["weak_opponent"]) == (7.1, 6.3, True)
        assert r["corners"] == 7 and r["result"] == WIN

    def test_a_streak_row_without_support_does_not_explode(self):
        r = hx.streak_row("t", {"kickoff": "2026-10-08", "name": "T"})
        assert r["opp_conceded"] is None and r["weak_opponent"] is None


class TestPublishedIsNotTheSameAsPresent:
    """The whole board is frozen; only some of it was shown. Counting the board as the
    record counts claims the site never made."""

    ROWS = [{"week": "2026-W41", "qualified": True, "result": WIN},
            {"week": "2026-W41", "qualified": False, "result": LOSS},
            {"week": "2026-W41", "qualified": False, "result": LOSS}]

    def test_the_two_populations_give_different_rates(self):
        published = [r for r in self.ROWS if r["qualified"]]
        assert hx.tally(published)["hit_rate"] == 100.0
        assert hx.tally(self.ROWS)["hit_rate"] == round(100 / 3, 1)


class TestTheWeeklyRollup:
    def test_rows_land_in_their_own_week_oldest_first(self):
        rows = [{"week": "2026-W42", "result": WIN}, {"week": "2026-W40", "result": LOSS},
                {"week": "2026-W41", "result": WIN}]
        assert [w for w, _ in hx.weekly(rows)] == ["2026-W40", "2026-W41", "2026-W42"]

    def test_each_week_keeps_its_own_denominator(self):
        rows = [{"week": "2026-W41", "result": WIN}, {"week": "2026-W41", "result": LOSS},
                {"week": "2026-W42", "result": WIN}]
        by = dict(hx.weekly(rows))
        assert by["2026-W41"]["hit_rate"] == 50.0 and by["2026-W41"]["settled"] == 2
        assert by["2026-W42"]["hit_rate"] == 100.0 and by["2026-W42"]["settled"] == 1


class TestCoverageMakesAGapVisible:
    """A week with no snapshot and a week with nothing on look identical in a table that
    only counts rows, and the first is a hole in the record."""

    def test_every_week_between_the_first_and_last_tag_is_listed(self):
        weeks = hx._weeks_between(["2026-09-28", "2026-10-19"])
        assert weeks[0] == hx.iso_week("2026-09-28")
        assert hx.iso_week("2026-10-12") in weeks
        assert weeks[-1] == hx.iso_week("2026-10-19")

    def test_a_single_day_is_a_single_week(self):
        assert hx._weeks_between(["2026-10-08"]) == ["2026-W41"]

    def test_no_tags_at_all_is_empty_rather_than_a_crash(self):
        assert hx._weeks_between([]) == []


class TestTheCsv:
    def test_it_has_a_header_and_one_line_per_row(self):
        out = hx.to_csv([{"a": 1, "b": "x"}, {"a": 2, "b": "y"}])
        lines = out.strip().splitlines()
        assert lines[0] == "a,b" and len(lines) == 3

    def test_no_rows_is_empty_rather_than_a_lone_header(self):
        assert hx.to_csv([]) == ""


def test_history_depth_says_why_a_replay_window_may_be_empty():
    """Early in a season almost nobody has twenty games on file, and a replay of zero
    rows must be explained rather than read as nothing having happened."""
    teams = [{"real_matches": [m("2026-08-01", 5)] * n} for n in (4, 12, 25)]
    d = hx.history_depth(teams)
    assert d["teams"] == 3 and d["min"] == 4 and d["max"] == 25 and d["median"] == 12
    assert d["with_20"] == 1 and d["with_10"] == 2


class TestTheResidualIsTheResult:
    """A hit rate on its own says nothing. 89% landed sounds like a result until you
    notice the board priced those rows at 85% — the question is never "how often did it
    land" but "how often did it land compared with what we said"."""

    def test_it_is_actual_minus_what_the_board_claimed(self):
        rows = [{"result": WIN, "prob": 50.0}, {"result": WIN, "prob": 50.0},
                {"result": LOSS, "prob": 50.0}, {"result": LOSS, "prob": 50.0}]
        t = hx.tally(rows)
        assert t["hit_rate"] == 50.0 and t["mean_prob"] == 50.0
        assert t["residual"] == 0.0, "landing exactly as often as claimed is zero"

    def test_a_high_hit_rate_on_short_odds_is_not_an_edge(self):
        rows = [{"result": WIN, "prob": 95.0}] * 9 + [{"result": LOSS, "prob": 95.0}]
        t = hx.tally(rows)
        assert t["hit_rate"] == 90.0
        assert t["residual"] == -5.0, "90% against a 95% claim is a SHORTFALL"

    def test_probabilities_stored_as_fractions_are_read_as_such(self):
        # Snapshots carry prob as a fraction on some rows and a percentage on others.
        # Guessing wrong moves the residual by a factor of a hundred.
        frac = hx.tally([{"result": WIN, "prob": 0.7}, {"result": LOSS, "prob": 0.7}])
        pct = hx.tally([{"result": WIN, "prob": 70.0}, {"result": LOSS, "prob": 70.0}])
        assert frac["mean_prob"] == pct["mean_prob"] == 70.0
        assert frac["residual"] == pct["residual"] == -20.0

    def test_pending_rows_are_never_averaged_into_the_claim(self):
        # A forecast on a game that has not happened cannot be compared with a result.
        rows = [{"result": WIN, "prob": 50.0}, {"result": "pending", "prob": 99.0}]
        t = hx.tally(rows)
        assert t["priced"] == 1 and t["mean_prob"] == 50.0 and t["residual"] == 50.0

    def test_rows_with_no_stored_probability_have_no_residual(self):
        t = hx.tally([{"result": WIN}, {"result": LOSS}])
        assert t["residual"] is None and t["mean_prob"] is None
        assert t["hit_rate"] == 50.0, "the rate still stands; only the comparison goes"


class TestTheIntervalRidesWithTheRate:
    """46 settled is a small record and a bare percentage invites reading it as settled
    fact. measure_calibration quotes Wilson for the same reason."""

    def test_a_small_sample_gets_a_wide_interval(self):
        t = hx.tally([{"result": WIN}] * 9 + [{"result": LOSS}])
        assert t["hit_rate"] == 90.0
        assert t["lo"] < 90.0 < t["hi"]
        assert t["hi"] <= 100.0, "the interval must not run past certainty"

    def test_a_bigger_sample_at_the_same_rate_narrows_it(self):
        small = hx.tally([{"result": WIN}] * 9 + [{"result": LOSS}])
        big = hx.tally([{"result": WIN}] * 90 + [{"result": LOSS}] * 10)
        assert big["hit_rate"] == small["hit_rate"] == 90.0
        assert (big["hi"] - big["lo"]) < (small["hi"] - small["lo"])

    def test_nothing_settled_has_no_interval(self):
        t = hx.tally([{"result": "pending"}])
        assert t["lo"] is None and t["hi"] is None


class TestTheQuickScanRowCarriesItsSample:
    """The quick scan is the one board with no minimum game count, so the sample is not
    a nicety here — it is the column that decides whether the row meant anything. And it
    is knowable only from the freeze: counting the games now reads a pool that grew."""

    def row(self, **kw):
        base = {"name": "Brann", "league_name": "Eliteserien", "opponent": "Bodo",
                "kickoff": "2026-10-24T18:00:00+00:00", "is_home": True, "line": 6,
                "direction": "over", "lambda": 7.1, "prob": 0.74, "team_for": 7.4,
                "opp_conceded": 6.2, "team_games": 9, "opp_games": 8,
                "team_venue_used": "home", "opp_venue_used": "away",
                "value": 8, "result": WIN}
        base.update(kw)
        return hx.mismatch_row("2026-10-24", base)

    def test_both_samples_survive_the_trip(self):
        r = self.row()
        assert r["team_games"] == 9 and r["opp_games"] == 8
        assert r["team_venue_used"] == "home", \
            "a pooled fallback is a weaker claim than a venue average, and only this says which"

    def test_the_weaker_side_decides_whether_a_row_is_thin(self):
        # A ten-game team against a two-game opponent is a two-game claim. Taking the
        # team's own sample would have called this row solid.
        assert self.row(team_games=10, opp_games=2)["thin"] is True
        assert self.row(team_games=2, opp_games=10)["thin"] is True
        assert self.row(team_games=10, opp_games=10)["thin"] is False

    def test_the_boundary_is_the_board_s_own_gate(self):
        from server import BOARD_MIN_MISMATCH_GAMES as G
        assert self.row(team_games=G, opp_games=G)["thin"] is False
        assert self.row(team_games=G - 1, opp_games=G)["thin"] is True

    def test_a_missing_sample_is_unknown_rather_than_solid(self):
        # Defaulting to False would quietly file every row with no stored sample in with
        # the good ones, which is the flattering direction.
        assert self.row(team_games=None)["thin"] is None

    def test_the_week_comes_off_the_kickoff_not_the_snapshot_tag(self):
        # A board frozen on Wednesday for a Saturday game belongs to Saturday's week.
        r = hx.mismatch_row("2026-10-21", {"kickoff": "2026-10-24T18:00:00+00:00",
                                           "name": "A", "result": WIN})
        assert r["week"] == hx.iso_week("2026-10-24")
        assert r["snapshot"] == "2026-10-21"


class TestPerfectGamesKeepAllThreeLegs:
    """Its claim is that three things agreed. A verdict alone cannot say which of the
    three was doing the work, and all three have moved since."""

    def test_each_leg_lands_in_its_own_column(self):
        r = hx.perfect_row("2026-10-24", {
            "name": "Barnsley", "opponent": "Wigan", "line": 5,
            "kickoff": "2026-10-24T14:00:00+00:00",
            "streak": {"hits": 9, "settled": 10, "length": 6},
            "mismatch": {"team_for": 7.0, "opp_conceded": 6.1},
            "opponent_leak": {"at_line": 7, "games": 10},
            "value": 7, "result": WIN})
        assert r["streak_hits"] == 9 and r["streak_settled"] == 10
        assert r["team_for"] == 7.0 and r["opp_conceded"] == 6.1
        assert r["opp_leak_at_line"] == 7 and r["opp_leak_games"] == 10

    def test_an_empty_leg_reads_as_absent_and_not_as_zero(self):
        # The leak leg was frozen as {} on every row for a day, because the snapshot
        # guessed at the wrong key. Zeroes would have looked like real measurements of
        # an opponent that never ships the line — the opposite of the truth.
        r = hx.perfect_row("2026-10-24", {"name": "A", "result": WIN,
                                          "kickoff": "2026-10-24T14:00:00+00:00"})
        assert r["opp_leak_at_line"] is None and r["opp_leak_games"] is None
        assert r["streak_hits"] is None


class TestASplitPrintsBothIntervals:
    """Cutting a small record in two makes two smaller records. Two bare percentages
    invite a conclusion the arms cannot support; overlapping intervals do not."""

    def test_each_arm_is_tallied_against_its_own_denominator(self):
        rows = ([{"result": WIN, "thin": False}] * 8 + [{"result": LOSS, "thin": False}] * 2
                + [{"result": WIN, "thin": True}] + [{"result": LOSS, "thin": True}] * 3)
        solid = hx.tally([r for r in rows if not r["thin"]])
        thin = hx.tally([r for r in rows if r["thin"]])
        assert solid["hit_rate"] == 80.0 and thin["hit_rate"] == 25.0
        assert thin["lo"] < solid["lo"], "the weaker arm must carry the wider floor"

    def test_it_prints_without_a_database_and_names_every_arm(self, capsys):
        rows = [{"result": WIN, "thin": False}, {"result": LOSS, "thin": True},
                {"result": WIN, "thin": None}]
        hx._show_split("T", rows, "thin", {True: "thin", False: "solid"})
        out = capsys.readouterr().out
        assert "thin" in out and "solid" in out
        assert "unknown" in out, "a row with no sample must still be visible as one"

    def test_nothing_settled_says_so_rather_than_printing_an_empty_grid(self, capsys):
        hx._show_split("T", [{"result": "pending", "thin": True}], "thin", {})
        assert "nothing settled" in capsys.readouterr().out


class TestOneClaimPerFixture:
    """Each board is frozen daily over a multi-day horizon, so the same fixture is
    written down again every morning until it kicks off. Counted per snapshot, a
    Saturday game frozen from the Sunday before lands in the rate seven times — and the
    weighting falls on the fixtures frozen furthest ahead, which are not a random sample.

    public_results has guarded this since the streak freeze went daily. This file did
    not, and the quick-scan figures it printed were inflated by exactly this."""

    def snap(self, tag, *entries):
        return {"tag": tag, "entries": list(entries)}

    def e(self, fixture="f1", team="t1", line=6, **kw):
        base = {"fixture_id": fixture, "team_id": team, "line": line,
                "direction": "over", "subject": "team"}
        base.update(kw)
        return base

    def test_a_fixture_frozen_every_day_is_one_claim(self):
        snaps = [self.snap(f"2026-10-2{d}", self.e()) for d in range(1, 6)]
        out = hx.one_claim_per_fixture(snaps)
        assert len(out) == 1, "five freezes of one fixture is one claim, not five"

    def test_the_newest_freeze_is_the_one_kept(self):
        # The claim as it last stood before kick-off is what was on screen at kick-off.
        snaps = [self.snap("2026-10-21", self.e(team_games=2)),
                 self.snap("2026-10-24", self.e(team_games=9))]
        (tag, kept), = hx.one_claim_per_fixture(snaps)
        assert tag == "2026-10-24"
        assert kept["team_games"] == 9, "the stale sample must not win"

    def test_different_fixtures_both_survive(self):
        snaps = [self.snap("2026-10-24", self.e(fixture="f1"), self.e(fixture="f2"))]
        assert len(hx.one_claim_per_fixture(snaps)) == 2

    def test_two_lines_on_one_fixture_are_two_claims(self):
        # 6+ and 8+ on the same side are separate bets with separate outcomes.
        snaps = [self.snap("2026-10-24", self.e(line=6), self.e(line=8))]
        assert len(hx.one_claim_per_fixture(snaps)) == 2

    def test_both_sides_of_one_fixture_are_two_claims(self):
        snaps = [self.snap("2026-10-24", self.e(team="home"), self.e(team="away"))]
        assert len(hx.one_claim_per_fixture(snaps)) == 2

    def test_a_team_over_and_a_match_total_are_not_the_same_claim(self):
        snaps = [self.snap("2026-10-24",
                           self.e(subject="team"), self.e(subject="match"))]
        assert len(hx.one_claim_per_fixture(snaps)) == 2

    def test_the_key_matches_what_public_results_uses(self):
        # If these drift, the site and the export will publish different denominators
        # for the same board and nothing will say which is right.
        row = self.e()
        assert hx.claim_key(row) == (row["fixture_id"], row["team_id"], row["line"],
                                     row["direction"], row["subject"])

    def test_an_empty_pile_is_empty_rather_than_an_error(self):
        assert hx.one_claim_per_fixture([]) == []
        assert hx.one_claim_per_fixture([{"tag": "2026-10-24"}]) == []

    def test_a_repeated_loss_cannot_be_counted_seven_times(self):
        # The failure this prevents, stated as a rate: one losing fixture frozen seven
        # times alongside one winner reads as 12.5% without deduplication and 50% with.
        from server import LOSS, WIN
        snaps = [self.snap(f"2026-10-1{d}", self.e(fixture="loser")) for d in range(1, 8)]
        snaps.append(self.snap("2026-10-18", self.e(fixture="winner")))
        claims = hx.one_claim_per_fixture(snaps)
        assert len(claims) == 2
        graded = [{"result": WIN if e["fixture_id"] == "winner" else LOSS}
                  for _, e in claims]
        assert hx.tally(graded)["hit_rate"] == 50.0


# ---------------------------------------------------------------------------
# UNITS — the question a strike rate cannot answer
#
# Every summary this file printed was a hit rate, and a hit rate cannot say whether a
# board made money: 58% is profitable at 1.80 and a loss at 1.60. The snapshots have
# frozen the price all along and the export never carried it, so the record could not be
# read in units at all. Measured on the one weekend where prices were recoverable,
# backing the board's whole positive-EV output returned -27.83u at a 44.4% strike rate —
# a result completely invisible in any column this file used to print.
# ---------------------------------------------------------------------------

def _r(result, price=None, prob=70.0):
    row = {"result": result, "prob": prob}
    if price is not None:
        row["price"] = price
    return row


class TestUnitsAreCountedProperly:
    def test_a_winner_returns_its_price_less_the_stake(self):
        t = hx.tally([_r("win", 2.50)])
        assert t["units"] == 1.5
        assert t["staked"] == 1 and t["roi"] == 150.0

    def test_a_loser_costs_exactly_one_unit(self):
        assert hx.tally([_r("loss", 2.50)])["units"] == -1.0

    def test_a_mixed_book_adds_up(self):
        # 3 winners at 2.00 (+3.00) and 4 losers (-4.00) = -1.00 over 7 staked.
        rows = [_r("win", 2.00)] * 3 + [_r("loss", 2.00)] * 4
        t = hx.tally(rows)
        assert t["units"] == -1.0 and t["staked"] == 7
        assert t["roi"] == round(-1.0 / 7 * 100, 1)
        assert t["avg_price"] == 2.0

    def test_THE_BUG_an_unpriced_row_is_never_a_losing_stake(self):
        # _tally in server.py folded unpriced rows in as zero and reported -29.00u over
        # "29 priced claims" that were precisely the 29 losses, with all 47 winners
        # dropped. A board's record became its losses.
        rows = [_r("win")] * 47 + [_r("loss", 1.80)] * 29
        t = hx.tally(rows)
        assert t["staked"] == 29
        assert t["unpriced"] == 47
        assert t["units"] == -29.0          # honest about its own denominator
        assert t["settled"] == 76           # the hit rate still sees every settled row
        assert t["landed"] == 47

    def test_a_board_with_no_prices_reports_none_rather_than_zero(self):
        t = hx.tally([_r("win"), _r("loss")])
        assert t["units"] is None and t["roi"] is None
        assert t["unpriced"] == 2
        assert t["hit_rate"] == 50.0        # the strike rate is unaffected

    def test_pending_rows_are_not_staked(self):
        t = hx.tally([_r("win", 2.0), _r("pending", 2.0)])
        assert t["staked"] == 1 and t["units"] == 1.0

    def test_a_nonsense_price_is_treated_as_no_price(self):
        # A price at or below evens cannot be a real quote and would score a winner as a
        # loss; 0 and None must not render the same as a genuine 1.01.
        for bad in (0, 1, -2.0, "1.80"):
            t = hx.tally([_r("win", bad)])
            assert t["staked"] == 0, bad
            assert t["unpriced"] == 1, bad

    def test_calibration_and_profit_can_disagree(self):
        # The whole reason both are printed: a perfectly calibrated board that loses.
        rows = [_r("win", 1.60, prob=58.0)] * 58 + [_r("loss", 1.60, prob=58.0)] * 42
        t = hx.tally(rows)
        assert t["residual"] == 0.0         # the model was exactly right
        assert t["units"] < 0               # and backing it still lost money


class TestTheFrozenPriceReachesTheFile:
    def _snap(self, **kw):
        base = {"name": "Grimsby", "league_id": "eng-l2", "line": 5, "kickoff":
                "2026-11-28T15:00:00+00:00", "opponent": "Crewe", "is_home": True,
                "price": 1.85, "book_name": "Bet365", "ev_at_freeze": 12.4,
                "value": 6, "result": "win", "support": {}}
        base.update(kw)
        return base

    def test_every_board_row_carries_the_price_it_was_frozen_at(self):
        for fn in (hx.streak_row, hx.mismatch_row,
                   hx.perfect_row):
            row = fn("2026-11-28", self._snap())
            assert row["price"] == 1.85, fn.__name__
            assert row["book"] == "Bet365", fn.__name__
            assert row["ev_at_freeze"] == 12.4, fn.__name__

    def test_a_row_frozen_before_prices_were_stored_is_blank_not_zero(self):
        row = hx.streak_row("2026-10-01", self._snap(
            price=None, book_name=None, ev_at_freeze=None))
        assert row["price"] is None and row["book"] is None
