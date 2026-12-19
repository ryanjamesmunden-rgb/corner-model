"""The day's post: what qualifies, which ten games survive, and how it reads.

THE TWO THINGS THAT MATTER HERE are the cap and the ranking, and they pull in opposite
directions on purpose. The cap exists because the person settling the record cannot track
forty bets a day, so a day that would post more has to lose some; the ranking decides
which, and it must not be EV, because EV grows with the price and would fill the ten with
the longest rung on every ladder. verified.rank makes the same argument from the other end
("the board already sorts by EV and that is what put a 21% record at the top of it").

The ladder in these tests is the real one from Monday 30 November, the day the layout was
specified, because it contains the exact pair that separates the two rankings: Casa Pia 3+
at 1.62/+18.6% and Casa Pia 6+ at 6.20/+58.1%. EV puts the 6.20 first. Margin puts the
1.62 first. Only one of those is the bet somebody would actually back.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import daily_card  # noqa: E402


def sides(weak=80, strong=80):
    """Two record ends as the verified board attaches them, as whole percentages."""
    return [{"label": "own record", "hits": int(round(weak / 10)), "games": 10},
            {"label": "opponent concedes", "hits": int(round(strong / 10)), "games": 10}]


def rung(group, line, price, ev, prob, fair=None, key=None, record=None):
    """`record` defaults to a pair that CLEARS the floor, so the tests either side of
    this helper keep testing what they were written to test — price, edge, the caps and
    the layout — rather than all failing on a rule none of them is about. The floor has
    its own tests, where the record is set deliberately."""
    return {"key": key or f"{group}_over_{line}", "group": group, "line": line,
            "book_odds": price, "ev": ev, "prob": prob,
            "sides": record if record is not None else sides(),
            "fair_odds": fair if fair is not None else round(100.0 / prob, 2)}


def fixture(fid, home, away, league, country, kickoff, rungs):
    return {"fixture_id": fid, "home_name": home, "away_name": away,
            "league_name": league, "country": country, "kickoff": kickoff,
            "ladder": rungs, "status": "ok"}


# The real Casa Pia ladder, 30 Nov.
CASA_PIA = [rung("home", 2.5, 1.62, 18.6, 73.0, 1.37),
            rung("home", 3.5, 2.30, 28.3, 56.0, 1.79),
            rung("home", 4.5, 3.75, 46.6, 39.0, 2.56),
            rung("home", 5.5, 6.20, 58.1, 26.0, 3.93)]


class TestTheStrictCriteria:
    def test_a_price_below_the_floor_is_out(self):
        assert not daily_card.qualifies(rung("home", 3.5, 1.55, 20.0, 70.0))
        assert daily_card.qualifies(rung("home", 3.5, 1.60, 20.0, 70.0))

    def test_a_thin_edge_is_out_even_at_a_good_price(self):
        # Ham-Kam 4+ at 1.80 for +0.8% was on the specified example and does not clear
        # the 5% floor that was chosen for this card.
        assert not daily_card.qualifies(rung("away", 3.5, 1.80, 0.8, 56.0))

    def test_an_ungradeable_rung_is_out_however_good_it_looks(self):
        # Same rule as bot_cards.POSTABLE_GROUPS, and for the same reason: this card is
        # built to be settled later, so a claim that can never settle must not be on it.
        for group in ("home_under", "away_under", "total_under", "both"):
            assert not daily_card.qualifies(rung(group, 2.5, 3.21, 82.5, 57.0))

    def test_a_match_total_is_in(self):
        assert daily_card.qualifies(rung("total", 9.5, 1.75, 16.5, 66.7))


class TestMarginNotEv:
    def test_margin_is_the_edge_in_probability_points(self):
        # 1.62 needs 61.7% to break even; the model says 73%.
        assert daily_card.margin(rung("home", 2.5, 1.62, 18.6, 73.0)) == pytest.approx(11.3, abs=0.1)

    def test_the_short_price_outranks_the_long_one_on_the_same_ladder(self):
        short, long_ = CASA_PIA[0], CASA_PIA[-1]
        assert long_["ev"] > short["ev"]                      # EV says back the 6.20
        assert daily_card.margin(short) > daily_card.margin(long_)   # margin says otherwise

    def test_margin_equals_ev_over_price_which_is_why_it_is_not_ev(self):
        # Stated as an identity because it is the whole argument for the ranking: the two
        # orders differ by exactly a factor of the price.
        #
        # EV IS DERIVED FROM `prob` HERE RATHER THAN READ OFF THE ROW. The published EVs
        # on CASA_PIA come from the board's full-precision probability and the `prob`
        # field is rounded to a whole percent, so `ev / price` and `prob - 100/price`
        # disagree in the second decimal on real data. That is rounding, not a different
        # quantity — asserting the identity against the row's own EV would be asserting
        # that two roundings agree, which is a test of nothing.
        for r in CASA_PIA:
            ev_from_prob = (r["prob"] / 100.0 * r["book_odds"] - 1) * 100
            assert daily_card.margin(r) == pytest.approx(ev_from_prob / r["book_odds"],
                                                         abs=0.01)

    def test_an_unmeasurable_rung_ranks_last_rather_than_first(self):
        assert daily_card.margin({"book_odds": 2.0}) is None
        assert daily_card.margin({"prob": 50.0}) is None


class TestTenGamesADay:
    @staticmethod
    def _day(n, hour_start=12):
        return [fixture(f"f{i}", f"H{i}", f"A{i}", "Serie B", "Italy",
                        f"2026-11-30T{hour_start + i:02d}:00:00+00:00",
                        [rung("home", 3.5, 2.00, 10.0 + i, 55.0 + i)])
                for i in range(n)]

    def test_a_quiet_day_keeps_everything(self):
        out = daily_card.select(self._day(4))
        assert len(out) == 1 and len(out[0][1]) == 4

    def test_a_busy_day_is_capped(self):
        out = daily_card.select(self._day(18, hour_start=1))
        assert len(out[0][1]) == daily_card.MAX_GAMES_PER_DAY == 10

    def test_the_games_kept_are_the_best_ones_not_the_first_ten(self):
        games = self._day(14, hour_start=1)
        kept = {g["fixture_id"] for g in daily_card.select(games)[0][1]}
        # prob rises with i, so the last ten indices carry the biggest margins.
        assert kept == {f"f{i}" for i in range(4, 14)}

    def test_but_they_are_printed_in_kick_off_order(self):
        kept = daily_card.select(self._day(14, hour_start=1))[0][1]
        times = [g["kickoff"] for g in kept]
        assert times == sorted(times)

    def test_a_game_with_one_strong_line_beats_a_game_with_four_weak_ones(self):
        strong = fixture("strong", "S", "T", "Serie A", "Italy",
                         "2026-11-30T15:00:00+00:00",
                         [rung("home", 2.5, 1.62, 18.6, 73.0)])
        weak = fixture("weak", "W", "X", "Serie A", "Italy",
                       "2026-11-30T15:00:00+00:00",
                       [rung("home", l, 2.00, 6.0, 53.0) for l in (2.5, 3.5, 4.5, 5.5)])
        kept = daily_card.select([weak, strong], max_games=1)[0][1]
        assert [g["fixture_id"] for g in kept] == ["strong"]

    def test_days_are_separated_and_capped_independently(self):
        rows = (self._day(12, hour_start=1)
                + [fixture("next", "N", "M", "Serie A", "Italy",
                           "2026-12-01T15:00:00+00:00",
                           [rung("home", 3.5, 2.00, 10.0, 55.0)])])
        out = daily_card.select(rows)
        assert [k for k, _ in out] == ["2026-11-30", "2026-12-01"]
        assert [len(g) for _, g in out] == [10, 1]


class TestHowItReads:
    ROWS = [fixture("tur-sl-1584481", "Göztepe", "Trabzonspor", "Süper Lig", "Turkey",
                    "2026-11-30T16:00:00+00:00",
                    [rung("home", 4.5, 2.10, 11.1, 53.0, 1.89, key="home_over_4.5"),
                     rung("home", 5.5, 3.00, 14.9, 38.0, 2.61, key="home_over_5.5")])]

    def test_the_pre_game_post_carries_no_marks(self):
        text = daily_card.render(self.ROWS)[0][1]
        assert "✅" not in text and "❌" not in text
        assert text.splitlines()[:5] == [
            "📅 Monday 30th November",
            "",
            "🇹🇷 Süper Lig @ 4:00pm",
            "🏟️ Göztepe v Trabzonspor",
            "thecornermodel.com/fixture/tur-sl-1584481",
        ]

    def test_a_rung_reads_as_the_line_the_team_and_the_price(self):
        text = daily_card.render(self.ROWS)[0][1]
        assert "🚩 5+ Göztepe [2.10]" in text
        assert "📊 Model: 1.89 (53%) EV: +11.1%" in text

    def test_the_recap_is_the_same_post_with_the_result_stamped_on(self):
        pre = daily_card.render(self.ROWS)[0][1]
        post = daily_card.render(self.ROWS, results={"home_over_4.5": "win",
                                                     "home_over_5.5": "loss"})[0][1]
        assert "🚩 5+ Göztepe [2.10] ✅" in post
        assert "🚩 6+ Göztepe [3.00] ❌" in post
        # Identical but for the marks — the point of one renderer rather than two.
        assert post.replace(" ✅", "").replace(" ❌", "") == pre

    def test_a_game_still_to_settle_is_marked_not_blanked(self):
        post = daily_card.render(self.ROWS, results={"home_over_4.5": "pending"})[0][1]
        assert "🚩 5+ Göztepe [2.10] ⏳" in post

    def test_a_match_total_is_named_as_one(self):
        rows = [fixture("uel-1", "Real Sociedad", "Torreense", "Europa League", "Europe",
                        "2026-11-30T20:00:00+00:00",
                        [rung("total", 9.5, 1.75, 16.5, 66.7, 1.50)])]
        text = daily_card.render(rows)[0][1]
        assert "🚩 10+ Match total [1.75]" in text
        assert "🇪🇺 Europa League @ 8:00pm" in text

    def test_a_late_kick_off_is_filed_on_the_day_a_reader_sees_it(self):
        # 20:45 CET on the 30th is 19:45 in London on the 30th; the UTC instant is
        # 19:45Z. A post headed by the UTC date would still say the 30th here, so the
        # case that matters is the one that crosses: 00:30 CET on the 1st.
        rows = [fixture("x", "A", "B", "Serie A", "Italy",
                        "2026-11-30T23:30:00+00:00",
                        [rung("home", 3.5, 2.00, 10.0, 55.0)])]
        assert daily_card.select(rows)[0][0] == "2026-11-30"
        assert "Monday 30th November" in daily_card.render(rows)[0][1]

    def test_an_unknown_country_still_renders(self):
        rows = [fixture("x", "A", "B", "Some Cup", "Narnia",
                        "2026-11-30T15:00:00+00:00",
                        [rung("home", 3.5, 2.00, 10.0, 55.0)])]
        assert "⚽ Some Cup @ 3:00pm" in daily_card.render(rows)[0][1]

    def test_the_ordinal_is_right_on_the_teens(self):
        for day, want in ((11, "11th"), (12, "12th"), (13, "13th"),
                          (21, "21st"), (22, "22nd"), (23, "23rd"), (30, "30th")):
            assert daily_card._ordinal(day) == want


class TestTheCeilingOnPrice:
    """A ladder nobody should climb stops being printed at MAX_ODDS.

    posting_rungs refuses long rungs outright and explains why: the model most often
    disagrees with a book on a long corner count, so the biggest EV is nearly always the
    longest price — "Reading's 5+ was 1.73 and the bot sent 8+ at 10.00, a line nobody
    running this channel would back". This card posts a ladder rather than one line, so
    without a ceiling it posts that rung too and the EV column reads as though it were
    the best bet on the page.
    """

    def test_a_long_price_is_refused_however_big_its_ev(self):
        # Hibernian 8+ at 9.00 showed +129.6% on the board this was built against.
        assert not daily_card.qualifies(rung("home", 7.5, 9.00, 129.6, 26.0, 3.92))

    def test_the_example_s_own_longest_price_still_qualifies(self):
        # Famalicao 6+ at 6.90 was in the specified post, so the ceiling must not cut it.
        assert daily_card.qualifies(rung("away", 5.5, 6.90, 48.3, 22.0, 4.65))

    def test_the_boundary_is_inclusive(self):
        assert daily_card.qualifies(rung("home", 5.5, daily_card.MAX_ODDS, 20.0, 20.0))
        assert not daily_card.qualifies(rung("home", 5.5, daily_card.MAX_ODDS + 0.01,
                                             20.0, 20.0))


class TestFourRungsAFixture:
    def test_a_long_ladder_is_cut_to_the_cap(self):
        # The real Cordoba ladder: five team rungs and five match totals.
        rungs = ([rung("home", l, 2.00, 10.0, 55.0) for l in (5.5, 6.5, 7.5, 8.5, 9.5)]
                 + [rung("total", l, 2.00, 10.0, 55.0) for l in (9.5, 10.5, 11.5, 12.5, 13.5)])
        kept = daily_card.pick_rungs(rungs)
        assert len(kept) == daily_card.MAX_RUNGS_PER_FIXTURE == 4

    def test_the_totals_are_not_squeezed_out_by_lower_team_lines(self):
        # THE BUG THIS PREVENTS. Cordoba's team ladder starts at 6+ and its totals at 10+,
        # so "the four lowest lines on the fixture" would be four team rungs and no total
        # would ever appear on a card that was asked to carry them.
        rungs = ([rung("home", l, 2.00, 10.0, 55.0) for l in (5.5, 6.5, 7.5, 8.5, 9.5)]
                 + [rung("total", l, 2.00, 10.0, 55.0) for l in (9.5, 10.5, 11.5, 12.5)])
        kept = daily_card.pick_rungs(rungs)
        assert {r["group"] for r in kept} == {"home", "total"}

    def test_each_side_gives_its_lowest_line_first(self):
        rungs = ([rung("home", l, 2.00, 10.0, 55.0) for l in (3.5, 4.5, 5.5)]
                 + [rung("away", l, 2.00, 10.0, 55.0) for l in (2.5, 3.5, 4.5)])
        kept = daily_card.pick_rungs(rungs)
        # One per side before a second on either: away 3+, home 4+, then away 4+, home 5+.
        assert [(r["group"], r["line"]) for r in kept] == [
            ("away", 2.5), ("home", 3.5), ("away", 3.5), ("home", 4.5)]

    def test_a_short_ladder_is_left_alone(self):
        rungs = [rung("home", 4.5, 2.10, 11.1, 53.0), rung("home", 5.5, 3.00, 14.9, 38.0)]
        assert daily_card.pick_rungs(rungs) == rungs

    def test_printed_in_line_order_whatever_order_they_were_picked_in(self):
        rungs = ([rung("home", l, 2.00, 10.0, 55.0) for l in (3.5, 4.5)]
                 + [rung("away", l, 2.00, 10.0, 55.0) for l in (2.5, 3.5)])
        lines = [r["line"] for r in daily_card.pick_rungs(rungs)]
        assert lines == sorted(lines)

    def test_a_fixture_cannot_win_its_place_on_a_rung_the_cap_removes(self):
        # Its best rung by margin is the 6th on the ladder, which the cap drops. If the
        # day's ranking read the uncapped ladder, this fixture would take a slot on the
        # strength of a bet that never appears in its own block.
        padded = [rung("home", l, 2.00, 6.0, 53.0) for l in (2.5, 3.5, 4.5, 5.5, 6.5)]
        hidden = rung("home", 7.5, 2.00, 40.0, 70.0)
        strong = fixture("strong", "S", "T", "Serie A", "Italy",
                         "2026-11-30T15:00:00+00:00",
                         [rung("home", 2.5, 1.62, 18.6, 73.0)])
        padded_fx = fixture("padded", "P", "Q", "Serie A", "Italy",
                            "2026-11-30T15:00:00+00:00", padded + [hidden])
        kept = daily_card.select([padded_fx, strong], max_games=1)[0][1]
        assert [g["fixture_id"] for g in kept] == ["strong"]


class TestTheRecordFloor:
    """Added after Blackpool, 12 December.

    `Blackpool 6+ @ 2.85` led the card on +31.6pp with records of 7/10 and 6/9 — the
    biggest margin and the WORST records of the three candidates that day. It got 3
    corners in a 3-1 defeat, outshot 23-8.

    The cause is structural, not variance: margin is record minus break-even, so a longer
    price has a lower bar and clears it by more. Over the 109 rungs on the 13 December
    board, price against the weaker record was r = -0.76 while price against margin was
    only r = -0.26 — the margin nearly flat while the strike rate fell from 79% to 24%.
    """

    def test_blackpool_would_no_longer_make_the_card(self):
        # 7/10 and 6/9: weaker end 67%, under the 70 floor.
        blackpool = rung("away", 5.5, 2.85, 62.0, 44.0,
                         record=[{"hits": 7, "games": 10}, {"hits": 6, "games": 9}])
        assert not daily_card.qualifies(blackpool)
        # and it is the RECORD that stopped it, not the price or the edge
        assert daily_card.qualifies(blackpool, require_record=False)

    def test_the_two_that_should_have_led_still_do(self):
        basel = rung("away", 3.5, 1.73, 7.8, 66.0,
                     record=[{"hits": 8, "games": 10}, {"hits": 8, "games": 10}])
        start = rung("home", 4.5, 2.05, 34.2, 60.0,
                     record=[{"hits": 10, "games": 11}, {"hits": 7, "games": 9}])
        assert daily_card.qualifies(basel)
        assert daily_card.qualifies(start)

    def test_a_strong_end_cannot_carry_a_weak_one(self):
        # 100% one side and 50% the other is a bet with a hole in it, and the hole is
        # usually what settles it.
        lopsided = rung("home", 4.5, 2.60, 40.0, 55.0,
                        record=[{"hits": 10, "games": 10}, {"hits": 5, "games": 10}])
        assert not daily_card.qualifies(lopsided)

    def test_the_floor_is_inclusive_at_seventy(self):
        on = rung("home", 4.5, 2.00, 20.0, 60.0,
                  record=[{"hits": 7, "games": 10}, {"hits": 8, "games": 10}])
        assert daily_card.clears_record(on)
        under = rung("home", 4.5, 2.00, 20.0, 60.0,
                     record=[{"hits": 69, "games": 100}, {"hits": 8, "games": 10}])
        assert not daily_card.clears_record(under)

    def test_an_unchecked_rung_is_refused_rather_than_waved_through(self):
        # Admitting it would make the floor silently optional, and the rungs that most
        # need checking are exactly the ones nobody checked.
        naked = {"group": "home", "line": 4.5, "book_odds": 2.0, "ev": 20.0, "prob": 60.0}
        assert daily_card.record_ends(naked) is None
        assert not daily_card.clears_record(naked)
        assert not daily_card.qualifies(naked)

    def test_one_end_alone_is_not_a_check(self):
        half = {"group": "home", "line": 4.5, "book_odds": 2.0, "ev": 20.0, "prob": 60.0,
                "sides": [{"hits": 9, "games": 10}]}
        assert daily_card.record_ends(half) is None
        assert not daily_card.qualifies(half)

    def test_a_side_with_no_games_does_not_divide_by_zero(self):
        r = {"group": "home", "line": 4.5, "book_odds": 2.0, "ev": 20.0, "prob": 60.0,
             "sides": [{"hits": 0, "games": 0}, {"hits": 8, "games": 10}]}
        assert daily_card.record_ends(r) is None
        assert not daily_card.qualifies(r)

    def test_the_floor_reaches_the_card_and_not_just_the_predicate(self):
        # select() must apply it too, or the rule exists and the post ignores it.
        good = fixture("f1", "A", "B", "L", "England", "2026-12-20T15:00:00+00:00",
                       [rung("home", 4.5, 2.00, 20.0, 60.0,
                             record=[{"hits": 8, "games": 10}, {"hits": 8, "games": 10}])])
        bad = fixture("f2", "C", "D", "L", "England", "2026-12-20T15:00:00+00:00",
                      [rung("home", 4.5, 2.85, 62.0, 44.0,
                            record=[{"hits": 7, "games": 10}, {"hits": 6, "games": 9}])])
        kept = {g["fixture_id"] for _, games in daily_card.select([good, bad])
                for g in games}
        assert kept == {"f1"}


# ---- the price field, which two modules once spelled differently -------------------------

def test_a_price_is_read_from_either_field():
    """A /api/verified row carries `price`; this file used to read only `book_odds`.

    On a real verified row `book_odds` is None, so every check here answered "no price,
    does not qualify" on exactly the rows a card is built from — and an empty card looks
    like a quiet day, not a bug. verified.py already read both.
    """
    assert daily_card.rung_price({"price": 2.36}) == 2.36
    assert daily_card.rung_price({"book_odds": 2.36}) == 2.36
    # Manual wins where both are present, matching verified.py's order.
    assert daily_card.rung_price({"price": 2.00, "book_odds": 1.80}) == 2.00
    assert daily_card.rung_price({}) is None


def test_a_verified_shaped_row_qualifies():
    # The exact shape the board returns: price set, book_odds absent.
    row = {"group": "home", "price": 2.10, "ev": 15.4,
           "sides": [{"hits": 7, "games": 10}, {"hits": 8, "games": 9}]}
    assert daily_card.rung_price(row) == 2.10
    assert daily_card.qualifies(row) is True
