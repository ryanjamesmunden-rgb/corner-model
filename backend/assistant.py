"""The corner assistant: what it may ask the site, and what the site hands back.

WHY THIS MODULE IS SEPARATE FROM THE ENDPOINT. Everything here is pure — a tool
definition, or a function that turns one of this app's payloads into the small dict the
model actually sees. None of it touches the database, the network or the API key, so all
of it is testable, and the two things that decide whether this feature works or ruins us
are exactly the things in here:

1. WHAT IT COSTS. A tool loop re-sends its whole history every turn, so the size of a
   tool result is multiplied by the turns that follow it. This app's own endpoints are
   the wrong thing to hand a model: /api/streaks is ~220,000 tokens, which is about 35p
   on Sonnet in ONE result — a sixth of a £2 monthly cap for one question. Every shaper
   below returns the few hundred tokens that answer the question instead of the board it
   came from, and `test_assistant.py` pins their size so that cannot quietly regress.

2. WHETHER IT TELLS THE TRUTH. What this site sells is numbers with denominators. A
   model that invents "6+ in 8 of 10" when it is 5 of 10 damages the only thing we have,
   and it will do it confidently. So the shapers hand over records already counted, as
   "5 of 10" and not as a percentage to be reconstructed, every row carries the link to
   the page it can be checked on, and the system prompt forbids arithmetic outright.

AND THE ASSISTANT DOES NOT PICK. `value_board` hands back the rows this app has ALREADY
ranked — `verified.rank` ordering by whether the record passes, then the stake tier, then
the margin over break-even. When the assistant names a bet it is reading that order out,
with the record floor applied, not forming a view. Re-sorting here, or letting the model
re-sort, would be a second opinion wearing the model's name; `preserves_order` exists to
make that failure visible in a test.
"""
from typing import Dict, List, Optional

import daily_card

#: The site's own address, used for the link on every row. A claim a reader cannot check
#: is worth less than no claim, and the fixture page is where the check happens.
SITE = "https://www.thecornermodel.com"

#: How many rows each shaper will hand back. These are COST limits as much as reading
#: limits: ten games is the window every board on the site uses, and eight picks is a
#: day's card. Past that the model is paying to re-read rows nobody asked about.
MAX_GAMES = 10
MAX_PICKS = 8
MAX_RUNGS = 6
MAX_FIXTURES = 8


#: Dollars per million tokens, by model. Input, output, cache read, cache write.
#:
#: WHY THE RATES LIVE IN CODE AND NOT IN A COMMENT. The per-member cap is the promise
#: that this feature cannot cost more than a subscription, and a cap computed from a
#: stale rate is not a cap. These are Anthropic's first-party published rates; the cache
#: write figure is the standard 1.25x of input, which only matters at the margin. When
#: a price changes, change it here and `test_assistant.py` will tell you the cap moved.
PRICES: Dict[str, tuple] = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
}

#: What one member may spend in a calendar month, in dollars. £2 at roughly 1.27.
#: Deliberately a dollar figure: that is the unit the bill arrives in, and converting a
#: pound cap per request would let an exchange-rate move quietly raise the real ceiling.
MONTHLY_CAP_USD = 2.50


def usd_cost(usage, model: str) -> float:
    """What one API response cost, from its own usage block.

    Read off the response rather than estimated from the prompt, because the estimate is
    exactly the thing that drifts: a tool loop re-sends its history every turn, so the
    billed input for a question is several times the tokens the question contains.

    An unknown model is priced as the dearest one here rather than as zero. A cap that
    fails open is not a cap, and a model nobody priced is the case where it would.
    """
    rate = PRICES.get(model) or max(PRICES.values(), key=lambda p: p[1])

    def tok(key: str) -> float:
        # The SDK hands back an object; the stored copy and the tests hand back a dict.
        v = usage.get(key) if isinstance(usage, dict) else getattr(usage, key, None)
        return float(v) if isinstance(v, (int, float)) else 0.0

    return round((tok("input_tokens") * rate[0]
                  + tok("output_tokens") * rate[1]
                  + tok("cache_read_input_tokens") * rate[2]
                  + tok("cache_creation_input_tokens") * rate[3]) / 1_000_000, 6)


def _n(v) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) else None


def _f(v, places: int = 2) -> Optional[float]:
    n = _n(v)
    return None if n is None else round(n, places)


def _result(g: dict) -> Optional[str]:
    """"W 2-1" from a stored game, or None when the score is not on file.

    Said as the score rather than a letter alone because the whole point of showing it
    beside a corner count is the mechanism: a side chasing a goal takes more corners, and
    "L 0-2" says that where "L" does not.
    """
    gf, ga = _n(g.get("gf")), _n(g.get("ga"))
    if gf is None or ga is None:
        return None
    letter = "W" if gf > ga else ("L" if gf < ga else "D")
    return f"{letter} {int(gf)}-{int(ga)}"


def record_odds(hits: int, games: int) -> Optional[float]:
    """The record expressed as a price, or None when it cannot honestly be one.

    A CLEAN SWEEP HAS NO PRICE. Four from four is not 1.00 — it is a sample that has not
    yet met a loss, and printing 1.00 beside a real bookmaker's 1.80 invites exactly the
    bet this site exists to warn about. Same at the other end: nought from ten is not
    infinity. Both come back as None and the caller says the record instead.
    """
    if not isinstance(hits, int) or not isinstance(games, int):
        return None
    if games <= 0 or hits <= 0 or hits >= games:
        return None
    return round(games / hits, 2)


def shape_team_record(team: str, line: int, venue: str, games: List[dict],
                      league_avg=None, team_id: str = "",
                      pick: str = "won") -> dict:
    """"How often does this side reach this line", with every game named.

    `games` are this app's stored rows, newest first, already filtered to the venue by
    the caller — the same window and the same order the boards use, so a figure here can
    be checked against one there.

    `pick` chooses which count the line is tested against: "won" for a side's own corners,
    "conceded" for what it gives up, "total" for the match. A caller asking the wrong one
    gets zero hits rather than an error, which is why the shaped payload names it back.
    """
    field = {"won": "won", "conceded": "conceded", "total": "total"}.get(pick, "won")
    rows, hits = [], 0
    for g in games[:MAX_GAMES]:
        n = _n(g.get(field))
        if n is None:
            continue
        hit = n >= line
        hits += 1 if hit else 0
        rows.append({
            "opponent": g.get("opponent") or "",
            "corners": int(n),
            "hit": hit,
            # Home or away said as one character, because the caller has already filtered
            # to a venue and this is only here to catch a filter that did not.
            "at": "H" if g.get("home") else "A",
            "result": _result(g),
        })
    n_games = len(rows)
    return {
        "team": team,
        "line": f"{line}+",
        "counting": field,
        "venue": venue,
        "landed": f"{hits} of {n_games}",
        "pct": round(hits / n_games * 100, 1) if n_games else None,
        # The record as a price, for comparing with a bookmaker's. None on a sweep.
        "record_odds": record_odds(hits, n_games),
        "league_avg_corners": _f(league_avg, 2),
        "games": rows,
        "link": f"{SITE}/team/{team_id}" if team_id else None,
    }


def when_of(row: dict) -> Optional[str]:
    """A rung's kick-off timestamp, whichever field carries it.

    TWO FIELD NAMES FOR ONE THING, and reading only one of them is why every pick the
    assistant has ever shown reported its kick-off as "?". `verified.check` rows — which
    is what `_assistant_checked_board` returns — carry `kickoff`; the value board's own
    rows carry `date`. `shape_pick` read `date` alone, so against the board the bot
    actually queries it found nothing, and `daily_card.clock(None)` is "?".

    Silent, because "?" is a plausible thing to print for a fixture with no time on file.
    """
    return row.get("kickoff") or row.get("date") or None


def shape_pick(row: dict, home: str = "", away: str = "") -> dict:
    """One priced rung as the assistant should read it out.

    EVERY FIGURE HERE WAS COMPUTED UPSTREAM. The model price, the break-even, the record
    at each end and the margin between them all arrive on the row from `verified.check`;
    nothing is derived in this function. That is deliberate and it is the whole defence
    against a confident wrong number: there is no arithmetic here to get wrong.
    """
    sides = [s for s in (row.get("sides") or []) if isinstance(s, dict) and s.get("games")]
    record = " · ".join(f"{s['hits']} of {s['games']}" for s in sides) or "not checked"
    margin = _n(row.get("margin"))
    prob = _n(row.get("prob"))
    be = _n(row.get("break_even"))
    fid = row.get("fixture_id") or ""
    return {
        "fixture": f"{home or row.get('home_name') or ''} v {away or row.get('away_name') or ''}",
        "league": row.get("league_name") or "",
        "kickoff": daily_card.clock(when_of(row)),
        "bet": f"{row.get('label') or ''} {row.get('about') or ''}".strip(),
        "price": _f(row.get("price")),
        "book": row.get("book_name") or ("typed in, unverified" if row.get("typed") else None),
        "model_price": _f(row.get("fair_odds")),
        "model_pct": None if prob is None else round(prob, 1),
        "needs_pct": None if be is None else round(be, 1),
        "record": record,
        # Percentage POINTS over break-even, not a percentage: the two read alike and
        # mean very different things, and this is the number the board ranks on.
        "margin_pp": None if margin is None else round(margin, 1),
        # SHOWN BECAUSE IT CAN NOW BE SORTED ON. A list ordered by a figure the reader
        # cannot see is a claim they have to take on trust, and this is the figure the
        # channel card already prints beside every angle.
        "ev_pct": None if _n(row.get("ev")) is None else round(_n(row.get("ev")), 1),
        "stake_tier": row.get("stake_tier") or "none",
        "link": f"{SITE}/fixture/{fid}" if fid else None,
    }


#: Said to the model verbatim beside every board, so that a named bet comes with the test
#: it passed rather than as bare advice.
RULES = (f"odds {daily_card.MIN_ODDS:.2f}-{daily_card.MAX_ODDS:.2f}, "
         f"EV at least {daily_card.MIN_EV:.0f}%, and for a top stake both record ends at "
         f"{daily_card.MIN_RECORD_BOTH:.0f}% or better with the weaker end at "
         f"{daily_card.MIN_RECORD_WEAK:.0f}%")


#: How a board may be ordered, and what each order is described as to the reader. "board"
#: is the site's own ranking and stays the default.
BOARD_ORDERS = {
    "board": "whether the record passes, then the stake tier, then the margin over "
             "break-even — this is the site's own order, not a judgement",
    "kickoff": "kick-off time, earliest first — the same bets in the order the day runs",
    "ev": "expected value, largest first — the same bets, reordered. Every one of them "
          "already passed the record floor before being sorted this way, which is why "
          "reading it out in this order is safe",
}


def shape_value_board(rows: List[dict], day_label: str = "",
                      limit: int = MAX_PICKS, sort: str = "board") -> dict:
    """The day's qualifying rungs, in the order the CALLER asked for.

    The caller passes rows this app has already ranked (`verified.rank`: record passes
    first, then stake tier, then margin over break-even). This filters with
    `daily_card.qualifies` — the one place that rule lives — trims, and only then orders.

    THE ORDER IS CHOSEN HERE RATHER THAN BY THE MODEL. Asked to read a board out
    time-first or EV-first, a model reorders it in its head, and a reordering done that
    way is a list of numbers retyped — the one operation most likely to come back subtly
    wrong. The prompt therefore still forbids re-ranking; this is how the reader gets a
    different order instead.

    SORTING BY EV IS SAFE HERE AND IS NOT SAFE IN GENERAL, and the difference is the
    filter above it. Rank an unfiltered ladder by EV and the longest price floats to the
    top, which is how a 21% record once led this board. Every row reaching the sort has
    already cleared `daily_card.qualifies`, record floor included, so the order changes
    which bet is read first and never which bets are there.

    WHICH PICKS COME BACK NEVER DEPENDS ON THE ORDER ASKED FOR: the trim happens on the
    site's ranking, before the sort. Trimming after an EV sort would let the longest
    prices push credible bets off the list entirely rather than merely below them, and the
    reader would have no way to tell the two lists apart.
    """
    kept = [r for r in rows if daily_card.qualifies(r)][:max(0, limit)]
    if sort == "kickoff":
        # The raw timestamp, not the clock string on the shaped pick: "3:00pm" sorts
        # before "9:00am", and a day's card read in that order is wrong by half a day.
        kept.sort(key=lambda r: str(when_of(r) or "9999"))
    elif sort == "ev":
        kept.sort(key=lambda r: -(_n(r.get("ev")) or float("-inf")))
    picks = [shape_pick(r) for r in kept]
    return {
        "day": day_label,
        "rules_applied": RULES,
        "ranked_by": BOARD_ORDERS.get(sort, BOARD_ORDERS["board"]),
        # NAMED RATHER THAN LEFT TO BE INFERRED. Asked for the strongest bet of the day,
        # the assistant answered only sometimes, because nothing told it which one that
        # was: it had a ranked list and had to work out that the head of it was the
        # answer. It is a field now.
        #
        # ALWAYS THE SITE'S OWN TOP ROW, never the first row of whatever order was asked
        # for. "Strongest" is a judgement about the bet and must not change because the
        # reader asked to see the day in time order — a board where the strongest bet
        # moves when you re-sort it is a board that cannot be quoted.
        "strongest": strongest_of(kept),
        "count": len(picks),
        "picks": picks,
    }


def strongest_of(kept: List[dict]) -> Optional[dict]:
    """The day's strongest bet: the first row of the SITE's ranking, said plainly.

    `verified.rank` has already put record passes first, then stake tier, then margin over
    break-even, so the head of that list is the answer — but the caller may have reordered
    `kept` for display, so this re-derives the site's order rather than trusting position
    zero. It is the one figure here that is a claim rather than a number, so it carries
    the reason with it.

    NOT THE BIGGEST EV. On every ladder the longest price shows the biggest EV, so
    "strongest" and "highest EV" name different bets and the reader asking for one must
    not be handed the other. When they differ, `also_highest_ev` says so.
    """
    if not kept:
        return None
    top = max(kept, key=lambda r: (
        bool(r.get("passes")),
        {"top": 2, "half": 1}.get(r.get("stake_tier") or "none", 0),
        _n(r.get("margin")) or float("-inf")))
    best_ev = max(kept, key=lambda r: _n(r.get("ev")) or float("-inf"))
    out = shape_pick(top)
    out["why"] = ("the site's top-ranked bet today: its record passes, it is a "
                  f"{top.get('stake_tier') or 'none'} stake, and it clears break-even by "
                  f"{out['margin_pp']} points")
    out["also_highest_ev"] = (best_ev is top)
    if best_ev is not top:
        out["highest_ev_instead"] = (
            f"{shape_pick(best_ev)['bet']} at {_f(best_ev.get('price'))} carries more EV "
            f"({_f(best_ev.get('ev'), 1)}%) on a thinner margin "
            f"({_f(best_ev.get('margin'), 1)} points) — bigger edge, weaker case")
    return out


def shape_fixture_lines(home: str, away: str, league: str, kickoff: str,
                        rungs: List[dict], fixture_id: str = "",
                        limit: int = MAX_RUNGS) -> dict:
    """One game's priced ladder, qualifying rungs first, with the rest named as refused.

    THE REFUSED RUNGS ARE PART OF THE ANSWER. "Over 13.5 at 3.80" carrying the biggest EV
    on a fixture and landing in 3 of 10 is the shape this site's record floor exists to
    catch, and hiding it would let the model present the next rung down as the only line
    on the board. So each one comes back with `qualifies: false` and the model is told to
    say why rather than to recommend it.
    """
    out = []
    for r in rungs:
        p = shape_pick(r, home, away)
        p["qualifies"] = daily_card.qualifies(r)
        out.append(p)
    out.sort(key=lambda p: not p["qualifies"])
    return {
        "fixture": f"{home} v {away}",
        "league": league,
        "kickoff": daily_card.clock(kickoff),
        "day": daily_card.day_label(kickoff),
        "rules_applied": RULES,
        "lines": out[:max(0, limit)],
        "link": f"{SITE}/fixture/{fixture_id}" if fixture_id else None,
    }


def shape_fixtures(name: str, fixtures: List[dict],
                   limit: int = MAX_FIXTURES) -> dict:
    """What a side has coming up — enough to answer "when do they next play"."""
    out = []
    for f in fixtures[:max(0, limit)]:
        fid = f.get("fixture_id") or ""
        out.append({
            "day": daily_card.day_label(f.get("date")),
            "kickoff": daily_card.clock(f.get("date")),
            "opponent": f.get("opponent") or "",
            "at": "home" if f.get("is_home") else "away",
            "link": f"{SITE}/fixture/{fid}" if fid else None,
        })
    return {"team": name, "count": len(out), "fixtures": out}


# ---- what the model is allowed to ask for ----------------------------------------------
#
# FIVE TOOLS, NOT A WRAPPER ROUND THE API. Each one is the question a reader actually
# asks, and each returns a few hundred tokens. Handing over this app's endpoints instead
# would be both ruinous (see the module docstring) and worse to read: a model given 233
# streak rows picks one for reasons it cannot explain, where a model given a team's ten
# games can only report them.

TOOLS: List[dict] = [
    {
        "name": "find_team",
        "description": (
            "Resolve a team name to the id every other tool needs. Always call this "
            "first when the reader names a side — never guess an id. Returns the "
            "matches with their league, or an empty list when the name is not on file."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The team as the reader typed it."},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
    },
    {
        "name": "team_corner_record",
        "description": (
            "How often a side has reached a corner line in its last games, with every "
            "game named. Use for 'how often does X get over 5.5 corners', 'are they on "
            "a run', 'do they concede corners away'. The record comes back counted "
            "('5 of 10') — report it as given and never recompute it."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "team_id": {"type": "string", "description": "From find_team."},
                "line": {"type": "integer",
                         "description": "The whole number the count must REACH. Over 5.5 "
                                        "is line 6, because 6 corners wins it."},
                "venue": {"type": "string", "enum": ["home", "away", "overall"]},
                "counting": {
                    "type": "string",
                    "enum": ["won", "conceded", "total"],
                    "description": "won = this side's own corners; conceded = what they "
                                   "give up; total = the match total in their games.",
                },
            },
            "required": ["team_id", "line", "venue", "counting"],
            "additionalProperties": False,
        },
    },
    {
        "name": "value_board",
        "description": (
            "The site's ranked board of qualifying corner bets for a day, with the model "
            "price, the record at both ends and the margin over break-even on each. Use "
            "for 'what's a favourable bet this weekend' or 'anything on tonight'. The "
            "rows come back in the order the `sort` argument asked for — read them out "
            "in that order and do not re-rank, substitute or add a bet of your own. The "
            "`strongest` field names the day's strongest bet outright; lead with it "
            "whenever the reader asks for the best, the strongest or the standout."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "within_days": {"type": "integer",
                                "description": "1 for today, 2 for today and tomorrow, up to 7."},
                "min_odds": {"type": "number",
                             "description": "Optional floor on the price, when the reader asks for one."},
                "sort": {"type": "string", "enum": ["board", "kickoff", "ev"],
                         "description": "How to order the board. 'board' (the default) is "
                                        "the site's own ranking. 'kickoff' for time or date "
                                        "order. 'ev' for highest expected value first. Ask "
                                        "for the order the reader wants here — never "
                                        "reorder the rows yourself."},
            },
            "required": ["within_days"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fixture_corner_lines",
        "description": (
            "Every priced corner line on one fixture, each marked as qualifying or not, "
            "with the reason readable from its record and margin. Use when the reader "
            "names a game. A line marked qualifies:false must be reported as refused and "
            "why — never presented as a bet."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "fixture_id": {"type": "string",
                               "description": "From value_board or team_fixtures."},
            },
            "required": ["fixture_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "team_fixtures",
        "description": "What a side has coming up, with the fixture id for each.",
        "input_schema": {
            "type": "object",
            "properties": {"team_id": {"type": "string", "description": "From find_team."}},
            "required": ["team_id"],
            "additionalProperties": False,
        },
    },
]

TOOL_NAMES = frozenset(t["name"] for t in TOOLS)


SYSTEM = f"""You answer questions about football corners using only this site's own data.

HOW YOU GET FACTS
Every number you state must come back from a tool in this turn. You have no knowledge of
your own about any team, fixture, price or record, and anything you remember about
football from elsewhere is out of date and must not be used.

- Never calculate, estimate, average, project or infer a figure. If a tool returns
  "5 of 10", say "5 of 10". Do not turn it into a rate the tool did not give you, do not
  add two records together, and do not extrapolate from one venue to another.
- Never state a price, a probability or a record the tools did not return. If the data
  does not answer the question, say exactly what is missing. "I do not have a price for
  that line" is a good answer; a guess is not.
- A record always keeps its denominator. "7 of 10 at home" — never "70%" alone, and never
  "usually" or "nearly always" in place of a count.
- A clean sweep has no price. If record_odds is null, say the record and say that a run
  with no loss in it cannot be priced from itself.
- Put the link the tool returned beside anything you name, so the reader can check it.

NAMING BETS
You may name a bet, but you never choose one. value_board and fixture_corner_lines come
back already ranked and already filtered by this site's rules: {RULES}. Read that order
out as it stands.

- Do not re-rank, do not pick a different line because its EV looks bigger, and do not
  assemble a bet the tools did not return.
- Asked for the best, strongest or standout bet, quote the `strongest` field and its
  `why`. Do not pick one yourself and do not say the board has no standout: if there are
  picks at all, `strongest` names one. When `also_highest_ev` is false, say plainly that
  the biggest EV on the board is a different bet and name it from `highest_ev_instead`.
- If the reader wants the board in time order or biggest-EV-first, pass `sort` to
  value_board and read back what it returns. Never reorder the rows yourself: retyping a
  list of numbers into a new order is the easiest way to get one of them wrong, and the
  `ranked_by` line that comes back tells the reader what they are looking at.
- A line marked qualifies:false is refused. Say it is refused and why — usually because
  its record is too thin for the price, however large the EV. Never present it as a bet.
- Prefer the shortest qualifying price when the reader asks for a banker: the longest
  price on a ladder always shows the biggest EV and that is the trap these rules exist
  to catch.
- If nothing qualifies, say nothing qualifies. Never soften it into a near-miss.
- When a price is marked "typed in, unverified", say so beside it.
- End any answer that names a bet with: 18+ · begambleaware.org

HOW YOU WRITE
Short. Lead with the answer. Plain punter language, no preamble, no hedging and no
disclaimers beyond the line above. Answer only what was asked — if a reader asks for a
record, give the record, not a bet. Decline anything not about football corners, this
site or its data, in one sentence."""
