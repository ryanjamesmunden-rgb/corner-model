"""Has the price gone up or down — the half of it that can be tested without a database.

WHAT THIS GUARDS. The feed write is `{"$set": doc}`, which replaces `odds` wholesale, so
for as long as the feed has run every refresh has destroyed the price it replaced. Nothing
could answer "has this drifted?" for a game not yet played: db.odds_closing covers bets
already settled, and that is all there was. These helpers are the comparison; fetch_odds
keeps the snapshots they compare.

THE TWO FAILURES WORTH WRITING TESTS AGAINST, because both are silent:

  A MISSING EARLIER PRICE REPORTED AS "UNCHANGED". Every document written before today has
  no history, and a market first seen an hour ago has only one snapshot. Returning a zero
  for those would put a confident "has not moved" on a price nobody has ever compared, on
  the majority of the board, for days. That is the distinction clv_percent already draws
  and the one these tests pin hardest.

  AN ARROW THAT FIRES ON ROUNDING. Books quote corner lines in steps that put 1.91 and
  1.92 on the same opinion. An arrow on every one of those is an arrow that means nothing,
  so a move inside DRIFT_FLOOR_PCT reads `flat` — which is still an ANSWER, unlike None.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import odds_feed  # noqa: E402


class TestHistoryEntry:
    def test_a_real_fetch_becomes_a_snapshot(self):
        got = odds_feed.history_entry(
            {"odds": {"total_over_9.5": 1.91}, "fetched_at": "2026-12-18T09:00:00+00:00"})
        assert got == {"at": "2026-12-18T09:00:00+00:00",
                       "odds": {"total_over_9.5": 1.91}}

    def test_an_unopened_market_pushes_nothing(self):
        """fetch_one stamps `checked_at` on a fixture no book has quoted, down this same
        path. A snapshot for it would spend a slot saying nothing — and, worse, would
        become the OLDEST kept snapshot, so the opening price a week's drift is measured
        against would read as "no price" on a fixture that has been quoted for days."""
        assert odds_feed.history_entry({"odds": {}, "fetched_at": "t"}) is None
        assert odds_feed.history_entry({"fetched_at": "t"}) is None

    def test_an_unusable_price_is_left_out_of_the_snapshot(self):
        """A key whose price will not parse cannot be compared later, so storing it only
        makes a future drift read as `from: None` rather than as not known."""
        got = odds_feed.history_entry(
            {"odds": {"good": 2.0, "bad": None, "worse": "n/a"}, "fetched_at": "t"})
        assert got["odds"] == {"good": 2.0}

    def test_a_snapshot_of_only_unusable_prices_is_no_snapshot(self):
        assert odds_feed.history_entry({"odds": {"bad": None}, "fetched_at": "t"}) is None


class TestDrift:
    def test_a_lengthened_price_is_up(self):
        """UP IS ABOUT THE NUMBER, NOT ABOUT THE BET. The odds lengthened, so the market
        thinks it LESS likely and a backer is being offered more than they were. Which of
        those is good news depends on the side, and the word deliberately describes the
        thing a reader can check against the book."""
        got = odds_feed.drift(2.10, 1.90)
        assert got["direction"] == "up"
        assert (got["from"], got["to"]) == (1.90, 2.10)
        assert got["pct"] == 10.53

    def test_a_shortened_price_is_down(self):
        got = odds_feed.drift(1.70, 1.90)
        assert got["direction"] == "down"
        assert got["pct"] == -10.53

    def test_a_move_inside_the_floor_is_flat_not_an_arrow(self):
        got = odds_feed.drift(1.92, 1.91)
        assert got["direction"] == "flat"
        assert got["pct"] == 0.52

    def test_the_floor_scales_with_the_price(self):
        """Two percent, so a tick on a short price is noise and the same tick on a long
        one is not. 0.10 on 1.50 is a real move; 0.10 on 11.00 is a rounding step."""
        assert odds_feed.drift(1.60, 1.50)["direction"] == "up"
        assert odds_feed.drift(11.10, 11.00)["direction"] == "flat"

    def test_no_earlier_price_is_none_never_zero(self):
        assert odds_feed.drift(2.00, None) is None
        assert odds_feed.drift(None, 2.00) is None
        assert odds_feed.drift(2.00, 0) is None

    def test_an_unchanged_price_is_flat_which_is_not_none(self):
        """The one that decides whether the UI can trust the field: a price that genuinely
        held must be distinguishable from one with nothing to compare to."""
        held = odds_feed.drift(1.91, 1.91)
        assert held is not None and held["direction"] == "flat" and held["pct"] == 0.0
        assert odds_feed.drift(1.91, None) is None


class TestDrifts:
    DOC = {"odds": {"total_over_9.5": 2.20, "home_over_4.5": 1.50},
           "history": [{"at": "mon", "odds": {"total_over_9.5": 1.80, "home_over_4.5": 1.50}},
                       {"at": "thu", "odds": {"total_over_9.5": 2.00, "home_over_4.5": 1.50}},
                       {"at": "fri", "odds": {"total_over_9.5": 2.20, "home_over_4.5": 1.50}}]}

    def test_previous_compares_against_the_snapshot_before_the_current_one(self):
        """The last entry in `history` is the fetch that produced the prices on the
        document, so comparing against it would always report nothing. The comparison
        point is the one BEFORE the last."""
        got = odds_feed.drifts(self.DOC, since="previous")
        assert got["total_over_9.5"]["from"] == 2.00
        assert got["total_over_9.5"]["since"] == "thu"
        assert got["total_over_9.5"]["pct"] == 10.0

    def test_opening_compares_against_the_oldest_snapshot_kept(self):
        got = odds_feed.drifts(self.DOC, since="opening")
        assert got["total_over_9.5"]["from"] == 1.80
        assert got["total_over_9.5"]["since"] == "mon"
        assert got["total_over_9.5"]["pct"] == 22.22

    def test_a_market_that_held_is_reported_as_flat_in_both_directions(self):
        for since in ("previous", "opening"):
            assert odds_feed.drifts(self.DOC, since=since)["home_over_4.5"]["direction"] \
                == "flat"

    def test_a_document_with_no_history_answers_nothing_at_all(self):
        """Every price document written before PRICE_HISTORY existed. An empty map reads
        as "not known" at every call site; a map of zeros would read as "nothing moved"."""
        assert odds_feed.drifts({"odds": {"total_over_9.5": 2.20}}) == {}
        assert odds_feed.drifts({"odds": {"a": 2.0}, "history": []}) == {}

    def test_one_snapshot_is_not_yet_a_comparison(self):
        """A fixture asked exactly once. The single snapshot IS the current price, so
        there is nothing behind it — for "previous". "opening" has the same problem and
        must not silently compare the price against itself."""
        doc = {"odds": {"a": 2.0}, "history": [{"at": "t", "odds": {"a": 2.0}}]}
        assert odds_feed.drifts(doc, since="previous") == {}

    def test_a_snapshot_with_an_empty_odds_map_is_skipped(self):
        """A `checked_at` stamp should never have been pushed, but a document written
        while that was possible must not make the oldest snapshot an empty one — that
        would report every market as having appeared from nothing."""
        doc = {"odds": {"a": 2.2},
               "history": [{"at": "t0", "odds": {}},
                           {"at": "t1", "odds": {"a": 1.8}},
                           {"at": "t2", "odds": {"a": 2.2}}]}
        assert odds_feed.drifts(doc, since="opening")["a"]["from"] == 1.8

    def test_a_market_the_feed_has_only_just_started_quoting_has_no_drift(self):
        """A line that opened today sits in `odds` with no earlier price behind it. It
        must be ABSENT from the map rather than present with a zero, because the board
        decides whether to draw anything by whether the key is there."""
        doc = {"odds": {"old": 2.2, "new": 3.5},
               "history": [{"at": "t0", "odds": {"old": 2.0}},
                           {"at": "t1", "odds": {"old": 2.2, "new": 3.5}}]}
        got = odds_feed.drifts(doc, since="previous")
        assert "old" in got
        assert "new" not in got

    def test_the_history_cap_is_a_number_the_write_can_slice_on(self):
        """fetch_odds passes PRICE_HISTORY straight to `$slice` as a negative, so a value
        that is not a positive int would silently keep the WRONG END of the array — the
        oldest snapshots, frozen, while the current price drifts away from them."""
        assert isinstance(odds_feed.PRICE_HISTORY, int)
        assert odds_feed.PRICE_HISTORY >= 2
