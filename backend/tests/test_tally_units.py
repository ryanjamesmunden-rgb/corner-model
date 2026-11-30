"""`units` must never be a total of the losses with the wins thrown away.

THE BUG THIS PINS, seen on the combined board's own history. 35 claims landed, 33 missed,
not one carried a stored price — and the report printed **-33.00u over 33 priced claims,
ROI -100.0%**. The 33 were precisely the losses and the 35 excluded were precisely the
wins, because settlement.pick_profit answers -1u for a loss without needing a price and
None for a win without one. True of a single bet; ruinous as an aggregate, because the
output reads exactly like a board that lost a third of a stake every time out.

So a price now gates BOTH results: a claim whose return cannot be computed is unpriced
whatever happened to it, and a set with no prices reports `units: None`, which every
caller already renders as "nothing to say about units" rather than as zero.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402

WIN, LOSS = server.WIN, server.LOSS


def claim(result, price=None, stake=None):
    c = {"result": result}
    if price is not None:
        c["price"] = price
    if stake is not None:
        c["stake"] = stake
    return c


class TestUnitsNeedsPricesOnBothSides:
    def test_a_priceless_board_reports_no_units_rather_than_minus_the_losses(self):
        # The real shape: 35 won, 33 lost, no prices anywhere.
        rows = [claim(WIN) for _ in range(35)] + [claim(LOSS) for _ in range(33)]
        t = server._tally(rows)
        assert t["units"] is None, "a set with no prices cannot have a unit total"
        assert t["priced"] == 0
        assert t["unpriced"] == 68
        # The record itself is still reported — only the money is withheld.
        assert (t["landed"], t["missed"], t["hit_rate"]) == (35, 33, 51.5)

    def test_an_unpriced_loss_is_not_counted_against_a_priced_win(self):
        """The asymmetry in miniature: one win at 2.00, one loss with no price."""
        t = server._tally([claim(WIN, 2.00), claim(LOSS)])
        assert t["priced"] == 1 and t["unpriced"] == 1
        assert t["units"] == 1.00, "the unpriced loss must not be charged"

    def test_a_fully_priced_set_is_unaffected(self):
        t = server._tally([claim(WIN, 2.00), claim(WIN, 1.50), claim(LOSS, 2.10)])
        assert t["priced"] == 3 and t["unpriced"] == 0
        assert t["units"] == 0.50          # +1.00 +0.50 -1.00

    def test_a_priced_loss_still_costs_a_stake(self):
        t = server._tally([claim(LOSS, 1.80)])
        assert t["units"] == -1.0 and t["priced"] == 1

    def test_the_stake_is_honoured_on_both_results(self):
        t = server._tally([claim(WIN, 2.00, stake=2.0), claim(LOSS, 2.00, stake=2.0)])
        assert t["units"] == 0.0 and t["priced"] == 2

    def test_a_zero_price_is_no_price(self):
        """0.0 is not a quote. Treating it as one would charge a stake and pay nothing."""
        t = server._tally([claim(WIN, 0.0), claim(LOSS, 0.0)])
        assert t["units"] is None and t["unpriced"] == 2

    def test_pending_rows_never_reach_the_units_at_all(self):
        t = server._tally([claim("pending"), claim(WIN, 2.0)])
        assert t["pending"] == 1 and t["priced"] == 1 and t["units"] == 1.0

    def test_roi_cannot_be_computed_as_minus_one_hundred_percent_from_nothing(self):
        """The headline the bug produced, asserted against directly."""
        rows = [claim(WIN) for _ in range(35)] + [claim(LOSS) for _ in range(33)]
        t = server._tally(rows)
        assert not (t["units"] == -33.0 and t["priced"] == 33), \
            "this is the exact artefact the fix exists to prevent"
