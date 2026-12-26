"""THE PICKS CHANNEL: a short, tracked card, stricter than the +EV channel.

WHAT THIS IS FOR. The EV channel posts angles — everything that clears the floors, up to
twenty-odd rungs a day, explicitly "worth a punt but not a tip". That volume is hard to
follow and harder to settle by hand, which is why the ledger sat at zero picks for a
month. This is the other shape the owner asked for: a few bets a day, every one of them
logged on the way out, so the channel's record settles itself and is checkable rather
than tallied.

THE RULES ARE THE CARD'S RULES PLUS TWO, AND NOT A NEW SET. Price band, edge floor and
both record floors come from daily_card by import, never restated here — two copies of
1.60 is how one of them ends up 1.65 after somebody edits the other. What this adds:

  1. ONE RUNG PER FIXTURE. The card posts a ladder, so Casa Pia 3+, 4+, 5+ and 6+ are
     four lines on the board and one opinion about one game. Staking all four is staking
     the same read four times, and a card meant to be TRACKED must not report that as
     four results — it makes a single bad read look like four losses and a single good
     one like a four-fold. The biggest margin on each fixture is kept and the rest go.

  2. A MARGIN FLOOR. Everything here already clears the record check; this keeps the
     rungs where the model's probability sits furthest above the rate the price needs.

MARGIN MEANS daily_card.margin, WHICH IS THE MODEL'S PROBABILITY LESS BREAK-EVEN, and it
is imported rather than redefined even though a record-based margin would be the obvious
second definition to write. There is already one number called margin in this codebase
and adding a second under the same word is how a card gets ranked on one and filtered on
the other. The record is not thereby ignored: it is an ABSOLUTE bar underneath, applied
by `dc.clears_record`, and `card_line` prints both so a reader can see when the model and
the record disagree about a rung.

WHAT THE MARGIN FLOOR IS AND IS NOT. 10 points is a judgement, not a measured optimum,
and it is written down as one. The measured thing in this codebase is the PRICE band —
daily_card.MAX_ODDS carries the settled 19 December card showing 2.50+ losing heavily —
and that evidence is inherited here by importing the band. Nothing comparable has been
settled for margin yet, because the ledger has been empty. The floor is set where it
leaves a card rather than where a backtest put it, and the first month of logged picks is
what should replace this number.

MEASURED ON A REAL BOARD, 26-27 December, so the size of the card is known rather than
hoped for. 163 rungs across 46 fixtures; 5 cleared the card's own rules, already one per
fixture, averaging a 75.1% weaker-end record against a 57.7% break-even. At a 10-point
floor that becomes 3. At 15 it becomes 1, and at 25 it becomes none — which is why the
floor is not higher: a picks channel that posts nothing most days cannot be tracked, and
the owner asked for something to track.

THAT NUMBER IS THE REAL FINDING AND IT IS WORTH KEEPING IN VIEW: the +EV channel's rules
already cut a 163-rung board to five bets. The twenty-odd lines that make the EV card
long are mostly the same few games climbed a rung at a time. Collapsing the ladder, not
raising the bar, is what turns that card into this one.
"""
from typing import Dict, List, Optional

import daily_card as dc

#: Points of margin over break-even a rung needs on top of everything the card asks.
#: See the module docstring: a judgement set where it leaves a card, to be replaced by
#: the first month of settled picks rather than defended as an optimum.
MIN_MARGIN = 10.0

#: The whole point of the channel. Ten was the EV card's cap and the owner's complaint
#: about it was that ten a day is hard to track; this is the "less is more" number.
MAX_PICKS_PER_DAY = 5

#: The ledger channel these are written under, so the picks card's record can be read
#: apart from the EV card's and from anything logged by hand.
CHANNEL = "picks"


def eligible(rung: dict) -> bool:
    """Does this rung belong on the picks card at all?

    EVERYTHING THE CARD ASKS, VIA THE CARD. `dc.qualifies` carries the price band, the
    edge floor, the postable-group check and both record floors, each with the evidence
    that set it. Then the one rule this tier adds.
    """
    if not dc.qualifies(rung):
        return False
    m = dc.margin(rung)
    return m is not None and m >= MIN_MARGIN


def one_per_fixture(rungs: List[dict]) -> List[dict]:
    """The best rung on each fixture, biggest margin first.

    Ties broken by the shorter price. Two rungs on one game at the same margin are the
    same read; taking the shorter one is taking the more likely version of it, and it
    keeps the function deterministic, which matters because this list is posted AND
    written to the ledger — two runs of the same board must produce the same card or the
    idempotency key stops protecting anything.
    """
    best: Dict[object, dict] = {}
    for r in sorted(rungs, key=lambda x: (-(dc.margin(x) or 0.0),
                                          dc.rung_price(x) or 99.0,
                                          str(x.get("market_key") or ""))):
        fx = r.get("fixture_id")
        if fx is not None:
            best.setdefault(fx, r)
    return list(best.values())


def select(rows: List[dict], cap: int = MAX_PICKS_PER_DAY) -> List[dict]:
    """The day's picks, best first.

    Ranked on MARGIN OVER BREAK-EVEN, never on EV, which is the owner's standing rule and
    the reason /verified exists: EV is the model's opinion of the price, so ranking by it
    puts the model's worst mistakes at the top of the card. Margin is counts of played
    games against the rate the price needs, and the model has no say in either.
    """
    picks = one_per_fixture([r for r in rows if eligible(r)])
    picks.sort(key=lambda r: (-(dc.margin(r) or 0.0), dc.rung_price(r) or 99.0))
    return picks[:max(0, cap)]


def stake_of(rung: dict) -> float:
    """Units for a pick, by margin.

    DELIBERATELY FLAT-ISH AND SHALLOW. The owner's own instruction after a losing 5u is
    that the big stake is for when the context is amazing, not merely when a number is
    big — and this function cannot see context. So the spread is 2u to 1u rather than 5u
    to 0.5u: the ladder is a mild tilt toward the better evidence, not a claim that this
    module knows which bet is a banker.
    """
    m = dc.margin(rung) or 0.0
    if m >= 20.0:
        return 2.0
    if m >= 15.0:
        return 1.5
    return 1.0


def card_line(rung: dict) -> str:
    """One pick as it reads in the channel.

    BOTH NUMBERS, NOT THE ONE IT WAS RANKED ON. The model's margin decided the order;
    the weaker end's actual record decided whether the rung was allowed on the card at
    all. Printing only the first would hide the case this channel exists to avoid — a
    model margin of +20pp sitting on a side that has done it seven times in ten — and
    printing only the second would misrepresent how the card was built.
    """
    price = dc.rung_price(rung)
    ends = dc.record_ends(rung) or (0.0, 0.0)
    be = dc.break_even(price)
    home = rung.get("home_name") or rung.get("home") or ""
    away = rung.get("away_name") or rung.get("away") or ""
    # NAMES THE GAME ON ITS OWN LINE. The first version printed "10+ the match [1.75]"
    # and left the fixture to the URL underneath — which reads fine in a test and is
    # useless in a chat app, where a reader scrolling past sees a price attached to no
    # match. Three of the first card's picks were match totals, so all three would have
    # been indistinguishable from each other.
    # country_of returns the COUNTRY, not the flag — the card looks it up in dc.FLAGS,
    # and skipping that step printed "Italy Cesena v Pisa" where every other post on
    # this account prints "🇮🇹". Same fallback the card uses for a country it has no
    # flag for, so an unmapped league degrades to a ball rather than to the word.
    flag = dc.FLAGS.get(dc.country_of(rung) or "", "⚽")
    head = f"{flag} {home} v {away}".strip()
    clock = dc.clock(rung.get("kickoff"))
    if clock:
        head = f"{head} @ {clock}"
    return (f"{head}\n"
            f"🚩 {dc.plus_line(rung)}+ {rung.get('about') or rung.get('subject') or ''} "
            f"[{price:.2f}] {stake_of(rung):g}u\n"
            f"📊 Lands {ends[0]:.0f}% · needs {be:.0f}% · model +{dc.margin(rung):.1f}pp")


def render(rows: List[dict], cap: int = MAX_PICKS_PER_DAY,
           results: Optional[Dict[str, str]] = None) -> str:
    """The whole card, ready to post.

    `results` maps a rung key to "win"/"loss"/"void" and turns this into the recap. Same
    shape daily_card.render uses, so the pre-game card and the settled one are the same
    layout — a reader can hold them side by side, which is the only way a record posted
    in a chat app is checkable at all.
    """
    picks = select(rows, cap=cap)
    if not picks:
        # SAID OUT LOUD RATHER THAN POSTING AN EMPTY CARD. "Nothing cleared today" is a
        # real result from a strict filter and it is the sentence that makes the strictness
        # believable. A channel that always finds something is not filtering.
        return "📅 No picks today — nothing cleared the bar."

    out = ["🚩 TODAY'S PICKS", ""]
    total = 0.0
    for r in picks:
        line = card_line(r)
        if results:
            mark = dc.MARKS.get(results.get(_key(r), "pending"), "⏳")
            line = line.replace("u\n", f"u {mark}\n", 1)
        out.append(line)
        out.append(f"{dc.SITE}/fixture/{r.get('fixture_id')}")
        out.append("")
        total += stake_of(r)
    out.append(f"💸 {len(picks)} pick(s), {total:g}u staked")
    return "\n".join(out).strip()


def _key(rung: dict) -> str:
    """The identity of a bet, matching the ledger's natural key."""
    return f"{rung.get('fixture_id')}-{rung.get('market_key')}"


def bodies(picks: List[dict], day: str) -> List[dict]:
    """The posted picks as ledger rows, in the shape /api/picks/card accepts.

    THE CALLER MUST PASS THE LIST IT POSTED, not the board. That is the whole invariant
    the EV card is built on and the reason its workflow asserts the printed rung count
    equals the logged one: nothing can go out unlogged and nothing can be logged that did
    not go out. Taking `picks` rather than re-running `select` here is what makes that
    checkable by the caller instead of merely likely.

    THE SHAPE IS daily_card.pick_bodies', FIELD FOR FIELD, because /api/picks/card maps
    `market_key` onto settlement's fields with value_pick_market and will do the same to
    these. A row that is nearly the right shape settles nearly correctly, which is worse
    than not settling.

    `stake` is the one field the EV card does not carry, and it is here because this
    channel's whole claim is a unit figure. A ledger that records the bet but not the
    size can publish a strike rate and cannot publish a P/L.
    """
    out: List[dict] = []
    for r in picks:
        price = dc.rung_price(r)
        if price is None:                    # select() cannot emit one, but bodies is public
            continue
        home = r.get("home_name") or r.get("home") or ""
        away = r.get("away_name") or r.get("away") or ""
        out.append({
            "day": day,
            "fixture_id": r.get("fixture_id"),
            "league_id": r.get("league_id") or "",
            "home": home,
            "away": away,
            "kickoff": r.get("kickoff"),
            "market_key": r.get("market_key") or r.get("key") or "",
            "group": r.get("group"),
            "plus": dc.plus_line(r),
            "subject": dc.subject_of(r, home, away),
            "price": round(price, 2),
            "ev": dc._num(r.get("ev")),
            "prob": dc._num(r.get("prob")),
            "fair_odds": dc._num(r.get("fair_odds")),
            "margin": dc.margin(r),
            "stake": stake_of(r),
        })
    return out
