"""The streak post, tested on the ways a hand-written one goes wrong.

Every assertion here is a mistake that has actually been made in a post or would have
been: a model price presented as an available bet, an EV with no quote behind it, the
same date repeated on every line of a one-day card, and the longest price sorted to the
top because its EV looked best.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import streak_card  # noqa: E402

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)


def row(name="Heracles", line="5+", hits=5, window=5, run=17, league_id="ned-ere",
        hours=30, fair=2.00, book=None, ev=None, status="active"):
    ko = NOW + timedelta(hours=hours)
    pj = {"fair_odds": fair, "book_odds": book, "ev": ev,
          "prob": (100.0 / fair) if fair else None}
    return {"name": name, "line_label": line, "hits": hits, "window": window,
            "league_id": league_id, "league_name": "Eredivisie",
            "streak": {"length": run, "status": status},
            "next_fixture": {"date": ko.isoformat()},
            "projection": pj}


class TestWhatARowMayClaim:
    def test_a_model_price_alone_is_not_presented_as_an_available_bet(self):
        # No book quote -> no odds column and no EV, rather than the fair price shown
        # twice or an EV computed against nothing.
        line = streak_card.render_row(row(fair=2.24, book=None, ev=None))
        assert "2.24" in line
        assert "💰" not in line

    def test_an_ev_never_appears_without_the_quote_it_was_measured_against(self):
        # An EV arriving with no book price is the data being wrong; the post must not
        # print a number the reader cannot check.
        line = streak_card.render_row(row(book=None, ev=42.0))
        assert "42" not in line

    def test_the_quote_and_the_ev_print_together(self):
        line = streak_card.render_row(row(fair=2.24, book=2.50, ev=11.6))
        assert "2.24 📉 2.50" in line and "+12%" in line

    def test_a_priced_row_breaks_onto_a_second_line(self):
        # Three numbers plus a date runs past a phone's width and wraps mid-figure
        # wherever the client decides, so the break is made here instead.
        out = streak_card.render_row(row(name="Tottenham", line="3+", run=25,
                                         fair=1.24, book=1.06, ev=-16.0),
                                     with_date=False)
        head, price = out.split("\n")
        assert head.endswith("3+ Tottenham 25/25")
        assert price == "1.24 📉 1.06 ❌ -16%"

    def test_an_unpriced_row_stays_on_one_line(self):
        # A second line holding a single number would read as a missing quote.
        out = streak_card.render_row(row(fair=3.42, book=None), with_date=False)
        assert "\n" not in out and out.endswith("3.42")

    def test_the_mark_follows_the_sign_of_the_ev(self):
        assert "✅" in streak_card.render_row(row(book=2.5, ev=11.6))
        assert "❌" in streak_card.render_row(row(book=1.06, ev=-16.0))

    def test_no_money_bag(self):
        assert "💰" not in streak_card.render_row(row(book=2.5, ev=11.6))

    def test_the_streak_column_is_the_run_not_the_window(self):
        # The endpoint is asked for 5-from-5, so hits/window reads "5/5" on every row and
        # says only which question was asked. Heracles is 5/5 AND on a run of 17.
        r = row(hits=5, window=5, run=17)
        assert "17/17" in streak_card.render_row(r)
        assert "5/5" not in streak_card.render_row(r)


class TestTheDateSwitch:
    def test_a_one_day_card_leaves_the_date_off(self):
        assert "📅" not in streak_card.render_row(row(), with_date=False)

    def test_a_week_card_keeps_it(self):
        assert "📅" in streak_card.render_row(row(), with_date=True)

    def test_the_date_is_london_not_utc(self):
        # 19:00 UTC in December is 19:00 London, but the conversion must be explicit:
        # a summer fixture would be an hour out and nobody would notice until July.
        r = row(hours=10)  # 2026-12-14 19:00 UTC
        assert "Mon 19:00" in streak_card.render_row(r, with_date=True)

    def test_the_header_names_a_date_column_only_when_the_rows_carry_one(self):
        assert "Date" in streak_card.render([row()], with_date=True, now=NOW)
        assert "Date" not in streak_card.render([row()], with_date=False, now=NOW)

    def test_the_second_header_line_appears_only_when_some_row_breaks(self):
        # It describes the second line of a row; with nothing priced it would promise an
        # odds column the post does not have.
        assert "Best odds" not in streak_card.render([row(book=None)], now=NOW)
        assert "Best odds" in streak_card.render([row(book=2.5, ev=10.0)], now=NOW)


class TestOrdering:
    def test_the_longest_run_leads_and_a_long_price_does_not(self):
        # The failure this exists to stop: a 2/8 at 9+ carrying a 5.50 and a fat EV,
        # sorted above a 17-game run at 1.29.
        long_shot = row(name="Verona", line="9+", hits=2, window=8, run=2,
                        fair=5.50, book=5.50, ev=58.0)
        real_run = row(name="Heracles", run=17, fair=1.29)   # kept by LONG_RUN
        out = streak_card.render([long_shot, real_run], now=NOW)
        assert out.index("Heracles") < out.index("Verona")

    def test_hit_rate_breaks_a_tie_between_equal_runs(self):
        a = row(name="Alpha", hits=5, window=5, run=6)
        b = row(name="Beta", hits=4, window=6, run=6)
        out = streak_card.render([b, a], now=NOW)
        assert out.index("Alpha") < out.index("Beta")

    def test_a_long_trivial_run_does_not_outrank_a_short_hard_one(self):
        # Bayern 3+ in 21 straight, priced 1.03: at 97.5% a run that long is an
        # even-money stretch. Braga 6+ in 5, priced 4.59, is one chance in 300.
        bayern = row(name="Bayern", line="3+", run=21, fair=1.03)
        bayern["projection"]["prob"] = 97.5
        braga = row(name="Braga", line="6+", run=5, fair=4.59)
        braga["projection"]["prob"] = 21.8
        out = streak_card.render([bayern, braga], now=NOW)
        assert out.index("Braga") < out.index("Bayern")
        assert streak_card.rarity(braga) > streak_card.rarity(bayern)

    def test_rarity_is_zero_when_it_cannot_be_computed(self):
        r = row()
        r["projection"]["prob"] = None
        assert streak_card.rarity(r) == 0.0

    def test_the_post_is_capped_and_says_how_many_it_left_out(self):
        rows = [row(name=f"T{i}", run=20 - i) for i in range(20)]
        out = streak_card.render(rows, now=NOW)
        assert out.count("🚩 ") == streak_card.MAX_ROWS + 1   # rows + the column header
        assert f"+{20 - streak_card.MAX_ROWS} more" in out


class TestWhatIsRefused:
    def test_a_finished_run_is_not_a_streak_running_right_now(self):
        assert streak_card.eligible(row(status="ended"), NOW) is False

    def test_a_game_already_kicked_off_is_out(self):
        assert streak_card.eligible(row(hours=-2), NOW) is False
        assert streak_card.eligible(row(hours=2), NOW) is True

    def test_a_row_with_no_fixture_to_play_is_out(self):
        r = row()
        r["next_fixture"] = {}
        assert streak_card.eligible(r, NOW) is False

    def test_an_unknown_league_gets_a_neutral_mark_rather_than_a_wrong_flag(self):
        assert streak_card.flag_for("nope-nope") == "⚽"
        assert streak_card.flag_for("ned-ere") == "🇳🇱"

    def test_summary_reports_how_much_of_the_board_carried_a_quote(self):
        s = streak_card.summary([row(book=2.5), row(book=None), row(hours=-1)], NOW)
        assert s == {"rows": 3, "eligible": 2, "priced": 1, "modelled": 2}


class TestTheDifficultyFloor:
    """A run is measured at the lowest line it never missed, so without a floor the post
    fills with 3+ runs the model prices at 1.03 — Bayern, Benfica, Arsenal, all 5/5.
    """

    def test_a_trivial_line_on_a_short_run_is_dropped(self):
        assert streak_card.eligible(row(line="3+", run=5, fair=1.05), NOW) is False

    def test_the_floor_is_inclusive(self):
        assert streak_card.eligible(row(run=5, fair=1.50), NOW) is True
        assert streak_card.eligible(row(run=5, fair=1.49), NOW) is False

    def test_a_long_run_carries_its_own_short_price(self):
        # Heracles 5+ in seventeen straight, priced 1.29: the best row on the board and
        # the one a flat floor would have thrown away.
        assert streak_card.eligible(row(run=17, fair=1.29), NOW) is True
        assert streak_card.eligible(row(run=streak_card.LONG_RUN, fair=1.05), NOW) is True
        assert streak_card.eligible(row(run=streak_card.LONG_RUN - 1, fair=1.05),
                                    NOW) is False

    def test_a_row_the_model_cannot_price_is_dropped(self):
        # With no fair price there is no way to tell a hard line from a trivial one.
        assert streak_card.eligible(row(fair=None), NOW) is False

    def test_among_equal_runs_the_harder_line_leads(self):
        easy = row(name="Easy", line="4+", run=6, fair=1.60)
        hard = row(name="Hard", line="7+", run=6, fair=3.60)
        out = streak_card.render([easy, hard], now=NOW)
        assert out.index("Hard") < out.index("Easy")


class TestTheClockIsNotTheWallClock:
    """These tests aged out once, on 16 Dec 2026, and the CI failure looked like a
    regression in streak_card rather than what it was: every row built by `row()` hangs
    off the fixed NOW above, and `render` without `now` reads the real clock, so the file
    passed while the wall clock was behind those kickoffs and failed the moment it was
    not. This pins the behaviour so it cannot rot again silently."""

    def test_render_uses_the_now_it_is_given_not_the_wall_clock(self):
        out = streak_card.render([row()], now=NOW)
        assert "Heracles" in out

    def test_the_same_rows_are_empty_once_the_clock_has_moved_past_them(self):
        # Not a bug — a card of games that have kicked off is worse than an empty one.
        later = NOW + timedelta(days=30)
        assert "Heracles" not in streak_card.render([row()], now=later)
