"""Unit tests for the bookmaker table.

The ones that matter guard the three ways this could flatter a book that does not deserve
it: a market only one book quoted, a book seen a handful of times, and a tie at the top
counted as a loss for everyone but one. Pure functions — no API, no database."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import book_table as bt  # noqa: E402


def doc(**markets):
    """A feed document: market key -> {book: price}."""
    return {"quoted": dict(markets)}


def spread_over(n, best_book="A", best=2.20, rest=1.90, others=("B", "C")):
    """n markets where `best_book` is top and the others sit at `rest`."""
    return [doc(**{f"home_over_{i}.5": {best_book: best, **{b: rest for b in others}}})
            for i in range(n)]


def by_book(rows):
    return {r["book"]: r for r in rows}


# --- counting ---
def test_counts_best_worst_and_coverage():
    rows = by_book(bt.tally(spread_over(bt.MIN_MARKETS)))
    assert rows["A"]["best"] == bt.MIN_MARKETS
    assert rows["A"]["worst"] == 0
    assert rows["B"]["worst"] == bt.MIN_MARKETS
    assert rows["A"]["markets"] == rows["B"]["markets"] == bt.MIN_MARKETS


def test_a_market_only_one_book_quoted_is_skipped_entirely():
    """Otherwise the top of the table goes to whichever book quotes obscure lines alone."""
    docs = [{"quoted": {"home_over_4.5": {"Solo": 3.0}}}]
    rows = bt.tally(docs)
    assert rows == []
    assert bt.market_count(docs) == 0


def test_a_tie_at_the_top_counts_for_every_book_holding_it():
    docs = [{"quoted": {"home_over_4.5": {"A": 2.0, "B": 2.0, "C": 1.8}}}]
    rows = by_book(bt.tally(docs))
    assert rows["A"]["best"] == 1 and rows["B"]["best"] == 1
    assert rows["C"]["best"] == 0 and rows["C"]["worst"] == 1


def test_a_tie_at_the_bottom_counts_for_every_book_holding_it():
    docs = [{"quoted": {"home_over_4.5": {"A": 2.0, "B": 1.8, "C": 1.8}}}]
    rows = by_book(bt.tally(docs))
    assert rows["B"]["worst"] == 1 and rows["C"]["worst"] == 1


def test_every_book_level_is_best_and_worst_at_once():
    """A market where everyone agrees costs nobody anything, and must not make a book
    look bad for matching the market."""
    docs = [{"quoted": {"home_over_4.5": {"A": 2.0, "B": 2.0}}}]
    rows = by_book(bt.tally(docs))
    assert rows["A"]["best"] == 1 and rows["A"]["worst"] == 1
    assert rows["A"]["cost_vs_best"] == 0.0


# --- the headline figure ---
def test_cost_vs_best_is_what_the_account_gives_up():
    docs = [{"quoted": {"home_over_4.5": {"A": 2.20, "B": 2.00}}}]
    rows = by_book(bt.tally(docs))
    assert rows["A"]["cost_vs_best"] == 0.0
    assert rows["B"]["cost_vs_best"] == pytest.approx(10.0, abs=0.01)


def test_cost_is_averaged_over_the_markets_a_book_quotes():
    docs = [{"quoted": {"a": {"A": 2.0, "B": 2.0}}},          # B gives up nothing
            {"quoted": {"b": {"A": 2.0, "B": 1.0}}}]          # B gives up 100%
    rows = by_book(bt.tally(docs))
    assert rows["B"]["cost_vs_best"] == pytest.approx(50.0, abs=0.01)


def test_times_best_alone_does_not_decide_the_order():
    """A book best twice but close the rest of the time beats one best six times and
    miles off otherwise — which is the whole reason the table is not sorted on wins."""
    docs = []
    for i in range(10):
        # Steady is never best but always within ~1%; Spiky is best 6 times, awful 4
        best = 2.00
        docs.append({"quoted": {f"m{i}": {
            "Steady": round(best / 1.01, 4),
            "Spiky": best if i < 6 else 1.20,
            "Other": 1.90}}})
    rows = bt.tally(docs)
    order = [r["book"] for r in rows]
    # Spiky tops the market more often than Steady does...
    assert by_book(rows)["Spiky"]["best"] > by_book(rows)["Steady"]["best"]
    # ...and is still the worse account to hold, because of what it costs when it loses.
    assert by_book(rows)["Steady"]["cost_vs_best"] < by_book(rows)["Spiky"]["cost_vs_best"]
    assert order.index("Steady") < order.index("Spiky"), \
        "the cheaper account should rank above the one that wins more often"


# --- the coverage floor ---
def test_a_book_seen_a_handful_of_times_is_flagged_thin():
    docs = spread_over(bt.MIN_MARKETS - 1)
    assert all(r["thin"] for r in bt.tally(docs))


def test_a_well_covered_book_is_not_thin():
    assert all(not r["thin"] for r in bt.tally(spread_over(bt.MIN_MARKETS)))


def test_a_thin_book_cannot_head_the_table():
    """Seen three times and best twice reads as 67% and would otherwise outrank every
    real book."""
    docs = spread_over(bt.MIN_MARKETS, best_book="Real", best=2.00, rest=1.95,
                       others=("Other",))
    docs += [{"quoted": {"rare": {"Rare": 9.9, "Other": 1.2}}}]
    rows = bt.tally(docs)
    assert rows[0]["book"] != "Rare"
    assert by_book(rows)["Rare"]["thin"] is True


# --- key filtering ---
def test_keys_restrict_the_table_to_the_markets_on_the_board():
    docs = [{"quoted": {"shown": {"A": 2.0, "B": 1.8},
                        "hidden": {"A": 1.0, "B": 5.0}}}]
    rows = by_book(bt.tally(docs, keys={"shown"}))
    assert rows["A"]["markets"] == 1 and rows["A"]["best"] == 1
    assert bt.market_count(docs, keys={"shown"}) == 1


# --- junk ---
@pytest.mark.parametrize("bad", [None, 0, -1, True, False, "2.0", {}])
def test_a_price_that_is_not_a_positive_number_is_dropped(bad):
    docs = [{"quoted": {"m": {"A": 2.0, "B": 1.8, "Junk": bad}}}]
    rows = by_book(bt.tally(docs))
    assert "Junk" not in rows
    assert rows["A"]["markets"] == 1


def test_empty_input_is_an_empty_table():
    assert bt.tally([]) == []
    assert bt.tally(None) == []
    assert bt.tally([{"quoted": {}}]) == []
    assert bt.market_count([]) == 0


# --- summary ---
def test_summary_names_the_cheapest_and_dearest_ranked_accounts():
    docs = []
    for i in range(bt.MIN_MARKETS):
        docs.append({"quoted": {f"m{i}": {"Cheap": 2.00, "Mid": 1.95, "Dear": 1.60}}})
    rows = bt.tally(docs)
    s = bt.summary(rows, bt.market_count(docs))
    assert s["best_account"]["book"] == "Cheap"
    assert s["worst_account"]["book"] == "Dear"
    assert s["markets"] == bt.MIN_MARKETS
    assert s["ranked"] == 3
    assert s["spread_cost"] == pytest.approx(25.0, abs=0.1)


def test_summary_with_nothing_ranked_says_so_rather_than_inventing_a_winner():
    s = bt.summary(bt.tally(spread_over(2)), 2)
    assert s["ranked"] == 0
    assert s["best_account"] is None and s["worst_account"] is None
    assert s["spread_cost"] is None


def test_summary_of_nothing():
    s = bt.summary([], 0)
    assert s["books"] == 0 and s["best_account"] is None
