"""The bet of the day: two corner angles, paired, at a price worth opening the site for.

WHAT IT IS. One pair a day, built from the rungs that already cleared verified.py's record
check, priced where a double is still worth calling a banker rather than a punt.

THE FOUR RULES, AND EVERY ONE OF THEM IS THERE BECAUSE THE OBVIOUS VERSION IS WRONG.

1. IT NEVER RANKS ON EDGE. Measured on the live board: pairing the two biggest edges
   produced a double at +118%, built from Remo 6+ at 2.75 against a model calling it 75%,
   and from Peterborough 6+ at 2.40 — the row verified.py was written to reject. That is
   not a coincidence and it is not fixable by changing which probability does the pricing.
   EV is the model's opinion of the price, so the largest EVs are where the model is most
   wrong, and multiplying two of them together squares the mistake. The sort key here is
   the WEAKER leg's margin over break-even, taken from counts of played games, with no
   model number anywhere in it.

2. THE TWO LEGS COME FROM DIFFERENT FIXTURES, which is the rule a "two strongest angles"
   pairing breaks first. On the board this was written against, the three best-ranked legs
   were Sheffield Wednesday 5+, 6+ and 7+ in the same match: pairing the top two would have
   sold a double that is one bet written twice, where the second leg cannot win unless the
   first already has. The combined price would look like a double and settle like a single
   at a shorter price.

3. THE WEAKER LEG IS THE VERDICT, for the same reason it is inside verified.check(): a
   double is only as good as its worse half, and the worse half is what settles it. Ranking
   on the pair's average lets one outstanding leg carry a bad one into the shop window.

4. IT CAN RETURN NOTHING. Some days no two qualifying legs sit in the price band, and the
   honest output then is no banker rather than the best of a bad set. A bet of the day that
   always exists is a tip sheet with a schedule.

WHAT THIS MODULE DOES NOT CLAIM. The record says what these two sides have done; it does
not say what they will do, and the product of two venue records over eight to twenty games
is not a probability. The page prints the counts, the price, and the rate the price needs —
and then its own settled record, which is the only number that ever settles the argument.
Nothing here is modelled, which is the entire point.
"""
from itertools import combinations
from typing import Dict, List, Optional

#: The band a pair has to price into. Below the floor it is not worth a double; above the
#: ceiling it is a punt wearing a banker's name, and the whole proposition is a price a
#: reader will actually take on a Tuesday.
MIN_ODDS, MAX_ODDS = 2.0, 3.2

#: How far the weaker leg has to clear the rate its own price needs. Zero would admit a leg
#: that breaks even on its record, and two of those multiplied together is a coin flip sold
#: as a banker.
MIN_MARGIN = 5.0


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def leg_record(row: dict) -> Optional[float]:
    """The weaker of a rung's two ends, as a fraction — what check() acts on.

    None when either end was too thin to read. A leg whose record cannot be stated is not
    a leg this card will carry: the whole offer is that both halves have done it.
    """
    pcts = [_num(s.get("pct")) for s in (row.get("sides") or [])]
    pcts = [p for p in pcts if p is not None]
    return min(pcts) / 100.0 if len(pcts) == 2 else None


def eligible(rows: List[dict], min_margin: float = MIN_MARGIN) -> List[dict]:
    """The legs a banker may be built from.

    PASSES ONLY, never the unknowns. verified.check() returns None for a rung nobody has
    enough games to judge, and `None` is correctly not a rejection there — burying every
    smaller league would be worse than admitting a thin row. Here it is a rejection, because
    this is one pair a day on the front page rather than a board to browse.
    """
    out = []
    for r in rows or []:
        if r.get("passes") is not True:
            continue
        price, margin = _num(r.get("price")), _num(r.get("margin"))
        if price is None or price <= 1 or margin is None or margin < min_margin:
            continue
        if r.get("fixture_id") is None or leg_record(r) is None:
            continue
        out.append(r)
    return out


def pair_key(row: dict) -> tuple:
    """What makes two legs the same bet rather than two bets.

    THE FIXTURE, NOT THE TEAM AND NOT THE MARKET. Two rungs on the same side are obviously
    one bet; a team line and the match total in the same game are not obviously one bet and
    are still far too close to sell as a double — the corners that settle one are a subset
    of the corners that settle the other. One leg per fixture is the only rule that holds
    for every combination of subjects without enumerating them.
    """
    return (row.get("fixture_id"),)


def build(rows: List[dict], min_odds: float = MIN_ODDS, max_odds: float = MAX_ODDS,
          min_margin: float = MIN_MARGIN) -> Optional[Dict]:
    """The day's banker, or None when the board does not support one.

    `rows` is whatever /api/verified returned. Returns the pair, the combined price, what
    the two records say and the rate that price needs — and no probability, because the
    product of two venue records is not one.
    """
    legs = eligible(rows, min_margin)
    best = None
    for a, b in combinations(legs, 2):
        if pair_key(a) == pair_key(b):
            continue
        odds = round(_num(a["price"]) * _num(b["price"]), 2)
        if not (min_odds <= odds <= max_odds):
            continue
        weakest = min(_num(a["margin"]), _num(b["margin"]))
        # Ties break on the longer price rather than on anything model-shaped: given two
        # pairs whose records are equally far clear, the one paying more is the better bet
        # by the only measure left.
        key = (weakest, odds)
        if best is None or key > best[0]:
            best = (key, a, b, odds)
    if best is None:
        return None

    (weakest, _), a, b, odds = best
    ra, rb = leg_record(a), leg_record(b)
    return {
        "legs": [_leg(a), _leg(b)],
        "odds": odds,
        # STATED AS A PRODUCT OF RECORDS AND NAMED AS ONE. Two venue records multiplied
        # together is what you get if both sides keep doing what they have been doing and
        # the two games have nothing to do with each other. It is a reference point, not a
        # forecast, and the key name has to say so or the page will print it as a chance.
        "records_imply": round(ra * rb * 100, 1),
        "break_even": round(100.0 / odds, 1),
        "margin": round(weakest, 1),
        "weakest_leg": round(weakest, 1),
    }


def _leg(r: dict) -> dict:
    """One leg, carrying its own evidence rather than a verdict somebody has to trust."""
    return {
        "fixture_id": r.get("fixture_id"),
        "about": r.get("about"),
        "label": r.get("label"),
        "price": _num(r.get("price")),
        "book_name": r.get("book_name"),
        "margin": _num(r.get("margin")),
        "break_even": _num(r.get("break_even")),
        "record": round((leg_record(r) or 0) * 100, 1),
        "sides": r.get("sides") or [],
        "home_name": r.get("home_name"),
        "away_name": r.get("away_name"),
        "league_name": r.get("league_name"),
        "kickoff": r.get("kickoff"),
        "market_key": r.get("market_key"),
        # Kept so the frozen row can be settled later against the same rung it claimed,
        # and so the page can link each leg to the fixture it came off.
        "subject": r.get("subject"),
        "line": r.get("line"),
    }
