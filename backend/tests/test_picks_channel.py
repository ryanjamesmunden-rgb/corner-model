"""The picks card: stricter than the +EV card, and short enough to track.

The point of these is the two rules this tier ADDS. Everything else — the price band,
the edge floor, both record floors — belongs to daily_card and is tested there; what is
checked here is that this module inherits them rather than restating them, that a ladder
on one fixture collapses to one bet, and that the ranking is on margin and not EV.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import daily_card as dc  # noqa: E402
import picks_channel as pc  # noqa: E402


def rung(fixture="f1", market="home_6", price=2.00, ev=20.0, group="home",
         weak=80, strong=90, about="Someone", line=6, prob=None):
    """A board row shaped the way /verified hands them over.

    `prob` is the MODEL's probability as a percentage, which is what daily_card.margin
    reads. It defaults to the weaker end's record so a fixture that says nothing about
    the model reads as the model agreeing with the record — the ordinary case, and the
    one where a test about the record floor is not also secretly a test about margin.
    """
    return {
        "fixture_id": fixture, "market_key": market, "price": price, "ev": ev,
        "group": group, "about": about, "label": f"{line}+", "line": line,
        "prob": float(weak if prob is None else prob),
        "sides": [{"hits": weak, "games": 100}, {"hits": strong, "games": 100}],
    }


class TestItInheritsTheCardsRules:
    def test_a_rung_the_card_refuses_is_refused_here(self):
        # Price band, edge floor and record floors all come from daily_card.qualifies.
        # If this module ever grows its own copy of 1.60, this is the test that breaks.
        for bad in [
            rung(price=1.50),                 # under MIN_ODDS
            rung(price=3.00),                 # over MAX_ODDS, where the losses were
            rung(ev=1.0),                     # under MIN_EV
            rung(group="home_under"),         # not gradeable, so not postable
            rung(weak=50),                    # under MIN_RECORD_WEAK
        ]:
            assert dc.qualifies(bad) is False
            assert pc.eligible(bad) is False

    def test_the_bands_are_the_cards_own_objects_not_copies(self):
        # Reading the constants through daily_card is the whole guard. A literal here
        # would pass every other test in this file and silently diverge.
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "picks_channel.py")).read()
        for restated in ["MIN_ODDS =", "MAX_ODDS =", "MIN_EV =", "MIN_RECORD_WEAK ="]:
            assert restated not in src, f"{restated} must come from daily_card, not be restated"

    def test_a_rung_with_no_record_is_refused(self):
        # Unknown is refused, not waved through — daily_card's rule, inherited.
        bare = rung()
        bare.pop("sides")
        assert pc.eligible(bare) is False


class TestTheMarginFloor:
    def test_a_qualifying_rung_below_the_floor_is_left_off(self):
        # Clears everything the card asks — 1.80 is in the band, +20% EV, and a 72%
        # weaker end is over MIN_RECORD_WEAK — but 1.80 needs 55.6% and the model only
        # calls it 58%, so the margin is +2.4pp and this tier refuses it.
        thin = rung(price=1.80, weak=72, strong=95, prob=58)
        assert dc.qualifies(thin) is True
        assert pc.eligible(thin) is False

    def test_a_rung_above_the_floor_is_kept(self):
        fat = rung(price=1.80, weak=80, strong=90)     # needs 55.6%, lands 80% -> +24pp
        assert pc.eligible(fat) is True

    def test_the_floor_is_stated_as_a_judgement_not_an_optimum(self):
        # The module must not grow a claim it cannot support. The price band has settled
        # evidence behind it; this number does not, and the docstring has to keep saying
        # so until a month of logged picks replaces it.
        doc = pc.__doc__ or ""
        assert "judgement" in doc
        assert "not a measured optimum" in doc


class TestOneBetPerGame:
    def test_a_ladder_on_one_fixture_becomes_a_single_pick(self):
        # Casa Pia 3+, 4+, 5+, 6+ is four lines and one opinion. A tracked card that
        # reported four results from it would turn one bad read into four losses.
        ladder = [
            rung(market="home_3", price=1.62, weak=75, strong=85, line=3),
            rung(market="home_4", price=1.90, weak=78, strong=88, line=4),
            rung(market="home_5", price=2.30, weak=72, strong=82, line=5),
            rung(market="home_6", price=2.45, weak=71, strong=80, line=6),
        ]
        picks = pc.select(ladder)
        assert len(picks) == 1

    def test_it_keeps_the_biggest_margin_from_the_ladder(self):
        ladder = [
            rung(market="small", price=1.70, weak=62, strong=80),   # needs 58.8 -> +3.2
            rung(market="big", price=1.70, weak=85, strong=90),     # needs 58.8 -> +26.2
        ]
        assert pc.select(ladder)[0]["market_key"] == "big"

    def test_different_fixtures_both_survive(self):
        two = [rung(fixture="a"), rung(fixture="b", market="away_5")]
        assert len({p["fixture_id"] for p in pc.select(two)}) == 2

    def test_a_tie_on_margin_takes_the_shorter_price(self):
        # Deterministic because this list is both posted AND written to the ledger: two
        # runs of one board must produce the same card or the idempotency key stops
        # protecting anything.
        a = rung(market="long", price=2.00, weak=90, strong=90)     # needs 50 -> +40
        b = rung(market="short", price=1.67, weak=100, strong=100)  # needs 59.9 -> +40.1
        first = pc.select([a, b])[0]["market_key"]
        assert pc.select([b, a])[0]["market_key"] == first


class TestTheRanking:
    def test_it_ranks_on_margin_and_not_on_ev(self):
        # The owner's standing rule, and the reason /verified exists: EV is the model's
        # opinion of the price, so ranking by it puts the model's worst mistakes on top.
        huge_ev_thin_record = rung(fixture="x", price=2.40, ev=99.0, weak=75, strong=80)
        modest_ev_fat_record = rung(fixture="y", price=1.70, ev=6.0, weak=95, strong=99)
        order = [p["fixture_id"] for p in pc.select([huge_ev_thin_record, modest_ev_fat_record])]
        assert order[0] == "y", "margin ranks first, EV does not"

    def test_the_card_is_capped(self):
        many = [rung(fixture=f"f{i}", weak=90, strong=95) for i in range(20)]
        assert len(pc.select(many)) == pc.MAX_PICKS_PER_DAY
        assert pc.MAX_PICKS_PER_DAY <= 5, "the whole point is that it is short"

    def test_the_cap_takes_the_best_and_not_the_first(self):
        rows = [rung(fixture=f"f{i}", price=1.80, weak=56 + i * 4, strong=99)
                for i in range(10)]
        picks = pc.select(rows, cap=3)
        margins = [dc.margin(p) for p in picks]
        assert margins == sorted(margins, reverse=True)
        assert margins[0] == max(dc.margin(r) for r in rows if pc.eligible(r))


class TestStakes:
    def test_the_spread_is_shallow(self):
        # After a losing 5u the owner's instruction was that the big stake is for when
        # the context is amazing, not when a number is big. This function cannot see
        # context, so it must not claim to.
        stakes = {pc.stake_of(rung(price=1.80, weak=w, strong=99))
                  for w in (56, 60, 70, 80, 90, 100)}
        assert max(stakes) <= 2.0, "nothing on this card stakes like a banker"
        assert min(stakes) >= 1.0

    def test_a_wider_margin_stakes_more(self):
        small = rung(price=1.80, weak=62, strong=99)    # +6.4pp -> below the floor
        mid = rung(price=1.80, weak=72, strong=99)      # +16.4pp
        big = rung(price=1.80, weak=80, strong=99)      # +24.4pp
        assert pc.stake_of(big) > pc.stake_of(mid) > pc.stake_of(small)


class TestTheCardAsPosted:
    def test_nothing_clearing_says_so_out_loud(self):
        # A channel that always finds something is not filtering, and the empty day is
        # the sentence that makes the strictness believable.
        assert "No picks today" in pc.render([rung(price=1.50)])

    def test_a_pick_carries_its_record_its_break_even_and_its_margin(self):
        out = pc.render([rung(fixture="f9", price=1.80, weak=80, strong=90)])
        assert "[1.80]" in out
        assert "Lands 80%" in out
        assert "needs 56%" in out
        assert "+24.4pp" in out
        assert "thecornermodel.com/fixture/f9" in out

    def test_it_totals_the_stake(self):
        out = pc.render([rung(fixture="a", price=1.80, weak=80, strong=90),
                         rung(fixture="b", price=1.80, weak=75, strong=90)])
        assert "2 pick(s)" in out
        assert "u staked" in out

    def test_the_recap_marks_each_pick(self):
        r = rung(fixture="f9", market="home_6", price=1.80, weak=80, strong=90)
        out = pc.render([r], results={"f9-home_6": "win"})
        assert "✅" in out

    def test_the_recap_and_the_card_are_the_same_layout(self):
        # So a reader can hold them side by side, which is the only way a record posted
        # in a chat app is checkable.
        r = rung(fixture="f9", market="home_6", price=1.80, weak=80, strong=90)
        before = pc.render([r])
        after = pc.render([r], results={"f9-home_6": "win"})
        assert after.replace(" ✅", "") == before


def test_the_ledger_channel_is_its_own():
    # So the picks card's record can be read apart from the EV card's and from anything
    # logged by hand. A shared channel would make the strict card's numbers unprovable.
    assert pc.CHANNEL == "picks"
    assert pc.CHANNEL != "ev"


class TestTheLedgerRows:
    """What goes in the record has to be the list that went out, in the shape the
    endpoint maps from."""

    def test_every_posted_pick_becomes_exactly_one_row(self):
        # The invariant the EV card's workflow asserts: nothing goes out unlogged and
        # nothing is logged that did not go out.
        rows = [rung(fixture=f"f{i}", weak=90, strong=95) for i in range(8)]
        picks = pc.select(rows)
        assert len(pc.bodies(picks, "2026-12-27")) == len(picks)

    def test_the_row_carries_what_settlement_maps_from(self):
        r = rung(fixture="f9", market="home_6", price=1.80, weak=80, strong=90, line=6)
        r["home_name"], r["away_name"] = "Hearts", "Hibs"
        r["league_id"], r["kickoff"] = "sco-pl", "2026-12-27T12:00:00Z"
        body = pc.bodies([r], "2026-12-27")[0]
        assert body["market_key"] == "home_6"
        assert body["fixture_id"] == "f9"
        assert body["league_id"] == "sco-pl"
        assert body["home"] == "Hearts" and body["away"] == "Hibs"
        assert body["plus"] == 6
        assert body["price"] == 1.80
        assert body["day"] == "2026-12-27"

    def test_it_matches_the_ev_cards_shape_field_for_field(self):
        # /api/picks/card maps these with value_pick_market. A row that is NEARLY the
        # right shape settles nearly correctly, which is worse than not settling — so
        # the keys are pinned against the card's own builder rather than described.
        g = {"fixture_id": "f1", "league_id": "l", "home": "H", "away": "A",
             "kickoff": "2026-12-27T12:00:00Z",
             "rungs": [rung(fixture="f1", price=1.80, weak=80, strong=90)]}
        ev_keys = set(dc.pick_bodies("2026-12-27", [g])[0])
        r = rung(fixture="f1", price=1.80, weak=80, strong=90)
        r["home"], r["away"], r["league_id"] = "H", "A", "l"
        mine = set(pc.bodies([r], "2026-12-27")[0])
        assert ev_keys - mine == set(), f"missing what the EV card carries: {ev_keys - mine}"
        # The one deliberate addition, and why.
        assert mine - ev_keys == {"stake"}

    def test_the_stake_is_recorded_so_a_pl_can_be_published(self):
        # A ledger that records the bet but not the size can publish a strike rate and
        # cannot publish a P/L, which is the only number this channel is selling.
        r = rung(price=1.80, weak=80, strong=90)
        assert pc.bodies([r], "2026-12-27")[0]["stake"] == pc.stake_of(r)

    def test_it_reads_the_boards_own_team_field_names(self):
        # /verified says home_name/away_name; the card's games say home/away. Reading
        # only one of them is how every row lands with an empty team name.
        r = rung(price=1.80, weak=80, strong=90)
        r["home_name"], r["away_name"] = "Cesena", "Pisa"
        assert pc.bodies([r], "2026-12-27")[0]["home"] == "Cesena"


class TestThePickNamesItsGame:
    """A price attached to no match is useless in a chat app."""

    def test_the_fixture_is_on_the_card(self):
        r = rung(fixture="f1", price=1.80, weak=80, strong=90)
        r["home_name"], r["away_name"] = "Cesena", "Pisa"
        out = pc.render([r])
        assert "Cesena v Pisa" in out

    def test_three_match_totals_are_told_apart(self):
        # The first card this produced was three "10+ the match" lines in a row. Without
        # the fixture on each one they are the same message three times.
        rows = []
        for i, (h, a) in enumerate([("Cesena", "Pisa"), ("Celtic", "Motherwell"),
                                    ("Stevenage", "Reading")]):
            r = rung(fixture=f"f{i}", market="total_over_9.5", group="total",
                     price=1.80, weak=80 + i, strong=95, line=10)
            r["home_name"], r["away_name"] = h, a
            rows.append(r)
        out = pc.render(rows)
        for name in ("Cesena v Pisa", "Celtic v Motherwell", "Stevenage v Reading"):
            assert name in out

    def test_the_kick_off_time_is_shown_when_known(self):
        r = rung(fixture="f1", price=1.80, weak=80, strong=90)
        r["home_name"], r["away_name"] = "Hearts", "Hibs"
        r["kickoff"] = "2026-12-27T12:00:00+00:00"
        assert "@ " in pc.render([r])

    def test_a_missing_kick_off_does_not_break_the_card(self):
        r = rung(fixture="f1", price=1.80, weak=80, strong=90)
        r["home_name"], r["away_name"] = "Hearts", "Hibs"
        out = pc.render([r])
        assert "Hearts v Hibs" in out
        assert "@ None" not in out

    def test_the_country_is_a_flag_and_not_its_name(self):
        # It printed "Italy Cesena v Pisa". country_of returns the COUNTRY; the flag is
        # a lookup in dc.FLAGS, which every other post on this account does.
        r = rung(fixture="f1", price=1.80, weak=80, strong=90)
        r["home_name"], r["away_name"], r["league_id"] = "Cesena", "Pisa", "ita-sb"
        out = pc.render([r])
        assert "Italy" not in out
        assert dc.FLAGS.get(dc.country_of(r), "⚽") in out

    def test_an_unmapped_league_degrades_to_a_ball(self):
        r = rung(fixture="f1", price=1.80, weak=80, strong=90)
        r["home_name"], r["away_name"], r["league_id"] = "A", "B", "zz-unknown-999"
        assert "⚽" in pc.render([r])
