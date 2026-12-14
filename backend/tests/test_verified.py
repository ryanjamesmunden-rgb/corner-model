"""The independent check, tested on the picks it was built to catch.

Every assertion here is a real row off the card. The module exists because the boards
rank by EV, EV is the model's opinion of the price, and when the model is wrong the
biggest numbers on the board are its biggest mistakes:

    Peterborough 6+ @ 2.20, EV +41%, model 64%  ->  4 of 19 away. 21%.
    Barnsley     6+ @ 2.22, EV +55%, model 70%  ->  8 of 19 home. 42%, needs 45%.

Both led the board. The ways this check could fail are the ways those rows get through:
grading the wrong side, calling a half-pass a pass, letting a four-game sample speak, or
ranking on EV again at the last step.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import verified  # noqa: E402


def g(won, conceded, home=True, gf=1, ga=1):
    return {"won": won, "conceded": conceded, "total": won + conceded,
            "home": home, "gf": gf, "ga": ga}


def games(values, home=True, conceded=4):
    """A venue run with these corner counts."""
    return [g(v, conceded, home) for v in values]


class TestTheRecordAtALine:
    def test_it_counts_games_that_reached_the_line(self):
        r = verified.record_at(games([6, 7, 5, 8, 4, 6, 9, 3]), 6)
        assert r["hits"] == 5 and r["games"] == 8 and r["pct"] == 62.5

    def test_a_sample_too_thin_to_read_says_so_rather_than_quoting_a_rate(self):
        r = verified.record_at(games([9, 9, 9, 8]), 6)
        assert r["thin"] is True and r["pct"] is None
        assert r["games"] == 4              # the count is still shown
        assert verified.MIN_GAMES == 6

    def test_the_line_itself_counts_as_reaching_it(self):
        assert verified.record_at(games([6] * 8), 6)["hits"] == 8

    def test_no_line_is_nothing_rather_than_a_crash(self):
        assert verified.record_at(games([6] * 8), None) is None


class TestBreakEven:
    def test_a_price_becomes_the_rate_it_has_to_beat(self):
        assert verified.break_even(2.00) == 50.0
        assert verified.break_even(1.67) == 59.9
        assert verified.break_even(1.25) == 80.0

    def test_a_blank_or_impossible_price_is_none(self):
        for bad in (None, 0, 1, -2, "1.80"):
            assert verified.break_even(bad) is None


class TestTheRowsThisWasBuiltToCatch:
    def test_PETERBOROUGH_the_board_said_plus_41_percent(self):
        # 4 of 19 away games reached 6+. The price needs 45.5%.
        away = games([4, 3, 5, 2, 6, 4, 3, 7, 2, 5, 4, 3, 6, 2, 4, 8, 3, 5, 4], home=False)
        leaky = games([7, 8, 6, 9, 5, 7, 6, 8], home=True, conceded=7)
        out = verified.check({"subject": "team", "line": 6, "price": 2.20, "ev": 41.5},
                             away, leaky)
        assert out["sides"][0]["hits"] == 4 and out["sides"][0]["games"] == 19
        assert out["sides"][0]["pct"] == 21.1
        assert out["break_even"] == 45.5
        assert out["passes"] is False
        assert out["margin"] < -20

    def test_MAN_CITY_the_one_that_should_pass(self):
        # 15 of 20 at home at 6+, price 1.67 needing 59.9%.
        # 15 of these 20 reach 6+, which is Man City's real home record at the line.
        home = games([6, 7, 8, 6, 9, 5, 7, 6, 10, 6, 4, 7, 8, 6, 3, 7, 5, 9, 2, 6])
        opp = [g(3, 6, home=False) for _ in range(20)]
        out = verified.check({"subject": "team", "line": 6, "price": 1.67}, home, opp)
        assert out["sides"][0]["pct"] == 75.0
        assert out["passes"] is True
        assert out["margin"] > 14


class TestBothEndsHaveToClear:
    strong = games([7, 8, 6, 9, 7, 8, 6, 7])          # 8 of 8 at 6+
    solid = [g(2, 2, home=False) for _ in range(8)]   # concedes 6+ never

    def test_A_HALF_PASS_IS_A_FAIL(self):
        # The attacking side clearing while the defence does not is a bet with a hole in
        # it, and the hole is usually what settles it.
        out = verified.check({"subject": "team", "line": 6, "price": 1.80},
                             self.strong, self.solid)
        assert out["sides"][0]["pct"] == 100.0
        assert out["sides"][1]["pct"] == 0.0
        assert out["passes"] is False

    def test_the_verdict_is_the_weaker_end(self):
        leaky = [g(2, 7, home=False) for _ in range(8)]
        out = verified.check({"subject": "team", "line": 6, "price": 1.80},
                             self.strong, leaky)
        assert out["margin"] == round(100.0 - verified.break_even(1.80), 1)


class TestWhichSideIsBeingGraded:
    def test_an_opponent_rung_is_graded_on_the_opponent(self):
        # The subject's own corners are irrelevant to a bet on the other side's.
        # The subject wins nothing itself and ships plenty — so a bet on the OTHER
        # side's corners should sail through on both ends.
        quiet_subject = [g(1, 8) for _ in range(8)]
        busy_opponent = games([8, 9, 7, 8, 9, 7, 8, 9], home=False)
        out = verified.check({"subject": "opponent", "line": 6, "price": 2.00},
                             quiet_subject, busy_opponent)
        assert out["sides"][0]["pct"] == 100.0          # the opponent's own record
        assert out["passes"] is True

    def test_a_match_rung_is_graded_on_totals_at_both_ends(self):
        # Not one side's corners: the bet is the match, so both sides' match totals are
        # the only populations that bear on it.
        hi = [g(6, 6) for _ in range(10)]               # totals of 12
        lo = [g(2, 2, home=False) for _ in range(10)]   # totals of 4
        out = verified.check({"subject": "match", "line": 10, "price": 1.80}, hi, lo)
        assert out["sides"][0]["pct"] == 100.0
        assert out["sides"][1]["pct"] == 0.0
        assert out["passes"] is False


class TestTheBlowoutColumn:
    def test_a_side_that_stops_when_it_wins_big_is_visible(self):
        # Catanzaro: 4.0 corners in the seven home games they won by two or more.
        rows = ([g(1, 5, gf=3, ga=0), g(6, 4, gf=2, ga=0), g(2, 6, gf=4, ga=1)]
                + [g(7, 5, gf=1, ga=1) for _ in range(5)])
        b = verified.blowout(rows)
        assert b["games"] == 3
        assert b["own"] == 3.0
        assert b["own_other"] == 7.0        # the comparison, not a bare average

    def test_no_comfortable_wins_is_none_rather_than_a_zero(self):
        assert verified.blowout([g(5, 5, gf=1, ga=1)] * 6) is None


class TestRanking:
    def test_passes_lead_by_margin_then_unknowns_then_fails(self):
        rows = [
            {"name": "fail", "passes": False, "margin": -20.0, "ev": 55.0},
            {"name": "pass_small", "passes": True, "margin": 4.0, "ev": 6.0},
            {"name": "unknown", "passes": None, "margin": None, "ev": 40.0},
            {"name": "pass_big", "passes": True, "margin": 15.0, "ev": 11.0},
        ]
        assert [r["name"] for r in verified.rank(rows)] == [
            "pass_big", "pass_small", "unknown", "fail"]

    def test_IT_DOES_NOT_RANK_ON_EV(self):
        # Ranking on EV is what put a 21% record at the top of the board in the first
        # place. The two biggest EVs here are the fail and the unknown.
        rows = [
            {"name": "huge_ev_fail", "passes": False, "margin": -24.4, "ev": 48.2},
            {"name": "modest_ev_pass", "passes": True, "margin": 15.1, "ev": 11.9},
        ]
        assert verified.rank(rows)[0]["name"] == "modest_ev_pass"


class TestItReadsTheShapeTHE_DATABASE_ACTUALLY_STORES:
    """Caught in production on the first real call, and invisible until then.

    A match document stores `corners_for` / `corners_against`; the API's `recent`
    serializer renames them to `won` / `conceded` before they reach a browser. This
    module was written against the second shape — every test above uses it, and so did
    the offline run over downloaded fixture payloads — and the endpoint fed it the first.

    Every lookup missed. Every record came back 0/0. The card rendered sixty rows, all
    marked "thin", all with no verdict: not an error, not an empty screen, a verification
    that silently verified nothing. These tests use the RAW spelling on purpose.
    """

    def raw(self, cf, ca, home=True, gf=1, ga=1):
        """Exactly what db.teams stores in real_matches — no `won`, no `total`."""
        return {"corners_for": cf, "corners_against": ca, "home": home,
                "goals_for": gf, "goals_against": ga,
                "date": "2026-11-01T15:00:00+00:00", "opponent": "X"}

    def test_a_raw_document_produces_a_real_record(self):
        games = verified.venue_games([self.raw(7, 4) for _ in range(8)], True)
        r = verified.record_at(games, 6)
        assert r["games"] == 8 and r["hits"] == 8 and r["pct"] == 100.0
        assert r["thin"] is False

    def test_the_match_total_is_derived_when_the_raw_document_has_none(self):
        # The serializer computes `total`; the stored document does not carry it, so a
        # match-total check against raw documents found nothing at all.
        games = verified.venue_games([self.raw(6, 5) for _ in range(8)], True)
        assert verified.record_at(games, 11, "total")["hits"] == 8

    def test_the_blowout_column_reads_raw_goals_too(self):
        rows = [self.raw(2, 6, gf=3, ga=0) for _ in range(3)] + \
               [self.raw(8, 4, gf=1, ga=1) for _ in range(5)]
        b = verified.blowout(verified.venue_games(rows, True))
        assert b["games"] == 3 and b["own"] == 2.0 and b["own_other"] == 8.0

    def test_both_shapes_give_the_same_answer(self):
        # The same eight games, spelled each way, must not grade differently.
        raw = [self.raw(7, 4) for _ in range(8)]
        ser = [{"won": 7, "conceded": 4, "total": 11, "home": True, "gf": 1, "ga": 1}
               for _ in range(8)]
        a = verified.record_at(verified.venue_games(raw, True), 6)
        b = verified.record_at(verified.venue_games(ser, True), 6)
        assert a == b

    def test_the_venue_filter_survives_a_truthy_rather_than_boolean_home(self):
        # Some stored rows carry 1/0 rather than True/False.
        rows = [{"corners_for": 7, "corners_against": 4, "home": 1} for _ in range(8)]
        assert len(verified.venue_games(rows, True)) == 8
        assert verified.venue_games(rows, False) == []

    def test_an_end_to_end_check_on_raw_documents_reaches_a_verdict(self):
        # The whole point: a verdict, not "thin".
        home = verified.venue_games([self.raw(7, 3) for _ in range(10)], True)
        away = verified.venue_games([self.raw(2, 7, home=False) for _ in range(10)], False)
        out = verified.check({"subject": "team", "line": 6, "price": 1.80}, home, away)
        assert out["passes"] is True
        assert out["thin"] is False


class TestAnUnderIsACheckableClaimToo:
    """The record check in the claim's own direction.

    WHAT THIS UNBLOCKS. record_at counted `v >= line` and nothing else, which made the
    whole instrument overs-only. build_markets has priced `home_under`, `away_under` and
    `total_under` on every fixture since the ladder was widened, and not one of them
    could be strike-rate tested: on one board 180 under rungs cleared the EV floor with
    no way to ask how often either side had actually done it. The EV was never the
    missing piece — the evidence was.
    """

    # Long enough to clear MIN_GAMES, so `pct` is reported rather than withheld as thin.
    RUN = [2, 3, 4, 7, 9, 1, 6, 4, 5, 2]         # six under 5, four at 5 or more

    def test_an_under_counts_the_games_that_stayed_below_the_line(self):
        r = verified.record_at(games(self.RUN), 5, "won", "under")
        assert (r["hits"], r["games"]) == (6, 10)
        assert r["pct"] == 60.0

    def test_over_is_still_the_default_for_every_caller_that_predates_this(self):
        r = verified.record_at(games(self.RUN), 5, "won")
        assert (r["hits"], r["games"]) == (4, 10)

    def test_the_two_directions_are_exact_complements(self):
        # The property worth having: a reader seeing both halves of a market can tell
        # the pair is consistent, because they sum to the games played.
        gs = games([1, 4, 5, 5, 6, 11])
        for line in (3, 5, 6, 12):
            over = verified.record_at(gs, line, "won", "over")
            under = verified.record_at(gs, line, "won", "under")
            assert over["hits"] + under["hits"] == over["games"] == under["games"]
            assert round(over["pct"] + under["pct"], 1) == 100.0

    def test_a_thin_record_is_still_thin_in_either_direction(self):
        # Too few games to judge is a property of the sample, not of the direction.
        gs = games([2, 9])
        for d in ("over", "under"):
            assert verified.record_at(gs, 5, "won", d)["thin"] is True
            assert verified.record_at(gs, 5, "won", d)["pct"] is None

    def test_check_grades_an_under_against_both_ends(self):
        # A side that rarely reaches 5, meeting a defence that rarely concedes 5.
        team = games([1, 2, 2, 3, 4, 4, 6], conceded=2)
        opp = games([1, 1, 2, 3, 3, 4, 8], conceded=2)
        row = verified.check({"subject": "team", "direction": "under", "line": 5,
                              "price": 1.80}, team, opp)
        assert row["break_even"] == 55.6
        # Six of seven stayed under 5; the opponent conceded under 5 in all seven.
        assert [s["hits"] for s in row["sides"]] == [6, 7]
        assert row["passes"] is True

    def test_and_the_over_on_the_same_games_fails_where_the_under_passes(self):
        team = games([1, 2, 2, 3, 4, 4, 6], conceded=2)
        opp = games([1, 1, 2, 3, 3, 4, 8], conceded=2)
        rung = {"subject": "team", "line": 5, "price": 1.80}
        assert verified.check({**rung, "direction": "under"}, team, opp)["passes"] is True
        assert verified.check({**rung, "direction": "over"}, team, opp)["passes"] is False


class TestTheTopStakeFloor:
    """Written after Blackpool 6+ @2.85 topped a board at +31.6pp and got 3 corners.

    The margin is measured against break-even, and break-even falls as the price
    lengthens, so margin alone ranks partly on price. Over one board's 109 rungs the
    correlation of price with the weaker end's record was r = -0.76 while price with
    margin was only r = -0.26. The absolute floor is what the margin cannot say.
    """

    def test_blackpool_clears_the_margin_and_still_is_not_a_top_stake(self):
        # 7/10 own, 6/9 opponent concedes, @2.85 needs 35.1%. Margin +31.6pp.
        assert verified.stake_tier(66.7, 70.0, 31.6) == "standard"

    def test_start_and_basel_keep_it(self):
        # Start 5+ @2.05: 10/11 own, 7/9 opponent. Basel 4+ @1.73: 8/10 both ends.
        assert verified.stake_tier(77.8, 90.9, 29.0) == "top"
        assert verified.stake_tier(80.0, 80.0, 22.2) == "top"

    def test_a_lopsided_pair_is_not_a_top_stake_however_good_one_end_is(self):
        # 100% at one end cannot carry a 50% end: the hole is what settles it.
        assert verified.stake_tier(50.0, 100.0, 20.0) == "standard"

    def test_the_weak_floor_is_inclusive_at_seventy(self):
        assert verified.stake_tier(70.0, 70.0, 5.0) == "top"
        assert verified.stake_tier(69.9, 90.0, 5.0) == "standard"

    def test_both_ends_must_also_clear_sixty(self):
        # Weak end fine, other end below 60 -> not top. (min() of the two is the test,
        # so this is the case where the "weaker" end by record is still above 60.)
        assert verified.stake_tier(59.9, 59.9, 10.0) == "standard"

    def test_a_failing_margin_is_no_stake_at_all_even_with_a_great_record(self):
        # 90% record against a price needing 95% is not a small bet, it is not a bet.
        assert verified.stake_tier(90.0, 95.0, -5.0) == "none"

    def test_an_unknown_record_is_no_stake_rather_than_a_smaller_one(self):
        assert verified.stake_tier(None, None, None) == "none"
        assert verified.stake_tier(80.0, None, 20.0) == "none"

    def test_check_attaches_the_tier_and_both_ends(self):
        team = games([7, 8, 6, 9, 7, 8, 6, 7, 9, 8], conceded=6)
        opp = games([3, 3, 3, 3, 3, 3, 3, 3, 3, 3], conceded=7, home=False)
        row = verified.check({"subject": "team", "line": 6, "price": 1.80}, team, opp)
        assert row["weak_pct"] == 100.0 and row["strong_pct"] == 100.0
        assert row["stake_tier"] == "top"

    def test_rank_puts_a_top_stake_above_a_bigger_margin_that_is_not_one(self):
        blackpool = {"passes": True, "margin": 31.6, "stake_tier": "standard"}
        start = {"passes": True, "margin": 29.0, "stake_tier": "top"}
        assert verified.rank([blackpool, start]) == [start, blackpool]

    def test_and_margin_still_orders_within_a_tier(self):
        a = {"passes": True, "margin": 29.0, "stake_tier": "top"}
        b = {"passes": True, "margin": 22.2, "stake_tier": "top"}
        assert verified.rank([b, a]) == [a, b]
