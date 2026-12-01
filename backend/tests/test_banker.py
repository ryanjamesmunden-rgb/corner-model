"""The bet of the day, tested on the ways it would quietly become a bad one.

Every assertion here is a failure mode seen on the live board while this was being built,
not an invented edge case:

    Sheffield Wednesday 5+, 6+ and 7+ were the three best legs on the card, in one match.
    Pairing the top two sells a double whose second leg cannot win unless the first has.

    Ranking the pairs on edge produced a +118% double off Remo 6+ at 2.75 and Peterborough
    6+ at 2.40 — the row verified.py exists to reject.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import banker  # noqa: E402


def leg(fid, price, margin, own=75.0, opp=75.0, ev=10.0, about="Team", label="5+",
        passes=True):
    return {"fixture_id": fid, "price": price, "margin": margin, "passes": passes,
            "ev": ev, "about": about, "label": label, "home_name": "H", "away_name": "A",
            "sides": [{"label": "own record", "pct": own},
                      {"label": "opponent concedes", "pct": opp}]}


class TestWhatCanBePaired:
    def test_TWO_RUNGS_OF_THE_SAME_GAME_ARE_ONE_BET(self):
        # The failure this module was written around. Both legs are excellent and pairing
        # them sells a double that settles like a single.
        rows = [leg("f1", 1.77, 20.0, label="5+"), leg("f1", 2.35, 19.0, label="6+")]
        assert banker.build(rows) is None

    def test_a_team_line_and_its_own_match_total_are_also_one_bet(self):
        # Not obviously the same bet, and far too close to sell as a double: the corners
        # settling one are a subset of the corners settling the other.
        rows = [leg("f1", 1.70, 20.0, about="Barnsley", label="6+"),
                leg("f1", 1.80, 19.0, about="the match", label="11+")]
        assert banker.build(rows) is None

    def test_two_different_fixtures_pair(self):
        out = banker.build([leg("f1", 1.77, 20.0), leg("f2", 1.75, 18.0)])
        assert out is not None
        assert {l["fixture_id"] for l in out["legs"]} == {"f1", "f2"}
        assert out["odds"] == 3.1


class TestItNeverRanksOnEdge:
    def test_THE_BIGGEST_EDGE_LOSES_TO_THE_BETTER_RECORD(self):
        # Peterborough 6+ at 2.40 carried EV +87% on the live board and a record that
        # barely clears. A sort that can see `ev` picks it; this one cannot.
        huge_ev = leg("f9", 2.40, 6.0, own=46.0, opp=46.0, ev=87.0, about="Peterborough")
        solid = leg("f2", 1.75, 18.0, own=75.0, opp=75.0, ev=8.0)
        other = leg("f3", 1.77, 17.0, own=75.0, opp=76.0, ev=7.0)
        out = banker.build([huge_ev, solid, other])
        assert {l["about"] for l in out["legs"]} == {"Team"}
        assert "Peterborough" not in {l["about"] for l in out["legs"]}

    def test_the_weaker_leg_is_the_verdict(self):
        # A pair carried by one outstanding leg must lose to a pair that is even.
        #
        # WHAT THIS CAN AND CANNOT ASSERT. f1 (margin 40) paired with f3 (16) has the same
        # weakest leg as f3 with f4, so the rule is indifferent between them and pinning
        # which one comes back would be pinning the iteration order rather than the rule.
        # What the rule does guarantee is that f2 — the leg that drags a pair down to 6 —
        # never reaches the card while a 16 is available.
        out = banker.build([leg("f1", 1.70, 40.0), leg("f2", 1.70, 6.0),
                            leg("f3", 1.70, 16.0), leg("f4", 1.70, 16.0)])
        assert out["margin"] == 16.0
        assert "f2" not in {l["fixture_id"] for l in out["legs"]}


class TestThePriceBand:
    def test_below_the_floor_is_not_a_banker(self):
        assert banker.build([leg("f1", 1.30, 20.0), leg("f2", 1.40, 20.0)]) is None

    def test_above_the_ceiling_is_a_punt_wearing_the_name(self):
        assert banker.build([leg("f1", 2.60, 20.0), leg("f2", 2.60, 20.0)]) is None

    def test_a_pair_inside_the_band_is_taken_even_when_a_better_record_sits_outside(self):
        # The band is a hard constraint, not a preference: the product is a price.
        out = banker.build([leg("f1", 4.00, 30.0), leg("f2", 4.00, 30.0),
                            leg("f3", 1.70, 9.0), leg("f4", 1.70, 9.0)])
        assert out is not None and out["odds"] == 2.89


class TestWhatIsRefused:
    def test_a_rung_that_fails_its_record_is_never_a_leg(self):
        rows = [leg("f1", 1.77, -4.0, passes=False), leg("f2", 1.75, 18.0)]
        assert banker.build(rows) is None

    def test_an_unknown_is_refused_here_even_though_check_allows_it(self):
        # `passes is None` means nobody has enough games to judge. verified.py is right not
        # to call that a rejection; a bet of the day on the front page is a different job.
        rows = [leg("f1", 1.77, None, passes=None), leg("f2", 1.75, 18.0)]
        assert banker.build(rows) is None

    def test_a_thin_leg_cannot_carry_the_card(self):
        thin = leg("f1", 1.77, 18.0)
        thin["sides"] = [{"label": "own record", "pct": 75.0},
                         {"label": "opponent concedes", "pct": None}]
        assert banker.build([thin, leg("f2", 1.75, 18.0)]) is None

    def test_a_bare_margin_is_not_enough_on_its_own(self):
        assert banker.build([leg("f1", 1.77, 2.0), leg("f2", 1.75, 2.0)]) is None

    def test_NO_BANKER_IS_AN_ANSWER(self):
        assert banker.build([]) is None
        assert banker.build([leg("f1", 1.77, 18.0)]) is None


class TestWhatItReports:
    def test_it_states_the_records_as_a_product_and_never_as_a_chance(self):
        out = banker.build([leg("f1", 1.77, 18.0, own=80.0, opp=75.0),
                            leg("f2", 1.75, 18.0, own=75.0, opp=76.0)])
        # 0.75 * 0.75 — each leg contributes its WEAKER end, as check() does.
        assert out["records_imply"] == 56.2
        assert "probability" not in out and "prob" not in out

    def test_break_even_is_the_rate_the_combined_price_needs(self):
        out = banker.build([leg("f1", 2.00, 18.0), leg("f2", 1.50, 18.0)])
        assert out["odds"] == 3.0
        assert out["break_even"] == 33.3

    def test_every_leg_carries_its_own_evidence(self):
        out = banker.build([leg("f1", 1.77, 18.0), leg("f2", 1.75, 18.0)])
        for l in out["legs"]:
            assert l["record"] == 75.0
            assert len(l["sides"]) == 2
            assert l["price"] and l["margin"]


class TestSettlingThePair:
    """A double settled the way a bookmaker settles one, not a simplification of it."""

    def r(self, result, price=1.75):
        return {"result": result, "price": price}

    def test_both_legs_win(self):
        out = banker.settle([self.r("win", 1.77), self.r("win", 1.75)])
        assert out["result"] == "win"
        assert out["returns"] == 3.1          # 1.77 * 1.75

    def test_A_LOST_LEG_SETTLES_IT_NOW_even_with_the_other_still_to_play(self):
        # Waiting would leave a dead bet in `pending` and flatter every rate computed
        # over settled rows — the slow version of counting the survivors.
        out = banker.settle([self.r("loss"), self.r("pending")])
        assert out["result"] == "loss" and out["returns"] == 0.0

    def test_a_void_leg_reduces_it_to_a_single_AT_THE_SURVIVOR_S_PRICE(self):
        # The flattering bug would be paying the full 3.10 here. Nobody received that.
        out = banker.settle([self.r("void", 1.77), self.r("win", 1.75)])
        assert out["result"] == "win"
        assert out["returns"] == 1.75
        assert out["voided"] == 1

    def test_a_void_leg_does_not_rescue_a_losing_one(self):
        out = banker.settle([self.r("void"), self.r("loss")])
        assert out["result"] == "loss" and out["returns"] == 0.0

    def test_both_void_returns_the_stake(self):
        out = banker.settle([self.r("void"), self.r("void")])
        assert out["result"] == "void"
        assert out["returns"] == 1.0          # stake back, not 0.0 and not the odds

    def test_a_void_plus_a_pending_is_still_pending(self):
        assert banker.settle([self.r("void"), self.r("pending")])["result"] == "pending"

    def test_one_win_and_one_pending_is_pending(self):
        out = banker.settle([self.r("win"), self.r("pending")])
        assert out["result"] == "pending" and out["returns"] is None

    def test_a_WIN_WITH_NO_PRICE_reports_no_return_rather_than_inventing_one(self):
        # This is the only record in the repo carrying units; a made-up price here is a
        # made-up number in it.
        out = banker.settle([self.r("win", None), self.r("win", 1.75)])
        assert out["result"] == "win" and out["returns"] is None

    def test_nothing_to_settle_is_pending(self):
        assert banker.settle([])["result"] == "pending"
