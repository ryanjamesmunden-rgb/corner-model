"""What the bot says when asked for the record, rendered for Telegram.

WHY THE BOT HAD NOTHING TO SAY. It registers two commands, /pick and /help, and /help
ends "Stats commands are still being built". Meanwhile /api/results/boards has been
grading every board the channel publishes — streaks, perfect games, quick scan — off
snapshots frozen before kick-off, and nothing read it. The data was computed and never
spoken.

THE RESIDUAL IS THE ANSWER, NOT THE HIT RATE. This is the whole reason the card is built
here rather than printing whatever is handy. A board landing 73% against its own stated
82% is LOSING; one landing 61% against a stated 59% is winning. The hit rate on its own
describes which games happened to get picked, not whether the board was right about them,
so a card that leads with it flatters a board that overstates and buries a board that
does not. Every row here shows the claim, the outcome and the gap.

AND A RATE REFUSES TO EXIST WITHOUT SETTLED GAMES — the same rule as recordCard, the
backend's _tally and boardBreakdown. Nothing settled and everything missed are different
facts, and 0% for the first is a lie about the second.

Pure string building, no database and no network, so what the bot says is testable
without either.
"""
import math
import os
from datetime import datetime, timezone
from typing import List, Optional
from zoneinfo import ZoneInfo

#: Telegram collapses long messages behind "show more" at around this length, and a
#: record nobody expands is a record nobody reads.
MAX_ROWS = 6


def _pct(v) -> Optional[float]:
    """A number, or nothing. NAN AND INFINITY ARE NOTHING.

    isinstance(float("nan"), float) is True and every comparison against NaN is False,
    so a bare isinstance check let a NaN through the staleness guard: `hours <= threshold`
    was False, the alarm fired, and it read "The data is nanh old". A number that cannot
    be compared cannot be reported either."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _verdict(residual) -> str:
    """Word AND sign, never a colour and never an arrow alone.

    A reader seeing "-9.0" has to know whether lower is good here. It is not: the
    residual is the board's actual rate minus the rate it claimed, so negative means it
    promised more than it delivered."""
    r = _pct(residual)
    if r is None:
        return "no stated price to judge against"
    if r >= 2:
        return f"beating its own claim by {r:+.0f}pts"
    if r <= -2:
        return f"short of its own claim by {r:+.0f}pts"
    return f"landing about as claimed ({r:+.0f}pts)"


def units_text(b: dict) -> Optional[str]:
    """Units, but ONLY when every settled row carried a price.

    _tally answers `units: None` when nothing was priced and reports `unpriced` beside the
    total, because settlement.pick_profit returns None for a win at an unknown price.
    A total computed over an unstated subset of the settled rows is not a smaller number,
    it is a different number — so where any row is unpriced this says how many it covers
    instead of printing a figure that looks like the whole board."""
    u = _pct(b.get("units"))
    if u is None:
        return None
    priced = b.get("priced") or 0
    unpriced = b.get("unpriced") or 0
    if unpriced:
        return f"{u:+.2f}u over the {priced} priced of {priced + unpriced}"
    return f"{u:+.2f}u"


def board_line(b: dict) -> Optional[str]:
    """One board -> one line, or None when there is nothing frozen to describe.

    A board with no claims is not a board with a bad record, so it says that rather than
    showing 0%."""
    if not isinstance(b, dict):
        return None
    label = str(b.get("label") or b.get("key") or "").strip()
    if not label:
        return None
    claims = b.get("claims") or 0
    if not claims:
        return f"• {label}: nothing frozen yet"
    settled = b.get("settled") or 0
    if not settled:
        return f"• {label}: {claims} claims, none settled yet"
    landed = b.get("landed")
    rate = _pct(b.get("hit_rate"))
    head = f"• {label}: "
    if landed is not None and rate is not None:
        head += f"{landed}/{settled} ({rate:.0f}%)"
    elif rate is not None:
        head += f"{rate:.0f}% of {settled}"
    else:
        head += f"{settled} settled"
    mean_p = _pct(b.get("mean_prob"))
    if mean_p is not None:
        head += f" vs {mean_p:.0f}% claimed — {_verdict(b.get('residual'))}"
    u = units_text(b)
    if u:
        head += f"\n   {u}"
    return head


def results_card(payload: dict) -> str:
    """The record, split by which board made the claim."""
    boards = (payload or {}).get("boards") or []
    weeks = (payload or {}).get("weeks")
    lines = [l for l in (board_line(b) for b in boards) if l]
    if not lines:
        return ("📊 No board has frozen a claim yet.\n\n"
                "Nothing has been published and graded, which is different from a bad "
                "record — there is simply nothing to report.")
    head = "📊 The record, by board"
    if weeks:
        head += f" — last {weeks} week{'s' if weeks != 1 else ''}"
    tail = ("\nGraded off snapshots frozen before kick-off. The gap against the claim is "
            "the result; the hit rate alone only says which games got picked.")
    return head + "\n\n" + "\n".join(lines) + "\n" + tail


def _fixture_line(r: dict) -> str:
    team = str(r.get("team") or r.get("name") or "?")
    opp = str(r.get("opponent") or "")
    line = r.get("line")
    where = "v" if r.get("is_home") or r.get("venue") == "home" else "@"
    bit = f"• {team} {line}+" if line is not None else f"• {team}"
    if opp:
        bit += f" ({where} {opp})"
    p = _pct(r.get("prob"))
    if p is not None:
        bit += f" — {p * 100 if p <= 1 else p:.0f}%"
    fo = r.get("fair_odds")
    if isinstance(fo, (int, float)):
        bit += f", fair {fo:.2f}"
    return bit


def board_card(title: str, rows: List[dict], blurb: str = "",
               empty: str = "Nothing qualifies today.") -> str:
    """A board of today's rows. Trimmed, and SAYS it was trimmed.

    A list cut to six without saying so reads as the whole board, which makes a busy day
    look like a quiet one."""
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        return f"{title}\n\n{empty}"
    shown = rows[:MAX_ROWS]
    out = [title]
    if blurb:
        out.append(blurb)
    out.append("")
    out += [_fixture_line(r) for r in shown]
    if len(rows) > len(shown):
        out.append(f"\n…and {len(rows) - len(shown)} more on the site.")
    return "\n".join(out)


def plus_line(line) -> Optional[int]:
    """A market key's N -> the "N+" the channel's posts actually say.

    THE OFF-BY-ONE THAT LOOKS LIKE VALUE. build_markets carries `line: 4.5` and prices
    nb_ge(int(4.5) + 1) = P(X >= 5), labelling the row "Over 4.5". Every post in the
    channel is written "5+ corners". Printing "4.5+" or "4+" would put a different bet's
    name beside this bet's probability and price, which reads as an edge that is not
    there — the same trap odds_feed.parse_line exists to avoid from the other direction."""
    n = _pct(line)
    return int(n) + 1 if n is not None else None


#: Which name to print for each market group. The total is about the fixture, not a side,
#: so it is named as the fixture rather than given one team's name.
GROUP_NAME = {"home": "home", "away": "away", "total": "total"}

#: How the three boards are named to a reader. The payload uses the keys the
#: endpoints use; "quick_scan" is not what the channel calls it.
BOARD_LABEL = {"quick_scan": "Quick Scan", "streaks": "Streaks",
               "perfect_games": "Perfect Games"}


#: THE POSTING RULE, the one the channel has always been run on by hand: per side, take the
#: LOWEST line whose price is at least POST_MIN_ODDS, and post it only if that line clears
#: the EV floor. Never climb the ladder looking for a bigger edge.
#:
#: WHY NOT "BEST EV". A book's margin on a long corner count is where this model most often
#: disagrees with it, so the highest EV is nearly always the longest price. Reading's 5+ was
#: 1.73 and the bot sent 8+ at 10.00 — a line nobody running this channel would back. The
#: question a post answers is "is the safe line worth it", and 8+ is not that line.
#:
#: POST_MAX_ODDS is a backstop for a ladder whose lower rungs nobody quoted: if the lowest
#: PRICED line is already a long shot, there is no safe line to post, so nothing is.
POST_MIN_ODDS = 1.80
POST_MAX_ODDS = 4.00

#: THE ONLY GROUPS A POST MAY NAME, and the rule is the ledger's, not the writer's.
#:
#: build_markets also emits `home_under` / `away_under` / `total_under` and `both`.
#:
#: `both` still cannot be written down at all: server.parse_market_key does not recognise
#: it and nothing grades "both sides reached N".
#:
#: THE UNDERS CAN BE GRADED NOW, and their exclusion here is a CHOICE rather than a
#: necessity — which is worth saying plainly, because the reason recorded below is no
#: longer the whole reason. settlement.resolve_market honours a team claim's direction,
#: value_pick_market freezes unders, and verified.record_at strike-rate tests them, so an
#: under is as settleable as the over beside it.
#:
#: They stay off the bar for two reasons. The first is that `_value_line` still renders
#: every rung as "N+", so posting an under without changing that wording reintroduces
#: exactly the bug this list was created to stop — the message naming the opposite bet.
#: The second is that what goes out to subscribers is not a decision this file should
#: make on its own. Adding "home_under", "away_under" and "total_under" here is the whole
#: change once the wording is fixed and somebody has decided to send them.
#:
#: So a post built from one of those groups is a claim that can never settle. It goes out,
#: and then it is simply absent from the results board for ever — the ledger silently
#: missing the bets it did worst on, which is the one shape of wrong a record must not have.
#:
#: It was also being printed as the opposite bet. `value_angles` names anything that is not
#: home/away/total "Match total", and every rung renders as "N+", so `total_under_7` read
#: "Match total 7+" — the other side of that market. Of the ten angles in the free-channel
#: preview on 2026-12-07, seven were unders written as overs.
#:
#: Widening the ladder (#374) added the groups; this list is what the posting rule always
#: meant by "per side", written down so the next group added cannot quietly reach a channel
#: before it can be graded.
POSTABLE_GROUPS = ("home", "away", "total")


def posting_rungs(markets: List[dict], min_ev: Optional[float] = None,
                  min_odds: float = POST_MIN_ODDS,
                  max_odds: float = POST_MAX_ODDS) -> List[dict]:
    """At most one market per side (home / away / total) under the posting rule.

    For each group: priced rungs in line order, the first one priced >= `min_odds` is THE
    line; it is returned only if its price is <= `max_odds` and its EV >= `min_ev`
    (0 when None). A higher rung with a bigger EV never replaces it.

    Groups outside POSTABLE_GROUPS are dropped before any of that, however good their EV.
    """
    floor = _pct(min_ev)
    floor = 0.0 if floor is None else floor
    by_group = {}
    for m in markets or []:
        if not isinstance(m, dict):
            continue
        odds, line = _pct(m.get("book_odds")), _pct(m.get("line"))
        if odds is None or line is None:
            continue
        # BEFORE THE POSTING RULE, not after: an ungradeable group must not be able to win
        # a side's slot and keep the gradeable rung underneath it off the card.
        if m.get("group") not in POSTABLE_GROUPS:
            continue
        by_group.setdefault(m.get("group"), []).append(m)
    out = []
    for rungs in by_group.values():
        rungs.sort(key=lambda m: _pct(m["line"]))
        anchor = next((m for m in rungs if _pct(m["book_odds"]) >= min_odds), None)
        if anchor is None or _pct(anchor["book_odds"]) > max_odds:
            continue
        ev = _pct(anchor.get("ev"))
        if ev is None or ev < floor:
            continue
        out.append(anchor)
    out.sort(key=lambda m: -_pct(m["ev"]))
    return out


def worth_sending(ev, previous_ev=None, gain: float = 0.0) -> bool:
    """Should this bet go in a message, given what was already said about it?

    THE PROBLEM THIS SOLVES. The value send runs off the back of the odds fetch, so every
    bet is re-examined each time a price lands — several times on a matchday. Sending the
    same row every time is how social_draft.yml produced "the bot sends me so many
    messages that are not value"; saying nothing on a re-look is the opposite error,
    because a price drifting from +5% to +15% is new information and that second message
    is the one worth acting on.

    So a bet is sent when it has never been sent, or when its EV has IMPROVED by at least
    `gain`. A bet whose edge has shrunk is not re-sent: the first message already made the
    claim and a worse price does not need announcing.

    NaN AND INFINITY ARE NOT NUMBERS HERE, for the reason _pct exists — a non-finite EV
    passing a `>=` test is how "nanh old" reached a message once already. An unreadable
    `previous_ev` is treated as never sent, which risks one duplicate rather than
    permanently silencing a live bet.
    """
    now = _pct(ev)
    if now is None:
        return False
    before = _pct(previous_ev)
    if before is None:
        return True
    step = _pct(gain) or 0.0
    return (now - before) >= step


#: Unpriced rungs shown per side, beneath the lowest line that IS priced.
#:
#: Two, because the point is "here is the safer line and what it is worth", not a printout
#: of the whole ladder. These are not bets and carry no EV — a book price for them was
#: never fetched, so the only honest thing to show is the model's own number.
MAX_REFERENCE_RUNGS = 2


def reference_rungs(ladder: List[dict], group: str, below: Optional[int]) -> List[dict]:
    """The SAFER rungs on one side that no book price was fetched for.

    WHY THESE ARE WORTH A LINE EACH. EV needs a fetched price, so a rung nothing quoted
    produces no market row, no EV and no mention — the message simply has a hole in it
    where the lowest line should be. That is not a near-miss being filtered out, it is the
    model having an opinion nobody was shown: a 5+ priced at 69.6% is a fair 1.44, and
    against a book offering 1.70 it is the best bet on the card by some distance.

    So the fair price goes in, clearly not as a pick. Whoever reads it can compare it to
    whatever their own book is showing, which is the only way to use a line this feed
    cannot see — the provider carries 33 books and Sky Bet, Paddy Power, Coral and
    BoyleSports are not among them.

    LOWER ONLY. A rung above the priced ones is a longer shot, which is the opposite of
    what is missing, and the ladder is long enough that printing all of it would bury the
    bets it sits under.
    """
    out = []
    for m in (ladder or []):
        if not isinstance(m, dict) or m.get("group") != group:
            continue
        if m.get("book_odds") is not None:
            continue                       # it has a price; it is a bet or it is not value
        line = plus_line(m.get("line"))
        if line is None or (below is not None and line >= below):
            continue
        if _pct(m.get("fair_odds")) is None:
            continue
        out.append({"line": line, "fair_odds": m.get("fair_odds"),
                    "prob": m.get("prob"), "reference": True})
    # Closest to the priced lines first: the nearest safer rung is the one being asked for.
    out.sort(key=lambda r: -r["line"])
    return out[:MAX_REFERENCE_RUNGS]


def value_rows(rows: List[dict], min_ev: Optional[float] = None,
               with_ladder: bool = False,
               min_odds: float = POST_MIN_ODDS) -> List[dict]:
    """Value-board rows -> what value_card prints.

    ONLY `status == "ok"` ROWS. The board deliberately returns everything it looked at,
    labelled — kicked_off, no_fixture, below_floor, outside_window — so a screen can show
    why a fixture is absent instead of silently dropping it. A card is not that screen: a
    row that did not clear the floor is not a pick, and one whose game has kicked off is
    not a bet at all.

    ONE BET PER SIDE, CHOSEN BY THE POSTING RULE (posting_rungs): the lowest line priced
    at POST_MIN_ODDS or more, sent only if it clears `min_ev` (0 when None). This used to
    send every rung over the floor, ranked by EV — which in practice meant the longest
    price on the ladder, e.g. Reading 8+ at 10.00 when their 5+ was 1.73.
    """
    out = []
    for r in (rows or []):
        if not isinstance(r, dict) or r.get("status") != "ok":
            continue
        home, away = r.get("home_name") or "?", r.get("away_name") or "?"
        # EVERY QUALIFYING RUNG WHEN THE LADDER IS THERE, not the board's top four.
        #
        # `best` + `alternatives` is marks[0:4] by EV, and that cap is upstream of every
        # choice this module makes — so a rung ranked fifth could not be shown however
        # the card was written. Torreense's 5+ at +9.8% ranked sixth on its own fixture
        # and never reached here at all. The ladder carries the lot; the per-game cap
        # below decides what fits, and _pick_per_game decides WHICH, by more than EV.
        # ONE LINE PER SIDE, BY THE POSTING RULE — see posting_rungs. The whole priced
        # ladder is the candidate set when it is there, because the board's `best` +
        # `alternatives` are the top four by EV and the safe line is often not among them.
        # No ladder, or a junk one with nothing priced, falls back to those four.
        lad = [m for m in (r.get("ladder") or []) if isinstance(m, dict)
               and _pct(m.get("book_odds")) is not None]
        if not lad:
            lad = [m for m in [r.get("best")] + list(r.get("alternatives") or [])
                   if isinstance(m, dict)]
        picks = posting_rungs(lad, min_ev, min_odds=min_odds)
        for m in picks:
            group = m.get("group")
            if group == "home":
                team, subject = home, home
            elif group == "away":
                team, subject = away, away
            elif group == "total":
                team, subject = f"{home} v {away} total", "Match total"
            else:
                # NAMED EXPLICITLY, so an unknown group cannot inherit "Match total" the
                # way `total_under` and `both` did. posting_rungs already drops these;
                # this is the second lock, because the cost of the first one failing is a
                # message that names the opposite bet.
                continue
            out.append({
                "team": team, "line": plus_line(m.get("line")),
                "ev": m.get("ev"), "book_odds": m.get("book_odds"),
                "fair_odds": m.get("fair_odds"),
                # From the odds document, not the market: it says who chose the price,
                # and a price the model effectively wrote itself (the seeders generate
                # fair_odds * uniform(0.90, 1.15)) must stay distinguishable.
                "odds_source": r.get("odds_source"),
                # WHICH GAME, so several angles on one fixture group under it instead of
                # repeating the pair on every line.
                "match": f"{home} v {away}", "subject": subject,
                # The identity a send is remembered by. Per MARKET, not per fixture, so
                # two angles on the same game are tracked — and suppressed — separately.
                "dedup_key": f"{r.get('fixture_id')}:{m.get('key')}",
                # WHAT A SNAPSHOT NEEDS TO GRADE THIS LATER, carried here so the freezing
                # endpoint does not re-derive it from the display strings. `group` says
                # which side the claim is about, and settlement is team-keyed.
                "group": group, "key": m.get("key"),
                "fixture_id": r.get("fixture_id"), "kickoff": r.get("date"),
                "home_name": home, "away_name": away,
                "home_team_id": r.get("home_team_id"),
                "away_team_id": r.get("away_team_id"),
                "prob": m.get("prob"), "league_id": r.get("league_id"),
                "league_name": r.get("league_name"),
            })
        if with_ladder and picks:
            # THE SAFER RUNGS NOBODY QUOTED, per side that produced a bet. Keyed off the
            # lowest line actually priced for that side, so these sit underneath it.
            by_group = {}
            for m in picks:
                g = m.get("group")
                ln = plus_line(m.get("line"))
                if ln is None:
                    continue
                by_group[g] = min(ln, by_group.get(g, ln))
            for group, lowest in by_group.items():
                subject = (home if group == "home" else
                           away if group == "away" else "Match total")
                for ref in reference_rungs(r.get("ladder"), group, lowest):
                    out.append({**ref, "match": f"{home} v {away}", "subject": subject,
                                "team": subject, "ev": None})
    return out


#: Angles in one value message, and how many of them one fixture may take.
#:
#: MAX_ROWS is six because Telegram collapses a long message behind "show more". These are
#: higher because a grouped card spends a line on each fixture heading and because several
#: angles on one game is the point — but the per-game cap exists so a single fixture with
#: a fully priced ladder cannot fill the message and push every other game out of it.
MAX_VALUE_ANGLES = 10
MAX_ANGLES_PER_GAME = 4


def _pick_per_game(angles: List[dict], cap: int) -> List[dict]:
    """Which of one game's angles to carry: the safest of each side, then the best edges.

    `angles` arrives sorted by EV descending. Returned in LADDER order — by subject, then
    by line — because a reader comparing rungs on the same side is reading a ladder, and
    EV order scatters it.
    """
    if cap <= 0:
        return []
    lowest, rest = {}, []
    for a in angles:
        subject = str(a.get("subject") or a.get("team") or "?")
        line = _pct(a.get("line"))
        best_so_far = lowest.get(subject)
        if line is not None and (best_so_far is None
                                 or line < (_pct(best_so_far.get("line")) or line)):
            if best_so_far is not None:
                rest.append(best_so_far)
            lowest[subject] = a
        else:
            rest.append(a)
    # The safe rungs first, worst-priced side last if they do not all fit — then fill on
    # EV, which `rest` is already ordered by.
    keep = sorted(lowest.values(), key=lambda a: -(_pct(a.get("ev")) or 0))[:cap]
    for a in rest:
        if len(keep) >= cap:
            break
        keep.append(a)
    return sorted(keep, key=lambda a: (str(a.get("subject") or ""),
                                       _pct(a.get("line")) or 0))


#: The +EV channel's day: this many games, one line on each.
DAILY_PICKS = 3
#: Past this an "edge" is a price stored against the wrong line, not a bet. The same figure
#: as server.EV_HARD_CAP; it matters here because ranking on the edge would lead with it.
DAILY_MAX_EV = 100.0


def daily_picks(angles: List[dict], taken: Optional[dict] = None,
                per_day: int = DAILY_PICKS) -> List[dict]:
    """One day's angles -> the few the +EV channel posts, best first.

    ONE LINE PER GAME, `per_day` GAMES, NO MATCH TOTALS. By 27 December the public ledger
    had match totals at -13.1u over 86 bets and team overs at +2.0u over 203, so a total
    does not take one of three slots.

    RANKED ON MARGIN OVER BREAK-EVEN (EV / price), never on EV, for the reason daily_card
    gives: EV grows with the price, so it puts the longest shot first.

    `taken` is what the channel has already been sent for this day: {fixture_id: {market
    key, ...}}. Those games hold their slots, including ones that have since kicked off,
    because the send runs many times a day and "three a day" must not mean three a run. A
    taken game comes back only on the market it was sent on, so a price move can re-send
    that bet but can never put a second line on the game.
    """
    taken = taken or {}
    repeats, best = [], {}
    for a in angles or []:
        ev, odds = _pct(a.get("ev")), _pct(a.get("book_odds"))
        if a.get("group") not in ("home", "away") or ev is None or not odds:
            continue
        if ev > DAILY_MAX_EV:
            continue
        game = a.get("fixture_id")
        if game in taken:
            if a.get("key") in taken[game]:
                repeats.append(a)
        elif game not in best or ev / odds > best[game]["ev"] / best[game]["book_odds"]:
            best[game] = a
    fresh = sorted(best.values(), key=lambda a: -(a["ev"] / a["book_odds"]))
    return repeats + fresh[:max(0, per_day - len(taken))]


def value_plan(rows: List[dict]):
    """Which angles a value message will actually carry, grouped by game.

    SPLIT OUT OF value_card BECAUSE THE CAPS DECIDE WHAT GETS REMEMBERED. The sender
    records every angle it sent so it does not repeat itself, and the card drops whatever
    does not fit. If those two disagree, an angle gets recorded as told-about without ever
    appearing in a message — and because a recorded angle is suppressed until its EV
    improves, it would be silently and permanently lost. That is strictly worse than a
    duplicate, so there is one function deciding it and both callers use it.

    Returns (plan, dropped): plan is [(match, [angle, ...]), ...] in EV order, dropped is
    how many cleared the floor and did not fit.
    """
    rows = [r for r in (rows or []) if isinstance(r, dict) and _pct(r.get("ev")) is not None]
    rows.sort(key=lambda r: -_pct(r["ev"]))
    order, by_match = [], {}
    for r in rows:
        key = str(r.get("match") or r.get("team") or r.get("name") or "?")
        if key not in by_match:
            by_match[key] = []
            order.append(key)
        by_match[key].append(r)

    plan, shown, dropped = [], 0, 0
    for key in order:
        angles = by_match[key]
        # PER-GAME CAP as well as a total one. One fixture whose whole ladder is priced
        # over would otherwise fill the message on its own and push every other game out.
        #
        # BUT NOT THE TOP FOUR BY EV, WHICH IS WHAT THIS USED TO BE. Measured on
        # Torreense v União de Leiria: the home ladder ran +9.8% at 5+, +12.4% at 6+,
        # +22.6% at 7+, +29.6% at 8+. EV rose monotonically with the line, so ranking on
        # it alone kept the three longest shots and the match total, and discarded the
        # safest bet on the board. That is not a one-off — a book's margin on a long
        # corner count is where this model most often disagrees with it, so "best EV"
        # systematically means "longest odds" and the safe line never survives the cap.
        #
        # So each SUBJECT's lowest qualifying rung is kept first, and the rest of the
        # slots go to the biggest edges. The safe line and the big edge are different
        # bets and both are worth seeing; picking between them on EV answers a question
        # nobody asked.
        keep = _pick_per_game(angles, MAX_ANGLES_PER_GAME)
        dropped += len(angles) - len(keep)
        room = MAX_VALUE_ANGLES - shown
        if room <= 0:
            dropped += len(keep)
            continue
        if len(keep) > room:
            dropped += len(keep) - room
            keep = keep[:room]
        plan.append((key, keep))
        shown += len(keep)
    return plan, dropped


def value_sent(rows: List[dict]) -> List[dict]:
    """The angles a value message really carries — what the sender must record, and only
    that. See value_plan for why the two cannot be allowed to drift apart."""
    plan, _ = value_plan(rows)
    return [r for _match, angles in plan for r in angles]


#: Where the site lives, for the links the cards carry. Same variable billing.py reads, so
#: an instance that can take a payment can also link to itself.
#:
#: UNSET MEANS NO LINK, NEVER A BROKEN ONE. A relative "/fixture/x" in a Telegram message
#: is not a link at all, it is four stray characters at the end of a line — the same class
#: of bug billing.py documents for Stripe's success_url, where an unset SITE_URL produced a
#: redirect to nowhere and nobody noticed until a customer paid.
SITE_URL = os.environ.get("SITE_URL", "").strip().rstrip("/")


def fixture_link(fixture_id) -> Optional[str]:
    """The page for one game, or None when this instance does not know where it lives.

    PLAIN, UNWRAPPED URLS ON PURPOSE. telegram_bot.send posts with no parse_mode, because
    team names carry slashes, underscores and accents that Markdown and HTML read as
    syntax — and a message that fails to parse never arrives at all, looking exactly like
    a broken bot. Telegram linkifies a bare URL in plain text by itself, so the cards get
    working links without taking that risk.
    """
    if not SITE_URL or not fixture_id:
        return None
    return f"{SITE_URL}/fixture/{fixture_id}"


def board_link() -> Optional[str]:
    """The value board itself, for the line that says how many more are on it."""
    return f"{SITE_URL}/scanner?view=value" if SITE_URL else None


def _context_line(r: dict) -> str:
    """League and kick-off for a fixture heading, or "" when neither is known.

    WHY THIS IS ON THE CARD AT ALL. The message was a list of team names, lines and
    percentages with nothing to place them: no competition, no kick-off time, no way to
    tell a game starting in an hour from one on Saturday. Both fields were already on
    every row and simply never printed.
    """
    bits = []
    league = str(r.get("league_name") or "").strip()
    if league:
        bits.append(league)
    when = _kickoff_label(r.get("kickoff"))
    if when:
        bits.append(when)
    return " · ".join(bits)


def _kickoff_label(value) -> str:
    """"Sat 15:00" in UK time, or "" for anything unparseable.

    NEVER RAISES AND NEVER GUESSES. A kick-off that cannot be read produces no label
    rather than a wrong one: a card that prints the wrong time for a game is worse than
    one that prints no time, because only the first gets acted on.
    """
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        dt = dt.astimezone(ZoneInfo("Europe/London"))
    except Exception:                                          # noqa: BLE001
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%a %H:%M")


def _value_line(r: dict, subject: bool = False) -> str:
    """One priced angle. `subject` names the side instead of repeating the fixture, which
    is what a row under a fixture heading needs."""
    who = r.get("subject") if subject else None
    who = str(who or r.get("team") or r.get("name") or "?")
    line = r.get("line")
    head = f"• {who} {line}+" if line is not None else f"• {who}"
    book = r.get("book_odds")
    fair = r.get("fair_odds")
    if isinstance(book, (int, float)):
        head += f" @ {book:.2f}"
    if isinstance(fair, (int, float)):
        head += f" (fair {fair:.2f})"
    head += f" — EV {r['ev']:+.1f}%"
    stake = _pct(r.get("stake"))
    if stake is not None:
        head += f" 💸 suggested stake {stake:g}u"
    src = r.get("odds_source")
    if src and src != "manual":
        head += f" [{src} price]"
    return head


def value_card(rows: List[dict]) -> str:
    """Priced rows with positive EV.

    EV NEEDS A PRICE AND SAYS SO WHEN IT HAS NONE. An empty value board usually means no
    prices are stored, not that no edge exists, and those are opposite problems — one is
    the market being efficient, the other is nobody having typed anything in."""
    # THE REFERENCE RUNGS ARE PULLED OUT BEFORE THE EV FILTER, because they deliberately
    # have no EV — there is no fetched price to compute one from. Filtering first dropped
    # them silently, which is the same disappearing act this whole change exists to undo.
    refs = {}
    for r in (rows or []):
        if isinstance(r, dict) and r.get("reference"):
            refs.setdefault(str(r.get("match") or ""), []).append(r)
    rows = [r for r in (rows or []) if isinstance(r, dict)
            and not r.get("reference")
            and isinstance(r.get("ev"), (int, float))]
    if not rows:
        return ("💰 No positive-EV rows.\n\n"
                "Either nothing clears the bar, or no prices are stored to measure "
                "against — the board can only find value against a price somebody "
                "entered.")
    rows.sort(key=lambda r: -r["ev"])

    # GROUPED BY GAME WHEN THERE IS A GAME TO GROUP BY. Several angles on one fixture
    # printed flat repeat the team on every line and read as separate games; under one
    # heading they read as what they are, a ladder on the same match with the safer line
    # visible beside the biggest edge. Rows with no `match` (the digest's long-standing
    # shape) fall through to the flat list, so nothing that worked before changes.
    grouped = [r for r in rows if r.get("match")]
    if not grouped:
        return "\n".join(["💰 Positive EV", ""] + [_value_line(r) for r in rows[:MAX_ROWS]]
                         + ([f"\n…and {len(rows) - MAX_ROWS} more on the site."]
                            if len(rows) > MAX_ROWS else []))

    # `refs` was collected above, and is deliberately NOT part of the plan: the plan is
    # what gets RECORDED as sent, and a reference rung is not a bet — recording one would
    # suppress the real bet on that market if a price ever arrived for it.
    plan, dropped = value_plan(rows)
    # THE FIXTURE'S OWN ROW IS WHERE THE CONTEXT LIVES. Every angle on a game carries the
    # same league, kick-off and fixture id, so printing them per angle would repeat them
    # up to MAX_ANGLES_PER_GAME times and push the message into Telegram's "show more".
    # The first angle of each group is as good as any for reading them off.
    first = {match: angles[0] for match, angles in plan if angles}
    out = ["💰 Positive EV", ""]
    for match, angles in plan:
        out.append(match)
        head = first.get(match) or {}
        context = _context_line(head)
        if context:
            out.append(context)
        for r in angles:
            out.append(_value_line(r, subject=True))
        for r in refs.get(match, []):
            # NO BULLET AND NO EV, so it cannot be read as a pick. It is the model's price
            # for a rung this feed could not fetch, to check against your own book.
            fair = _pct(r.get("fair_odds"))
            pct = _pct(r.get("prob"))
            tail = f"  ↳ {r.get('subject')} {r.get('line')}+ — fair {fair:.2f}"
            if pct is not None:
                tail += f" ({pct:.0f}%)"
            out.append(tail + ", no price fetched")
        # THE LINK TO THE GAME, last in its block so the eye reaches it after the bets.
        # Omitted entirely when SITE_URL is unset rather than printed as a relative path.
        link = fixture_link(head.get("fixture_id"))
        if link:
            out.append(link)
        out.append("")
    while out and out[-1] == "":
        out.pop()
    if dropped:
        # "…and 45 more on the site" was the whole message about the rest of the board and
        # it named no way to get there. The count without the link is the half that cannot
        # be acted on.
        more = f"\n…and {dropped} more angle(s) on the site."
        board = board_link()
        out.append(f"{more}\n{board}" if board else more)
    # A BARE "1.25u" GETS BACKED AS £1.25 OR 1.25 OF WHATEVER THE READER THINKS A UNIT IS.
    # Said once per message, under the bets, whenever any of them carries a stake.
    if any(_pct(r.get("stake")) is not None for _m, angles in plan for r in angles):
        out.append("\n" + STAKE_NOTE)
    return "\n".join(out)


def perfect_card(rows: List[dict]) -> str:
    """Perfect games, with all three legs shown.

    THE THREE LEGS ARE THE CLAIM. This board's whole argument is that a run, a mismatch
    and a leaky opponent agree — so a line printing only the probability would be the same
    row the streak board already sends, dressed up with a different heading. The run, the
    opponent's own concession count and the fair price each appear, because a reader
    deciding whether to back it is deciding whether those three still hold."""
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        return ("🎯 Perfect games\n\n"
                "Nothing clears all three legs today. The board asks for a live run, a "
                "mismatch and an opponent that actually concedes — most days something is "
                "missing, and a board that always has rows on it teaches you to ignore it.")
    out = ["🎯 Perfect games", ""]
    for r in rows[:MAX_ROWS]:
        nf = r.get("next_fixture") or {}
        st = r.get("streak") or {}
        mm = r.get("mismatch") or {}
        leak = r.get("opp_leak") or {}
        name = str(r.get("name") or "?")
        opp = str(nf.get("opponent") or leak.get("opponent") or "")
        where = "v" if nf.get("is_home") else "@"
        line = st.get("line", mm.get("line"))
        head = f"• {name} {line}+" if line is not None else f"• {name}"
        if opp:
            head += f" {where} {opp}"
        out.append(head)
        bits = []
        hits, of = st.get("hits"), st.get("settled")
        if hits is not None and of:
            bits.append(f"won it in {hits}/{of}")
        at_line, games = leak.get("at_line"), leak.get("games")
        if at_line is not None and games:
            bits.append(f"{opp or 'opponent'} shipped it in {at_line}/{games}")
        p = _pct(mm.get("prob"))
        if p is not None:
            bits.append(f"{p * 100 if p <= 1 else p:.0f}%")
        fo = _pct(mm.get("fair_odds"))
        if fo is not None:
            bits.append(f"fair {fo:.2f}")
        if bits:
            out.append("   " + " · ".join(bits))
    if len(rows) > MAX_ROWS:
        out.append(f"\n…and {len(rows) - MAX_ROWS} more on the site.")
    return "\n".join(out)


#: Rows on the combined card. Shorter than MAX_ROWS because every row here carries three
#: boards' worth of evidence and runs to two lines; six of them is a wall.
MAX_COMBINED = 4


def combined_card(rows: List[dict]) -> str:
    """Teams two or three of the boards agree on, with the 5+/6+ price beside them.

    WHAT THIS ADDS TO THE OTHER SECTIONS, because a digest of near-identical lists is
    worse than a shorter one. The value card is odds-driven: every price stored, ranked by
    how far it beats the model. Perfect games is one board's three-legged test. This is the
    AGREEMENT question — the same team and the same fixture turning up on Quick Scan, the
    streak boards and Perfect Games — and the answer is a shortlist to go and price up
    rather than a day's bets.

    THE BOARD COUNT IS NOT A CONFIRMATION COUNT, and saying so is the one thing this card
    must not get wrong. All three lean on how many corners the team wins, so a strong
    corner side appears on all of them whoever it plays; reading "3" as three independent
    models agreeing is reading one fact three times. combined.py's own header makes the
    point and the footer here repeats it, because a Telegram card is read away from it.

    A FLAGGED PRICE NEVER GOES OUT. _combined_rows gives the best angle the same
    credibility band the value board carries, and an implausible one is dropped here — it
    would otherwise LEAD the card, since the sort puts the biggest edge on top of the value
    group. That is the misprice, not the bet.
    """
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    rows = [r for r in rows
            if (r.get("best") or {}).get("credibility") != "implausible"]
    if not rows:
        return ("🧩 Two boards agree\n\n"
                "No team is on more than one board for the same game right now. That is "
                "the normal state — the boards are asking different questions and mostly "
                "answer about different teams.")
    priced = [r for r in rows if r.get("value")]
    shown = (priced or rows)[:MAX_COMBINED]
    out = ["🧩 Two boards agree", ""]
    for r in shown:
        nf = r.get("next_fixture") or {}
        name = str(r.get("name") or "?")
        opp = str(nf.get("opponent") or "")
        where = "v" if nf.get("is_home") else "@"
        best = r.get("best") or {}
        head = f"• {name}"
        if best.get("label"):
            head += f" {best['label']}"
        if opp:
            head += f" {where} {opp}"
        names = [BOARD_LABEL.get(b, b) for b in (r.get("boards") or [])]
        if names:
            head += f"  [{' + '.join(names)}]"
        out.append(head)

        bits = []
        st = r.get("streak") or {}
        hits, of = st.get("hits"), st.get("settled")
        if hits is not None and of:
            # The FLOOR rides with the run, because it is the whatever-the-score test: a
            # 6+ run whose worst game was 6 is a different claim from one whose worst was 1.
            floor = st.get("floor")
            bits.append(f"won it in {hits}/{of}" + (f", floor {floor}" if floor is not None else ""))
        qs = r.get("quick_scan") or {}
        conceded = _pct(qs.get("opp_conceded"))
        if conceded is not None:
            bits.append(f"{opp or 'opponent'} ship {conceded:.1f}")
        p = _pct(best.get("prob"))
        if p is not None:
            bits.append(f"{p:.0f}%")
        book, ev = _pct(best.get("book_odds")), best.get("ev")
        if book is not None and ev is not None:
            bits.append(f"{book:.2f} ({ev:+.1f}%)")
        elif best.get("fair_odds") is not None:
            bits.append(f"fair {_pct(best['fair_odds']):.2f}, no price yet")
        if bits:
            out.append("   " + " · ".join(bits))
        # WARNINGS ARE THE POINT OF THE ROW, not decoration: a thin opponent record or a
        # promoted side is exactly why a corroborated-looking row should not be backed.
        for w in (r.get("warnings") or [])[:2]:
            out.append(f"   ⚠️ {w}")

    extra = len(rows) - len(shown)
    if extra > 0:
        out.append(f"\n…and {extra} more on the site.")
    if priced and len(priced) < len(rows):
        out.append(f"{len(rows) - len(priced)} of them have no 5+/6+ price stored yet.")
    out.append("\nTwo boards is a reason to look, not two models agreeing — all three "
               "read the same corner count.")
    return "\n".join(out)


def week_card(payload: dict) -> str:
    """The week's fixtures, by day, with the reason each one is on.

    A DAY THAT QUALIFIED NOTHING IS PRINTED, NOT DROPPED. _fixture_board deliberately
    returns those days with an empty list, because an absent Thursday reads as missing
    data while an empty one reads as a quiet Thursday — and the bar is applied before the
    per-day ceiling precisely so a thin day stays thin."""
    days = [d for d in ((payload or {}).get("days") or []) if isinstance(d, dict)]
    total = (payload or {}).get("fixtures") or 0
    if not days:
        return ("📅 The week\n\nNothing on the board for the next seven days — either the "
                "calendar is empty or the data behind it has not synced.")
    out = [f"📅 The week — {total} fixture{'s' if total != 1 else ''} clear the bar", ""]
    for d in days:
        fx = [f for f in (d.get("fixtures") or []) if isinstance(f, dict)]
        day = str(d.get("day") or "?")
        if not fx:
            out.append(f"{day} — nothing qualified")
            continue
        out.append(f"{day}")
        for f in fx[:4]:
            home, away = f.get("home") or "?", f.get("away") or "?"
            line = f"  • {home} v {away}"
            a = f.get("best_angle") or {}
            if a.get("team") and a.get("label"):
                line += f" — {a['team']} {a['label']}"
            out.append(line)
        if len(fx) > 4:
            out.append(f"  …{len(fx) - 4} more")
    out.append("\nOn the board means it cleared the bar, not that it is priced. "
               "/value ranks what is priced.")
    return "\n".join(out)


#: What a graded row's `result` can be. WIN/LOSS are the backend's own constants; a row
#: that is neither is pending or void and must not be counted either way.
RESULT_MARK = {"win": "✅", "loss": "❌", "void": "➖"}


def settled_card(day: str, boards: List[dict]) -> str:
    """What landed on one day, per board.

    THE DAY IS NAMED IN THE HEADING, because "yesterday" in a message somebody opens on
    Monday morning is not the same day it was written about. Every row carries its result;
    a row still pending is left out of the count rather than shown as a miss."""
    boards = [b for b in (boards or []) if isinstance(b, dict)]
    shown = [b for b in boards if b.get("rows")]
    if not shown:
        return (f"📅 {day}\n\nNothing settled. Either nothing was claimed for that day or "
                f"the results have not synced yet — and those are different, so this will "
                f"not guess which.")
    out = [f"📅 Settled — {day}", ""]
    for b in shown:
        rows = [r for r in b["rows"] if isinstance(r, dict)]
        t = b.get("tally") or {}
        head = f"{b.get('label') or b.get('key') or '?'}"
        landed, settled = t.get("landed"), t.get("settled")
        if settled:
            head += f" — {landed}/{settled}"
            u = units_text(t)
            if u:
                head += f", {u}"
        out.append(head)
        for r in rows[:MAX_ROWS]:
            mark = RESULT_MARK.get(str(r.get("result") or "").lower(), "⏳")
            name = str(r.get("name") or "?")
            line = r.get("line")
            bit = f"  {mark} {name} {line}+" if line is not None else f"  {mark} {name}"
            val = r.get("value")
            if isinstance(val, (int, float)):
                bit += f" — got {val:g}"
            out.append(bit)
        if len(rows) > MAX_ROWS:
            out.append(f"  …{len(rows) - MAX_ROWS} more")
        out.append("")
    return "\n".join(out).rstrip()


#: Telegram's hard cap. telegram_bot.send does `text[:MAX_MESSAGE]`, which cuts mid-word
#: and mid-section with nothing to show it happened — so the digest budgets against this
#: itself rather than letting a section be silently halved.
TELEGRAM_LIMIT = 4096


def digest_card(date_label: str, sections: List[str], stale: Optional[str] = None,
                limit: int = TELEGRAM_LIMIT) -> str:
    """The morning message: the day's boards in one post.

    IT DROPS WHOLE SECTIONS RATHER THAN LETTING ONE BE CUT IN HALF. Telegram refuses a
    message over 4096 characters and `send` trims to fit, which on a busy Saturday would
    end the post mid-fixture — and a truncated board reads as a short board. Here the last
    section that will not fit is left out and SAID to be left out, so the message is
    shorter but never wrong about how much there was.

    The staleness warning goes FIRST and is never dropped. It is the one line that changes
    how everything below it should be read.
    """
    head = f"☀️ {date_label}"
    out = [head]
    if stale:
        out.append(stale)
    kept, dropped = [], 0
    used = sum(len(s) + 2 for s in out)
    for s in [s for s in (sections or []) if s and s.strip()]:
        if used + len(s) + 2 > limit - 80:      # 80 for the "left out" note itself
            dropped += 1
            continue
        kept.append(s)
        used += len(s) + 2
    if not kept:
        return "\n\n".join(out + ["Nothing on the boards this morning."])
    if dropped:
        kept.append(f"({dropped} more section{'s' if dropped != 1 else ''} wouldn't fit "
                    f"in one message — they're on the site.)")
    return "\n\n".join(out + kept)


def stale_warning(hours, threshold) -> Optional[str]:
    """Said when the data behind every board is too old to trust.

    THE REASON THIS EXISTS. A sync failed on all 36 competitions and sat broken for six
    hours; the failure was recorded honestly in /api/sync/runs and announced to nobody,
    and it was found because the site looked off. The bot is where somebody already
    looks."""
    h = _pct(hours)
    t = _pct(threshold)
    if h is None or t is None or h <= t:
        return None
    return (f"⚠️ The data is {h:.0f}h old (stale after {t:.0f}h). Today's boards are "
            f"built on it, so treat them as yesterday's until the next sync lands.")


# ---------------------------------------------------------------------------------------
# The free channel: every EV+ bet, staked by the size of the edge, settled in public.

#: An eighth of Kelly against a 100u bank, in quarter units, between 0.25u and 2u.
#:
#: WHY STAKE BY THE EDGE AT ALL. A flat 1u on a 1.65 and on a 3.50 asks the long price to
#: carry the same weight with roughly half the chance of landing, so a run of long-price
#: losers can sink a record the model was right about. Kelly sizes each bet to its edge and
#: its price; an eighth of it, capped, keeps one bad week from mattering. (A quarter put
#: almost every bet at the 2u cap, which is a flat stake again by another name.)
FREE_STAKE_MIN, FREE_STAKE_MAX = 0.25, 2.0

#: What a unit is, printed under every message that suggests a stake.
STAKE_NOTE = ("💸 Suggested stakes are in units, not pounds: 1u = 1% of your betting "
              "bank. On a £100 bank, 1.25u is £1.25. Only bet what you can afford to lose.")


def free_stake(ev, odds) -> Optional[float]:
    """Units to stake: an eighth of Kelly on a 100u bank, rounded to 0.25u, clamped.

    Kelly fraction = EV / (odds - 1), with EV as a fraction. +10% at 2.20 is 8.3% Kelly,
    an eighth of that on 100u is 1.04u, so 1u. Returns None when either number is missing
    or the bet has no edge — no stake is better than a made-up one."""
    e, o = _pct(ev), _pct(odds)
    if e is None or o is None or o <= 1 or e <= 0:
        return None
    u = (e / 100.0) / (o - 1) * 100 / 8
    u = round(u * 4) / 4
    return max(FREE_STAKE_MIN, min(FREE_STAKE_MAX, u))


def _units(x: float) -> str:
    return f"{x:+.2f}u".replace(".00u", "u")


def free_results_card(day_label: str, graded: List[dict], all_time: dict) -> str:
    """Yesterday's free-channel bets, in the channel's results layout, plus the running
    record. `graded` rows carry result (win/loss/void/pending), price, stake, name, line.

    PENDING IS SAID, NOT HIDDEN. A game whose corners have not synced yet is neither a
    winner nor a loser, and leaving it out would make the day's P/L look final when it
    is not."""
    won = [r for r in graded if r.get("result") == "win"]
    lost = [r for r in graded if r.get("result") == "loss"]
    void = [r for r in graded if r.get("result") == "void"]
    pending = [r for r in graded if r.get("result") == "pending"]

    def pl(r):
        st = _pct(r.get("stake")) or 1.0
        if r.get("result") == "win":
            pr = _pct(r.get("price"))
            return (pr - 1) * st if pr else 0.0
        if r.get("result") == "loss":
            return -st
        return 0.0

    def sel(r):
        if r.get("subject") == "team":
            side, tail = r.get("name") or "?", " team"
        else:
            side, tail = r.get("match") or r.get("name") or "?", " match corners"
        pr = _pct(r.get("price"))
        return f"{side} {r.get('line')}+{tail}" + (f" @ {pr:.2f}" if pr else "")

    staked = sum(_pct(r.get("stake")) or 1.0 for r in won + lost)
    total = sum(pl(r) for r in won + lost)
    if not graded:
        return f"📅 {day_label} results\n\nNo bets went out that day."
    out = [f"📅 {day_label} results",
           f"{'📈 PROFIT' if total >= 0 else '📉 LOSS'}: {_units(total)} ({staked:g}u staked)"]
    if won:
        out += ["", f"🤑 Winners ({_units(sum(pl(r) for r in won))})"]
        out += [f"✅ {sel(r)}: {_units(pl(r))}" for r in won]
    if lost:
        out += ["", f"👎 Losers ({_units(sum(pl(r) for r in lost))})"]
        for r in lost:
            out.append(f"❌ {sel(r)}: {_units(pl(r))}")
            v, ln = r.get("value"), r.get("line")
            if isinstance(v, (int, float)) and isinstance(ln, int) and ln - v == 1:
                out.append("🚩 (ONE CORNER AWAY)")
    if void:
        out += ["", "↩️ Void: " + ", ".join(sel(r) for r in void)]
    if pending:
        out += ["", f"⏳ {len(pending)} still to settle: " + ", ".join(sel(r) for r in pending)]
    s = all_time or {}
    if s.get("settled"):
        hr = s.get("hit_rate")
        units = s.get("units")
        roi = s.get("roi")
        bits = [f"{s.get('landed', 0)}W-{s.get('missed', 0)}L"]
        if hr is not None:
            bits.append(f"{hr:g}% hit")
        if units is not None:
            bits.append(_units(units))
        if roi is not None:
            bits.append(f"ROI {roi:+.1f}%")
        out += ["", "📊 Running total: " + " · ".join(bits)]
    out += ["", "Not every EV+ bet lands. The edge shows over hundreds of bets, not one day."]
    return "\n".join(out)
