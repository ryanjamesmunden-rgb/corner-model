"""Does each side's own record actually support the price?

WHY THIS EXISTS. The boards rank by EV, and EV is the model's opinion of the price. When
the model is wrong the EV is wrong in the same direction and the biggest numbers on the
board are its biggest mistakes — that is not a theory, it is what the card keeps doing:

    Peterborough 6+ @ 2.20, EV +41%, model 64%  ->  4 of their last 19 away games. 21%.
    Barnsley     6+ @ 2.22, EV +55%, model 70%  ->  8 of 19 at home. 42%, needs 45%.

Both were the top of the board. Both fail on the one question nobody was asking: has this
side, at this venue, actually done it often enough to pay for this price? That question
needs no model. It is a count of games that have been played, divided by the games played,
against the number the price implies — and it has caught every bad pick on the card for a
week.

SO THIS GRADES A PRICED RUNG AGAINST BOTH ENDS OF IT. The attacking side's record at the
line, and the defence's record of conceding it, each against break-even. A rung passes
only when BOTH clear: one side clearing is half an argument, and the half that fails is
usually the one that settles the bet.

AND IT CARRIES THE BLOWOUT COLUMN, which is the other way these lose. A team total is a
bet against its own side winning comfortably — Catanzaro average 4.0 corners in the seven
home games they won by two or more, on a 5+ line — and nothing on a price tells you that.
A match total is immune to it, because when one side goes clear the other chases, so the
same column is a reason for confidence there rather than against it.

NOTHING HERE IS MODELLED. Every number is a count of played games. That is the point: it
is the independent check on a board that is otherwise marking its own homework.
"""
from typing import Dict, List, Optional

#: Below this a venue record is not a record. Ten would be better and would silence half
#: the board in the smaller leagues, where a side has eight games on file and the bet is
#: still worth looking at — so the floor is low and the count is always printed beside the
#: rate, which is the honest way to show a thin sample rather than hiding it.
MIN_GAMES = 6

#: Goals clear before a win counts as comfortable, matching missReasons.js on the front
#: end so the two never disagree about which games they mean.
COMFORTABLE_MARGIN = 2


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


#: The two shapes a played match arrives in, and which field means what.
#:
#: THE BUG THIS EXISTS TO FIX, caught in production on the first real call. A match
#: document in the database stores `corners_for` / `corners_against`; the API's `recent`
#: serializer renames them to `won` / `conceded` before they reach a browser. This module
#: was written against the second shape — the tests use it, and so did the offline run
#: over downloaded fixture payloads — and then fed the first. Every lookup missed, every
#: record came back 0/0, and the whole card rendered as "thin" with sixty rows on it: not
#: an error, not an empty screen, just a verification that silently verified nothing.
#:
#: Accepting both is right rather than merely convenient. The same check has to run
#: server-side off raw documents and client-side off serialized ones, and a module that
#: only reads one of them is a module with a silent half.
_FIELDS = (("won", "corners_for"), ("conceded", "corners_against"),
           ("gf", "goals_for"), ("ga", "goals_against"))


def normalise(m: dict) -> dict:
    """One played match in the shape this module reads, from either store.

    `total` is derived when it is absent rather than required: the serializer computes it
    and the raw document does not carry it at all, so a match-total check against raw
    documents would find nothing without this.
    """
    if not isinstance(m, dict):
        return {}
    out = {"home": m.get("home")}
    for canon, raw in _FIELDS:
        v = m.get(canon)
        out[canon] = _num(v) if v is not None else _num(m.get(raw))
    total = _num(m.get("total"))
    if total is None and out["won"] is not None and out["conceded"] is not None:
        total = out["won"] + out["conceded"]
    out["total"] = total
    # THE OPPONENT'S NAME RIDES ALONG, unnumbered. Nothing in this module reads it, but
    # this is the single door every game comes through — the reason given above — and a
    # caller that wants to SHOW the games rather than count them had no other way to get
    # it, leaving it to re-filter the raw documents and re-derive the corner fields,
    # which is how two versions of one record end up on a page disagreeing.
    out["opponent"] = m.get("opponent") or ""
    return out


def venue_games(matches: List[dict], is_home: bool) -> List[dict]:
    """A side's games at the venue it is about to play at, in one shape.

    The whole check is venue-split because the price is: a team's home corner record and
    its away one are different quantities, and the board, the ladder and the chart all
    split them already. A pooled record here would disagree with every other number on
    the screen about which games it means.

    Normalising HERE rather than at each call site is deliberate: this is the single door
    every game comes through, so a caller cannot forget and get a silently empty record.
    """
    return [normalise(m) for m in (matches or [])
            if bool(m.get("home")) is bool(is_home)]


def record_at(games: List[dict], line, key: str = "won",
              direction: str = "over") -> Optional[Dict]:
    """How often these games settled `line` on `key`, or None when there are too few.

    DIRECTION, BECAUSE AN UNDER IS A CLAIM TOO. This counted `v >= ln` and nothing else,
    which made the whole record check an overs-only instrument: build_markets has priced
    `home_under`, `away_under` and `total_under` on every fixture since the ladder was
    widened, and not one of them could be strike-rate tested. On one board 180 under
    rungs cleared the EV floor with no way to ask how often either side had actually done
    it.

    The line is the same integer either way and only the comparison flips. An over at 5
    is `v >= 5`; the under beside it is `v < 5`, so the two are exact complements and
    their percentages sum to 100 on the same games. That is the property worth having:
    a reader can see both halves of a market and know the pair is consistent.
    """
    ln = _num(line)
    if ln is None:
        return None
    hit = (lambda v: v < ln) if direction == "under" else (lambda v: v >= ln)
    vals = [_num(m.get(key)) for m in (games or [])]
    vals = [v for v in vals if v is not None]
    if len(vals) < MIN_GAMES:
        return {"hits": sum(1 for v in vals if hit(v)), "games": len(vals),
                "pct": None, "thin": True}
    hits = sum(1 for v in vals if hit(v))
    return {"hits": hits, "games": len(vals),
            "pct": round(hits / len(vals) * 100, 1), "thin": False}


def break_even(price) -> Optional[float]:
    """The strike rate a price has to beat to make money at flat stakes."""
    p = _num(price)
    return round(100.0 / p, 1) if p and p > 1 else None


def blowout(games: List[dict]) -> Optional[Dict]:
    """What this side's corners do when it wins comfortably.

    The column that explains the losses nobody sees coming. Returns the comfortable-win
    games alongside the rest, so the caller can show the gap rather than a bare average
    that means nothing without something to compare it to.
    """
    big, rest = [], []
    for m in games or []:
        gf, ga, won = _num(m.get("gf")), _num(m.get("ga")), _num(m.get("won"))
        tot = _num(m.get("total"))
        if won is None or gf is None or ga is None:
            continue
        (big if gf - ga >= COMFORTABLE_MARGIN else rest).append((won, tot))
    if not big:
        return None
    mean = lambda xs, i: round(sum(x[i] for x in xs if x[i] is not None)
                               / max(1, len([x for x in xs if x[i] is not None])), 2)
    return {"games": len(big), "own": mean(big, 0),
            "total": mean(big, 1) if any(x[1] is not None for x in big) else None,
            "own_other": mean(rest, 0) if rest else None,
            "total_other": (mean(rest, 1) if rest and any(x[1] is not None for x in rest)
                            else None),
            "other_games": len(rest)}


# THE TOP-STAKE FLOOR. A margin is a comparison against the price, and the price is not a
# fixed yardstick: break-even falls as the price lengthens, so the same +30pp margin means a
# 78% record at 2.05 and a 24% record at 6.00. Measured over one board's 109 rungs, price
# against the weaker end's record came out at r = -0.76 while price against margin was only
# r = -0.26 — i.e. ranking on margin alone quietly ranks on price, and the top of the list
# fills with long prices whose records are poor. Blackpool 6+ @2.85 topped a board at
# +31.6pp on a 67% weaker end and got 3 corners. An absolute floor is what the margin cannot
# express: the record has to be good in its own right, not merely better than a long price
# needs.
MIN_RECORD_WEAK = 70.0
MIN_RECORD_BOTH = 60.0


def stake_tier(weak: Optional[float], strong: Optional[float],
               margin: Optional[float]) -> str:
    """"top", "standard" or "none" — which stake this rung's evidence can carry.

    "top" needs the margin AND both absolute floors. "none" means it should not be backed
    at any stake. An unknown record is "none", never "standard": a rung nobody has enough
    games to judge is not a smaller version of a good bet.
    """
    if margin is None or weak is None or strong is None:
        return "none"
    if margin < 0:
        return "none"
    if weak >= MIN_RECORD_WEAK and min(weak, strong) >= MIN_RECORD_BOTH:
        return "top"
    return "standard"


def check(rung: dict, team_games: List[dict], opp_games: List[dict]) -> dict:
    """One priced rung, graded against both ends of it.

    `rung` carries subject ("team" / "opponent" / "match"), line, price and ev. The two
    game lists are already venue-filtered by the caller — this does no selecting of its
    own, for the same reason `venue_games` exists.

    A MATCH RUNG IS CHECKED ON TOTALS AT BOTH ENDS rather than on one side's corners,
    because that is the bet: the two sides' match totals at their respective venues are
    the only two populations that bear on it.
    """
    subject = rung.get("subject")
    # OVER UNLESS THE RUNG SAYS OTHERWISE, so every caller that predates unders keeps the
    # behaviour it had.
    direction = (rung.get("direction") or "over").lower()
    line, price = rung.get("line"), _num(rung.get("price") or rung.get("book_odds"))
    be = break_even(price)
    if subject == "match":
        a = record_at(team_games, line, "total", direction)
        b = record_at(opp_games, line, "total", direction)
        labels = ("home totals", "away totals")
    elif subject == "opponent":
        # The bet is on the OTHER side's corners: their record for, this side's record
        # of conceding them.
        a = record_at(opp_games, line, "won", direction)
        b = record_at(team_games, line, "conceded", direction)
        labels = ("their record", "conceded")
    else:
        a = record_at(team_games, line, "won", direction)
        b = record_at(opp_games, line, "conceded", direction)
        labels = ("own record", "opponent concedes")
    # BOTH ENDS STILL HAVE TO CLEAR, AND ON AN UNDER THEY MEAN THE OPPOSITE THING: the
    # attacking side's record of NOT reaching the line, and the defence's record of not
    # conceding it. The labels are unchanged because they name the population, not the
    # direction — "own record" reads correctly either way once the line says "under".

    pcts = [x["pct"] for x in (a, b) if x and x["pct"] is not None]
    # THE WEAKER END IS THE VERDICT. A rung whose attacking side clears comfortably and
    # whose opponent does not is not a half-pass, it is a bet with a hole in it, and the
    # hole is usually what settles it.
    margin = (round(min(pcts) - be, 1) if pcts and be is not None and len(pcts) == 2
              else None)
    weak = min(pcts) if len(pcts) == 2 else None
    strong = max(pcts) if len(pcts) == 2 else None
    return {
        **rung,
        "break_even": be,
        "sides": [{"label": labels[0], **(a or {})}, {"label": labels[1], **(b or {})}],
        "margin": margin,
        # The two record ends as numbers, so a caller ranking or staking does not have to
        # re-derive them from `sides` and risk reading the stronger end as the verdict.
        "weak_pct": weak,
        "strong_pct": strong,
        "stake_tier": stake_tier(weak, strong, margin),
        # `None` is not a fail. A rung nobody has enough games to judge is unknown, and
        # printing it as a rejection would quietly bury every smaller league.
        "passes": (None if margin is None else margin >= 0),
        "thin": bool((a or {}).get("thin") or (b or {}).get("thin")),
    }


def rank(checked: List[dict]) -> List[dict]:
    """Best first: the ones that pass, by how far, then the unknowns, then the fails.

    Sorted on the MARGIN over the price rather than on EV, which is the whole point —
    the board already sorts by EV and that is what put a 21% record at the top of it.

    AND WITHIN THE PASSES, THE ABSOLUTE FLOOR COMES BEFORE THE MARGIN. Sorting on margin
    alone is a second version of the same mistake: because break-even falls as the price
    lengthens, the biggest margins collect at the long end of every ladder. So a rung that
    clears `stake_tier` "top" outranks one that merely passes, and margin only breaks ties
    inside each tier.
    """
    order = {"top": 0, "standard": 1, "none": 2}
    def key(c):
        tier = 0 if c.get("passes") else (1 if c.get("passes") is None else 2)
        stake = order.get(c.get("stake_tier") or "none", 2)
        return (tier, stake, -(c.get("margin") if c.get("margin") is not None else -999))
    return sorted(checked, key=key)
