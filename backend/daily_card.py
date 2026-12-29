"""The day's board, in the channel's own layout: one block per fixture, ten games a day.

WHY A NEW CARD. value_card prints the free channel's list of bets and free_results_card
prints the day's winners and losers in two groups. Neither is this shape, which is a
fixture-by-fixture ladder posted BEFORE the games and then posted again afterwards with
the result stamped on each rung. The same block appears twice, so a reader can hold the
two side by side and check the claim against what happened — which is the whole reason to
post the result in the same layout rather than as a tally.

TEN GAMES AND FOUR RUNGS, AND THE CAPS ARE THE POINT. The reason given was "it's hard to
track", which is about the person keeping the record rather than about the reader. A day
whose results nobody settles is a day of claims that read as evidence while proving
nothing, so the limits are enforced here rather than left to whoever is pasting.

Ten games alone did not achieve it. Ten games of whole ladders came to 88 bets on the
first day this was run, against the two-to-four rungs a fixture carried in the specified
example, so the fixture cap bounds the reading and MAX_RUNGS_PER_FIXTURE bounds the
tracking. MAX_ODDS bounds the third thing — see its own note.

RANKED ON MARGIN OVER BREAK-EVEN, NEVER ON EV. verified.rank already says why at length —
"the board already sorts by EV and that is what put a 21% record at the top of it". EV is
`prob * price - 1`, so it grows with the price, and a ladder sorted by it leads with its
longest rung every time. The margin here is in probability points:

    margin = prob - 1 / price            (equivalently, EV / price)

which is the same edge measured per unit of price, so a 1.62 at +18.6% (11.5pp) outranks
a 6.20 at +58.1% (9.4pp). Those two are Casa Pia 3+ and Casa Pia 6+ from the day this
layout was specified, and they are the exact pair the ranking exists to order correctly.

NOT verified's MARGIN, and the difference is worth stating. verified.check measures the
margin off PLAYED-GAME RECORDS — the weaker of "own record" and "opponent concedes" — which
is stronger evidence than a model probability, because it is counted rather than modelled.
It needs both sides' venue-filtered game lists per rung, which this builder is not handed.
So this ranks on the model's own number, consistent with the `Model:` figure printed on
every line of the card, and nothing here claims to be the record-based check.
"""
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
except ImportError:                                     # pragma: no cover - py<3.9
    ZoneInfo = None                                     # type: ignore

#: The strict criteria, as specified. Both floors are deliberately looser than the free
#: channel's (POST_MIN_ODDS 1.80) and tighter than nothing: a 1.62 belongs on this card
#: and a +0.8% edge does not.
MIN_ODDS = 1.60
MIN_EV = 5.0

#: THE BACKSTOP ON A LADDER NOBODY SHOULD CLIMB. bot_cards.posting_rungs refuses to send a
#: long rung at all, and says why: "a book's margin on a long corner count is where this
#: model most often disagrees with it, so the highest EV is nearly always the longest
#: price. Reading's 5+ was 1.73 and the bot sent 8+ at 10.00 — a line nobody running this
#: channel would back."
#:
#: This card posts a ladder rather than one line per side, so without a ceiling it posts
#: that 10.00 too, and the EV column then reads as though the longest rung were the best
#: bet on the page. Today's board had Hibernian 8+ at 9.00 showing +129.6%.
#:
#: 2.50 BECAUSE THE CARD WAS SETTLED AND THE LONG RUNGS ARE WHERE THE LOSSES ARE. This
#: was 7.00 on the reasoning that the specified example ran to 6.90 (Famalicao 6+), "so
#: this excludes nothing that was actually being posted by hand". That reasoning had no
#: results behind it. The card of 19 December then became the first one graded in full —
#: 28 fixtures, 56 rungs, every corner count checked — and it says the opposite:
#:
#:     price band    landed      1u flat ROI
#:     1.60-1.99      8/12         +13.8%
#:     2.00-2.49      9/14         +41.4%
#:     2.50-3.49      2/11         -53.4%
#:     3.50-4.99      2/7          +14.6%
#:     5.00+          0/12        -100.0%
#:
#: Nothing at 5.00 or longer landed at all. Flat-staking all 56 lost 9.40u (-16.8%);
#: cutting at 2.50 left 26 rungs that won 17 and made 7.45u (+28.7%).
#:
#: THE CEILING IS ALSO THE PROBABILITY FLOOR, which is why it is one rule and not two.
#: Every rung on that card priced at or under 2.50 was already above 55% on the model's
#: own number — the same 26 rungs either way — because the long prices ARE the low
#: probabilities. A floor on `prob` would add a second rule that selects nothing new.
#:
#: WHAT THIS NUMBER IS AND IS NOT. 2.50 is where the evidence says the losses start, not
#: a tuned optimum: 2.20 (+20.5%), 2.50 (+28.7%) and 3.00 (+20.6%) are one day apart on
#: 26 bets and well inside noise. What survives across the sample is the shape — the two
#: short bands profitable, 2.50-3.49 badly negative, 5.00+ a total loss — so the ceiling
#: sits at the top of the last band that made money and is not worth moving by 0.10.
#:
#: It does cut rungs that were being posted by hand, Famalicao 6+ at 6.90 among them.
#: That is the change, and the 56 graded rungs are the reason for it.
MAX_ODDS = 2.50

#: Ten GAMES, not ten bets.
MAX_GAMES_PER_DAY = 10

#: AND A LIMIT ON RUNGS, because the games cap alone did not do what it was for. The stated
#: reason for ten games was "it's hard to track" — a statement about settling the record —
#: and ten games of whole ladders came to 88 bets on the first day it was tried, against
#: the two-to-four rungs a fixture carried in the specified example. Capping the fixtures
#: without capping the ladder caps the reading and not the tracking.
MAX_RUNGS_PER_FIXTURE = 4

#: Only what the ledger can settle. Mirrors bot_cards.POSTABLE_GROUPS for the same reason:
#: a rung server.value_pick_market refuses to freeze is a claim that can never be graded,
#: and this card's entire purpose is to be graded later.
POSTABLE_GROUPS = ("home", "away", "total")

#: The clock the post is read on. Kick-offs are stored in UTC; a 20:45 CET game is a
#: quarter to eight to a reader in London, and printing 19:45 under a "Monday" header that
#: was computed in UTC is how a late game ends up filed on the wrong day.
DISPLAY_TZ = "Europe/London"

#: Keyed on the country already carried by LEAGUE_META and CUP_META, so a league added
#: there needs nothing here unless its country is new. "Europe" covers the three UEFA
#: competitions.
FLAGS = {
    "Argentina": "🇦🇷", "Australia": "🇦🇺", "Austria": "🇦🇹", "Belgium": "🇧🇪",
    "Brazil": "🇧🇷", "Denmark": "🇩🇰", "England": "🏴󠁧󠁢󠁥󠁮󠁧󠁿", "Europe": "🇪🇺",
    "France": "🇫🇷", "Germany": "🇩🇪", "Greece": "🇬🇷", "Italy": "🇮🇹",
    "Japan": "🇯🇵", "Netherlands": "🇳🇱", "Norway": "🇳🇴", "Poland": "🇵🇱",
    "Portugal": "🇵🇹",
    "Scotland": "🏴󠁧󠁢󠁳󠁣󠁴󠁿", "Spain": "🇪🇸", "Sweden": "🇸🇪", "Switzerland": "🇨🇭",
    "Turkey": "🇹🇷", "USA": "🇺🇸",
}

#: A rung's result, as the card marks it. Pending is marked rather than blanked: a game
#: whose corners have not synced is not a loss, and an empty space would read as one.
MARKS = {"win": "✅", "loss": "❌", "void": "↩️", "pending": "⏳"}

SITE = "thecornermodel.com"


def _num(v) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def rung_price(rung: dict) -> Optional[float]:
    """The bookmaker's price on a rung, whichever field it arrived in.

    TWO MODULES DISAGREED ON THE FIELD NAME AND NOBODY NOTICED. A row from
    `/api/verified` carries `price`; this file read `book_odds`, which on that row is
    None. So every check here answered "no price, does not qualify" on exactly the rows
    the card is built from, and the failure looks like a quiet day rather than a bug —
    an empty card is a thing that legitimately happens.

    `verified.py` already read both for this reason; this is the same line, in the one
    place the rest of the file can call. Nothing was broken in production because nothing
    in the backend calls this module yet, which is also why it went unseen.
    """
    return _num(rung.get("price")) or _num(rung.get("book_odds"))


def break_even(price) -> Optional[float]:
    """The win rate a price needs, in percentage points. 2.00 -> 50.0."""
    p = _num(price)
    return None if not p or p <= 0 else 100.0 / p


def margin(rung: dict) -> Optional[float]:
    """Model probability less break-even, in percentage points. None when unmeasurable.

    This is the ranking key, and `prob` is read rather than recomputed from the fair odds
    so that the number ranked on is the number printed.
    """
    prob, be = _num(rung.get("prob")), break_even(rung_price(rung))
    return None if prob is None or be is None else round(prob - be, 2)


#: THE RECORD FLOOR, AND WHY MARGIN ALONE WAS NOT ENOUGH.
#:
#: `margin` below ranks on record minus break-even, which was chosen over EV because EV
#: grows with the price. It turns out margin does too, just more quietly. Over the 109
#: rungs on the board of 13 December:
#:
#:     price 1.30-1.80   avg weaker record 78.7%   avg margin 15.4pp
#:     price 1.80-2.30                     65.1%                14.8pp
#:     price 2.30-3.00                     49.3%                11.5pp
#:     price 3.00-4.50                     38.2%                11.0pp
#:     price 4.50+                         24.3%                 8.5pp
#:
#: Price against the weaker record is r = -0.76; price against margin only r = -0.26. So
#: the margin is nearly FLAT while the strike rate collapses from 79% to 24%, and ranking
#: on it treats a 24% shot at 5.00 as near the equal of a 79% shot at 1.50.
#:
#: FOUND THE EXPENSIVE WAY. Blackpool 6+ at 2.85 led the card of 12 December on +31.6pp
#: with records of 7/10 and 6/9 — the biggest margin and the WORST records of the three
#: candidates that day. It got 3 corners in a 3-1 defeat, outshot 23-8. Basel (8/10 and
#: 8/10) and Start (10/11 and 7/9) both had better records and smaller margins.
#:
#: So a rung now has to clear an ABSOLUTE bar as well as a relative one: the weaker end
#: at MIN_RECORD_WEAK and neither end below MIN_RECORD_BOTH.
MIN_RECORD_WEAK = 70.0
MIN_RECORD_BOTH = 60.0


def record_ends(rung: dict) -> Optional[Tuple[float, float]]:
    """(weaker, stronger) as percentages from a rung's `sides`, or None when unchecked.

    `sides` is what verified.check attaches: one entry per end of the bet, each with
    `hits` and `games`. A rung that never went through that check has none, and None
    here means "not known" rather than "zero" — see `qualifies` for why that is refused
    rather than waved through.
    """
    sides = rung.get("sides") or []
    pcts = [s["hits"] / s["games"] * 100.0 for s in sides
            if isinstance(s, dict) and s.get("games")]
    return (min(pcts), max(pcts)) if len(pcts) >= 2 else None


def clears_record(rung: dict) -> bool:
    """Both ends of the bet have actually happened often enough to stake on.

    UNKNOWN IS REFUSED, NOT WAVED THROUGH. A rung with no `sides` has not been through
    the record check, and admitting it would make the floor silently optional — the card
    would look like it had one while the rungs that most need it, the ones nobody
    checked, sailed past. Every rung on this card comes off the verified board, which
    attaches `sides` to all of them, so refusing costs nothing real.
    """
    ends = record_ends(rung)
    if ends is None:
        return False
    weak, strong = ends
    return weak >= MIN_RECORD_WEAK and min(weak, strong) >= MIN_RECORD_BOTH


def qualifies(rung: dict, require_record: bool = True) -> bool:
    """Does this rung meet the strict criteria?

    PRICE AND EDGE AND GRADEABILITY, all three. The group check is not a formatting
    concern: an under or a both-teams rung cannot be frozen, so posting one would put a
    claim on the card that never settles.

    AND THE RECORD, which is the fourth and was added after Blackpool — see
    MIN_RECORD_WEAK. `require_record` exists so the price-and-edge rules can still be
    tested on their own; it is not a way to post a card without the floor.
    """
    if rung.get("group") not in POSTABLE_GROUPS:
        return False
    price, ev = rung_price(rung), _num(rung.get("ev"))
    if price is None or ev is None:
        return False
    if not (MIN_ODDS <= price <= MAX_ODDS and ev >= MIN_EV):
        return False
    return clears_record(rung) if require_record else True


def pick_rungs(rungs: List[dict], cap: int = MAX_RUNGS_PER_FIXTURE) -> List[dict]:
    """At most `cap` rungs from one fixture: the safe line on each side, then second ones.

    ONE PER SIDE BEFORE A SECOND ON ANY SIDE, taking each side's LOWEST line first. The
    posting rule this channel has always run on is per side and lowest-first, and a plain
    "four lowest lines on the fixture" breaks that: a team ladder starting at 6+ and a
    match-total ladder starting at 10+ are not comparable by line number, so the four
    lowest would be four team rungs and the totals would never appear on a card that was
    asked to carry them. Cordoba on 7 December is exactly that shape.

    Returned in line order, which is how the card prints them.
    """
    by_side: Dict[str, List[dict]] = {}
    for r in rungs:
        by_side.setdefault(str(r.get("group")), []).append(r)
    for side in by_side.values():
        side.sort(key=lambda r: (_num(r.get("line")) or 0.0))
    # Sides ordered by their own lowest line, so the ordering is a property of the ladder
    # rather than of dict insertion.
    order = sorted(by_side.values(), key=lambda s: (_num(s[0].get("line")) or 0.0))
    kept: List[dict] = []
    depth = 0
    while len(kept) < cap and any(len(s) > depth for s in order):
        for side in order:
            if len(kept) >= cap:
                break
            if len(side) > depth:
                kept.append(side[depth])
        depth += 1
    kept.sort(key=lambda r: (_num(r.get("line")) or 0.0))
    return kept


def _ordinal(n: int) -> str:
    # 11th, 12th, 13th rather than 11st, 12nd, 13rd.
    if 10 < (n % 100) < 14:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def _local(iso: Optional[str]) -> Optional[datetime]:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if ZoneInfo is None:                                # pragma: no cover
        return dt
    try:
        return dt.astimezone(ZoneInfo(DISPLAY_TZ))
    except Exception:                                   # pragma: no cover - bad tzdata
        return dt


def day_key(iso: Optional[str]) -> Optional[str]:
    """The local calendar day a kick-off belongs to, as YYYY-MM-DD."""
    dt = _local(iso)
    return None if dt is None else dt.date().isoformat()


def day_label(iso_or_key: Optional[str]) -> str:
    """"Monday 30th November", in the display timezone."""
    dt = _local(iso_or_key if "T" in str(iso_or_key or "") else f"{iso_or_key}T12:00:00+00:00")
    if dt is None:
        return "—"
    return f"{dt.strftime('%A')} {_ordinal(dt.day)} {dt.strftime('%B')}"


def clock(iso: Optional[str]) -> str:
    """"4:00pm" — no leading zero, lowercase meridiem."""
    dt = _local(iso)
    if dt is None:
        return "?"
    return f"{(dt.hour % 12) or 12}:{dt.minute:02d}{'am' if dt.hour < 12 else 'pm'}"


def country_of(row: dict) -> str:
    """The country FLAGS is keyed on, from the row's own field or its league id.

    EVERY FLAG WAS ⚽ AND THE CARD STILL LOOKED FINE IN TESTS. This read `row["country"]`
    alone, which the test fixtures set and a real `/api/verified` row does not: the board
    carries `league_id` and `league_name` and no country at all. So the generator printed
    "⚽ Premier League" for all ten games while every test passed, because the fixtures
    supplied the one field the board omits.

    Resolved from the league id against the same metadata the rest of the app uses, so a
    league added there needs nothing here. Falls back to the row's own value first, which
    keeps the fixtures and any caller that does carry a country working unchanged.
    """
    country = (row.get("country") or "").strip()
    if country:
        return country
    league_id = row.get("league_id") or ""
    if not league_id:
        return ""
    try:
        from leagues_meta import COMPETITION_META
    except ImportError:                                 # pragma: no cover - standalone use
        return ""
    return (COMPETITION_META.get(league_id) or {}).get("country") or ""


def plus_line(rung: dict) -> int:
    """The line as the card PRINTS it: "over 4.5" is posted, and logged, as 5+.

    ONE CONVERSION FOR THE POST AND THE LEDGER. This was inline in render_day, where it
    was the only thing that knew a stored 4.5 is a printed 5. A ledger row built from
    `line` directly would record the 4.5 while the channel read 5+, and the two would
    disagree about which bet was sent — silently, and only visibly once something
    settled. Both callers go through here so they cannot drift.
    """
    line = _num(rung.get("line"))
    return int(line) + 1 if line is not None and line % 1 else int(line or 0)


def pick_bodies(key: str, games: List[dict]) -> List[dict]:
    """The day's rungs as ledger rows — the same bets, in the same order, render_day prints.

    WHY THIS LIVES BESIDE THE RENDERER. The card is generated, pasted into the channel by
    hand, and then has to be settled weeks later against what actually happened. Until now
    the only record of what went out was the pasted message, so every monthly figure on
    the site was typed in from a human tally: db.picks held the model's unattended
    selections and nothing the channel had actually sent. A card that cannot be settled
    produces claims that read as evidence while proving nothing, which is the failure this
    whole module's docstring is about.

    Built from the SAME `games` structure the post is rendered from, in the same pass, so
    the ledger cannot hold a bet the card did not print or miss one it did. A separate
    builder reading the board again would drift the moment the board moved.

    PURE, AND IT DOES NOT MAP THE MARKET. Each row carries `market_key` as the board
    stated it and leaves the mapping onto settlement's fields to value_pick_market, which
    already does exactly that for frozen value picks and is already graded. Two mappings
    of "5+" onto a stored line is how one of them ends up half a corner out.
    """
    out: List[dict] = []
    for g in games:
        for r in g.get("rungs") or []:
            price = rung_price(r)
            if price is None:
                continue
            out.append({
                "day": key,
                "fixture_id": g.get("fixture_id"),
                "league_id": g.get("league_id") or "",
                "home": g.get("home") or "",
                "away": g.get("away") or "",
                "kickoff": g.get("kickoff"),
                "market_key": r.get("market_key") or r.get("key") or "",
                "group": r.get("group"),
                # The printed line, for the record to read the way the post read.
                "plus": plus_line(r),
                "subject": subject_of(r, g.get("home") or "", g.get("away") or ""),
                "price": round(price, 2),
                "ev": _num(r.get("ev")),
                "prob": _num(r.get("prob")),
                "fair_odds": _num(r.get("fair_odds")),
                "margin": r.get("margin"),
            })
    return out


def subject_of(rung: dict, home: str, away: str) -> str:
    """Who the rung is about, named as the card names it."""
    group = rung.get("group")
    if group == "home":
        return home
    if group == "away":
        return away
    return "Match total"


def select(rows: List[dict], max_games: int = MAX_GAMES_PER_DAY) -> List[Tuple[str, List[dict]]]:
    """Qualifying fixtures grouped by local day, each day capped and in kick-off order.

    Returns [(day_key, [fixture, ...]), ...] oldest day first. A fixture carries:
    fixture_id, home, away, league, country, kickoff, rungs — rungs already filtered,
    sorted by line, each with its own `margin`.

    THE CAP IS APPLIED PER DAY ON MARGIN, THEN THE SURVIVORS GO BACK INTO TIME ORDER. A
    post that reads in kick-off order is the one a reader can follow during the day; a
    post that KEEPS the ten best is the one worth following. Those are different sorts, so
    it is two passes and not one.
    """
    by_day: Dict[str, List[dict]] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        ko = row.get("kickoff") or row.get("date")
        key = day_key(ko)
        if key is None:
            continue
        rungs = [r for r in (row.get("ladder") or []) if isinstance(r, dict) and qualifies(r)]
        if not rungs:
            continue
        for r in rungs:
            r["margin"] = margin(r)
        # CAPPED BEFORE `best_margin` IS TAKEN, so a fixture cannot win a place in the day's
        # ten on the strength of a rung that the cap then removes from its own block.
        rungs = pick_rungs(rungs)
        by_day.setdefault(key, []).append({
            "fixture_id": row.get("fixture_id"),
            "home": row.get("home_name") or row.get("home") or "?",
            "away": row.get("away_name") or row.get("away") or "?",
            "league": row.get("league_name") or row.get("league") or "",
            # CARRIED FOR THE LEDGER AND FOR THE FLAG. The ledger cannot accept a pick
            # without it — settlement grades only the competitions the model syncs, and
            # the endpoint checks this against MANAGED_LEAGUE_IDS — and `country` is
            # derived from it, see below.
            "league_id": row.get("league_id") or "",
            "country": country_of(row),
            "kickoff": ko,
            "rungs": rungs,
            # The fixture's claim on a place in the ten: its single best rung. A game with
            # one strong line beats a game with four weak ones, which is the right way
            # round — the cap exists to keep the day settleable, not to reward volume.
            "best_margin": max((r["margin"] for r in rungs if r["margin"] is not None),
                               default=None),
        })
    out = []
    for key in sorted(by_day):
        games = by_day[key]
        games.sort(key=lambda g: (g["best_margin"] is None,
                                  -(g["best_margin"] or 0.0)))
        kept = games[:max(0, max_games)]
        kept.sort(key=lambda g: (str(g.get("kickoff") or ""), str(g.get("home") or "")))
        out.append((key, kept))
    return out


def render_day(key: str, games: List[dict],
               results: Optional[Dict[str, str]] = None) -> str:
    """One day's post. `results` maps a rung's market key to win/loss/void/pending.

    PRE-GAME AND RECAP ARE THE SAME FUNCTION. Passing no results gives the version that
    goes out before the games, with no marks; passing them gives the identical post with
    each rung stamped. Two renderers would drift, and the only thing this card is for is
    that the two posts match.
    """
    lines = [f"📅 {day_label(key)}"]
    for g in games:
        flag = FLAGS.get(g.get("country") or "", "⚽")
        lines.append("")
        lines.append(f"{flag} {g.get('league') or 'Football'} @ {clock(g.get('kickoff'))}")
        lines.append(f"🏟️ {g['home']} v {g['away']}")
        if g.get("fixture_id"):
            lines.append(f"{SITE}/fixture/{g['fixture_id']}")
        for r in g["rungs"]:
            # Stored as "over 4.5" and posted as "5+", the off-by-one bot_cards.plus_line
            # exists to get right. Printing "4.5+" would put a different bet's name beside
            # this bet's price. Shared with pick_bodies so the post and the ledger agree.
            plus = plus_line(r)
            price, ev = rung_price(r), _num(r.get("ev"))
            fair, prob = _num(r.get("fair_odds")), _num(r.get("prob"))
            mark = ""
            if results:
                res = results.get(str(r.get("key") or ""))
                if res:
                    mark = f" {MARKS.get(res, '')}".rstrip()
            who = subject_of(r, g["home"], g["away"])
            lines.append(f"🚩 {plus}+ {who} [{price:.2f}]{mark}")
            bits = []
            if fair is not None:
                bits.append(f"Model: {fair:.2f}" + (f" ({prob:.0f}%)" if prob is not None else ""))
            if ev is not None:
                bits.append(f"EV: {ev:+.1f}%")
            if bits:
                lines.append("📊 " + " ".join(bits))
    return "\n".join(lines)


def render(rows: List[dict], results: Optional[Dict[str, str]] = None,
           max_games: int = MAX_GAMES_PER_DAY) -> List[Tuple[str, str]]:
    """[(day_key, post_text), ...] — one post per day, oldest first."""
    return [(key, render_day(key, games, results))
            for key, games in select(rows, max_games=max_games)]
