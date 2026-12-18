"""Fetch corner prices for upcoming fixtures and store them, so the board stops waiting
on somebody typing them in.

WHAT THIS REPLACES. Every price on the site is hand-entered: db.odds holds one document
per fixture stamped `source: "manual"`, and the value features trust only that stamp
because the seeders write `fair_odds * uniform(0.90, 1.15)`. So the pricing page is the
bottleneck every value feature waits on, and scanning a whole matchday by hand is the job
nobody has time for.

WHAT IT COSTS, SAID PLAINLY, because this is the reason it is not simply run over
everything twice a day: ONE API CALL PER FIXTURE. The board carries roughly 300 fixtures
a week and a price is only useful if it is refreshed, so fetching everything repeatedly is
the expensive way to do this. `--days` and `--leagues` narrow it, `--limit` caps it, and
the default is deliberately small. Check the printed call count before widening it.

WHERE IT WRITES, AND WHY NOT INTO db.odds. Feed prices go to their own collection,
db.odds_feed. db.odds is one document per fixture with a single `source` flag that
set_odds merges dicts into — so writing here would either overwrite a price a human chose
or be overwritten by one, and that one flag could never say which key came from where.
Separate collections mean a manual price always wins, a feed price ages on its own clock,
and neither can quietly become the other. See odds_feed.merge_prices.

WHAT IT STORES. Only the three markets this app can actually price: the match total and
each side's own corners, on .5 lines only. Half-time markets and Asian integer lines are
refused on purpose and odds_feed.py says why at length — both would put a confident EV
figure on the board against the wrong event.

Run: python fetch_odds.py                      (next 2 days, capped)
     python fetch_odds.py --days 3 --limit 60
     python fetch_odds.py --leagues eng-ch eng-l1
     python fetch_odds.py --dry-run            (what it WOULD fetch, no calls, no writes)
"""
import argparse
import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient

import odds_feed
from odds_feed import SOURCE, feed_doc, first_entry
from sync_real import af_get

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")

#: ONE DAY, BECAUSE THE MARKETS DO NOT EXIST BEFORE THEN. Measured: a window pass over
#: 62 fixtures spanning seven days came back `priced: 2, unpriced: 60` with no errors —
#: the books simply had not opened a corner market yet. The two that priced kicked off
#: that evening. Série B settles it as timing rather than coverage: its fixtures priced
#: fine when sampled on the day and returned nothing when asked about four days ahead.
#:
#: So a wider window does not buy earlier prices, it buys empty answers at one API call
#: each. Sixty of them, in the run that produced this comment.
#:
#: THAT WAS TRUE WHEN IT WAS MEASURED AND IT IS NOT TRUE NOW. Re-measured on 17 Nov 2026:
#: a window pass over 100 fixtures spanning six days came back `priced: 83, unpriced: 17`,
#: and the fixtures that priced included Saturday's — four days out — across the
#: Bundesliga, 2. Bundesliga, La Liga and Serie B. The books have started opening corner
#: markets several days ahead of where they used to.
#:
#: DEFAULT_DAYS STAYS AT 1 ANYWAY, because this constant governs the pass that runs every
#: hour, and widening THAT would re-pay for the same fixture a dozen times a day. Reaching
#: further ahead is a different job with a different rule — fetch_ahead below prices only
#: what has never been priced — and it runs once a day on its own schedule.
DEFAULT_DAYS = 1

#: 40 -> 150 (6 Dec 2026). The old number dates from an unpaid plan, where a call was the
#: scarce thing and the header above spends four paragraphs saying so. It is not scarce
#: now. DEFAULT_DAYS is untouched: everything the comment above says about a wide window
#: on an hourly pass is still true, and reaching further ahead is fetch_ahead's job.
#:
#: STILL A CEILING, NOT A TARGET. Runs stop early when there is nothing left to price, and
#: the printed `calls` is the bill. GET /api/provider/budget reports the plan's real daily
#: allowance and what the scheduled jobs intend to spend against it.
DEFAULT_LIMIT = 150

#: How far ahead the once-a-day pass reaches, and where it starts. It begins beyond the
#: hourly pass's reach so the two do not pay for the same fixture on the same day.
AHEAD_FROM_DAYS = 1
AHEAD_DAYS = 6
AHEAD_LIMIT = 120

#: A price older than this is a memory of a price. The board should age it out rather than
#: rank on it; this is the same reasoning as set_odds stamping `updated_at`.
STALE_HOURS = 12


def _iso(value):
    """An ISO timestamp as an aware datetime, or None. Never raises on stored junk."""
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _now():
    return datetime.now(timezone.utc)


async def upcoming(db, days: int, leagues, limit: int):
    """Fixtures that have not kicked off yet, soonest first.

    SOONEST FIRST BECAUSE THE BUDGET IS FINITE. If the limit cuts the list, the fixtures
    that get priced should be the ones about to be bet, not whichever the database
    happened to return."""
    now = _now()
    q = {"date": {"$gte": now.isoformat(),
                  "$lte": (now + timedelta(days=days)).isoformat()}}
    if leagues:
        q["league_id"] = {"$in": list(leagues)}
    rows = await db.fixtures.find(q, {"_id": 0}).sort("date", 1).to_list(limit * 3)
    out = []
    for fx in rows:
        api_fid = fx.get("api_fixture_id") or str(fx.get("fixture_id", "")).split("-")[-1]
        if not str(api_fid).isdigit():
            continue
        out.append((fx, int(api_fid)))
        if len(out) >= limit:
            break
    return out


#: How long to leave a fixture whose corner market has not opened before asking again.
#:
#: WITHOUT THIS, SCANNING OFTEN IS UNAFFORDABLE. An unopened market leaves no trace, so
#: every run re-asks every one of them at a call apiece — 72 of last night's 120 calls
#: went on markets that were not open, and running four times a day would simply have
#: spent that four times over.
#:
#: TIGHTER NEAR KICK-OFF, because that is when books actually open corner markets. And a
#: fixture asked repeatedly with nothing to show backs off: some competitions are never
#: quoted at all, and those would otherwise burn calls every run for a week.
RECHECK_GIVE_UP = 4


def recheck_after_hours(hours_to_kickoff: float, checks: int = 0) -> float:
    if hours_to_kickoff <= 24:
        return 2
    if checks >= RECHECK_GIVE_UP:
        return 24
    if hours_to_kickoff <= 48:
        return 6
    if hours_to_kickoff <= 96:
        return 12
    return 24


async def _stamp_checked(db, fx, api_fid):
    """Record that we looked, even though there was nothing to store.

    An unopened market used to write nothing at all, so the next run could not tell a
    fixture nobody had asked about from one asked an hour ago. The document stays with an
    empty `odds` map, which every reader already treats as unpriced — see the note in
    unpriced_ahead — so this adds a timestamp and changes nothing else.
    """
    await db.odds_feed.update_one(
        {"fixture_id": fx["fixture_id"]},
        {"$set": {"checked_at": _now().isoformat()},
         "$inc": {"checks": 1},
         "$setOnInsert": {"fixture_id": fx["fixture_id"], "api_fixture_id": api_fid,
                          "odds": {}}},
        upsert=True)


async def fetch_one(hc, db, fx, api_fid, write=True):
    """One fixture: one API call, one upsert. Returns a short result line."""
    entry = first_entry(await af_get(hc, "/odds", {"fixture": api_fid}))
    if entry is None:
        if write:
            await _stamp_checked(db, fx, api_fid)
        return {"fixture_id": fx["fixture_id"], "priced": 0, "books": 0,
                "note": "no bookmaker quotes this fixture yet"}
    doc = feed_doc(fx["fixture_id"], api_fid, entry, _now().isoformat(),
                   kickoff=fx.get("date"))
    # The stamp rides along, so a fixture quoted with no USABLE corner line — a doc with
    # an empty odds map — is on the same back-off as one nobody quoted at all.
    doc["checked_at"] = _now().isoformat()
    if write:
        # KEEP THE PRICE THIS WRITE IS ABOUT TO DESTROY. `$set: doc` replaces `odds`
        # wholesale, so before this the previous price was gone the moment a refresh
        # landed and "has it drifted?" was unanswerable for any game not yet played.
        # `$push` with `$slice` is atomic with the `$set` and self-trimming, so the
        # document cannot grow without bound and no migration is needed: a document
        # written before today simply has no `history`, which odds_feed.drifts reads as
        # "not known" rather than as "flat".
        update = {"$set": doc, "$inc": {"checks": 1}}
        snap = odds_feed.history_entry(doc)
        if snap:
            update["$push"] = {"history": {"$each": [snap],
                                           "$slice": -odds_feed.PRICE_HISTORY}}
        await db.odds_feed.update_one({"fixture_id": doc["fixture_id"]}, update, upsert=True)
    return {"fixture_id": fx["fixture_id"], "priced": len(doc["odds"]),
            "books": len(doc["bookmakers"]), "skipped": doc["skipped_total"],
            "keys": sorted(doc["odds"])}



def has_team_market(odds) -> bool:
    """Does this document carry a price the TEAM boards can actually read?

    WHY `if doc.get("odds")` WAS NOT THE SAME QUESTION. Any non-empty map counted as
    priced, so a fixture quoted with match totals and nothing else was marked done and
    never asked again — while every board that recommends a team line showed no price on
    it, for ever. Measured on a real weekend: the job reported 254 fixtures already
    priced, and 9% of the side-lines on the streak boards had a number against them. The
    two figures were about different things and only one of them was the one anybody
    reads.

    The docstring above already allowed for the empty case — a quote with no usable
    corner line writes an empty map — and the partially useful case is the same mistake
    one step along: a document that is not empty but holds nothing the caller wants.

    A TEAM MARKET, NOT BOTH TEAMS' MARKETS. Requiring a price on each side would be
    closer to what a board needs and would keep re-asking every fixture whose book quotes
    only one end, which some do all season. One side is the minimum that makes any board
    row possible, and the recheck back-off above is what stops the rest from being asked
    for ever.
    """
    return any(str(k).startswith(("home_", "away_")) for k in (odds or {}))


async def unpriced_ahead(db, days: int, from_days: int, leagues, limit: int,
                         prefer=None):
    """Fixtures further out than the hourly pass reaches that have NO price yet.

    THE FILTER IS WHAT MAKES THIS AFFORDABLE. `upcoming` takes the soonest N whatever
    their state, which is right for a pass that runs every hour against games about to be
    bet — it is re-reading prices that move. Reaching six days out on that rule would
    re-pay for every fixture once a day until it kicked off, for a price that had not
    changed since the morning.

    This asks a different question: which of these has nobody captured AT ALL. The answer
    shrinks to nothing as a week fills in, so the first run of a week is expensive and
    every run after it is nearly free — and a market that opens on Wednesday is picked up
    on Wednesday rather than on Friday night.

    AN EMPTY DOCUMENT COUNTS AS UNPRICED. fetch_one writes nothing when no bookmaker
    quotes the fixture, but a quote carrying no usable corner line does write a doc with
    an empty `odds` map. Treating that as "done" would mean never looking again at exactly
    the fixtures whose market had not opened yet, which is the thing this exists to catch.

    `prefer` IS WHAT THE BUDGET IS FOR. Sorted by date alone the call ceiling is spent on
    whatever kicks off soonest, which on a Monday is Tuesday's card — and the Saturday
    fixtures carrying the week's best runs are never reached at all. A run on 23 Nov 2026
    made 120 calls, priced 48, found 72 markets not open, reported `capped: true`, and
    left every one of that weekend's twenty streak picks without a price.

    So fixtures the board would actually recommend go first. It costs nothing: the same
    ceiling, aimed at the games somebody is going to want a price for. Everything else
    follows in date order exactly as before.
    """
    now = _now()
    lo = (now + timedelta(days=from_days)).isoformat()
    hi = (now + timedelta(days=days)).isoformat()
    q = {"date": {"$gte": lo, "$lte": hi}}
    if leagues:
        q["league_id"] = {"$in": list(leagues)}
    rows = await db.fixtures.find(q, {"_id": 0}).sort("date", 1).to_list(limit * 6)
    if not rows:
        return [], 0
    wanted = set(prefer or ())
    if wanted:
        # Stable: the preferred fixtures keep their own date order, and so does the rest.
        rows.sort(key=lambda fx: 0 if fx.get("fixture_id") in wanted else 1)
    ids = [fx["fixture_id"] for fx in rows]
    kick_of = {fx["fixture_id"]: fx.get("date") for fx in rows}
    have, looked, refresh = set(), {}, 0
    async for doc in db.odds_feed.find(
            {"fixture_id": {"$in": ids}},
            {"_id": 0, "fixture_id": 1, "odds": 1, "checked_at": 1, "checks": 1,
             "fetched_at": 1, "kickoff": 1}):
        fid = doc["fixture_id"]
        if has_team_market(doc.get("odds")):
            # "ALREADY PRICED" NOW MEANS PRICED WITH SOMETHING THE BOARD WILL SHOW.
            #
            # It used to mean the document held a team market at any age, and the board
            # separately discarded anything over twelve hours old, so a fixture could be
            # priced and invisible at the same time with nothing able to refresh it.
            # Books post Saturday corner markets on the Monday or Tuesday, this pass
            # picked them up then and never looked again, and by midweek the board showed
            # a blank weekend: 239 fixtures reported as priced, 0 of Sunday's 59 with a
            # price on screen.
            #
            # The same function the board uses decides it, so the two cannot drift apart
            # again — and because the tolerance scales with the distance to kick-off, a
            # price bought on Monday for Saturday is re-asked a couple of times across the
            # week rather than daily. That is what makes this affordable: the old rule's
            # whole purpose was to avoid re-paying for every fixture every day, and it
            # still does.
            # `now` IS PASSED, NOT TAKEN INSIDE. This module's clock is `_now()`, which
            # the tests freeze; a helper reading the wall clock for itself would age every
            # stored fixture by the gap between the frozen date and today and report the
            # whole week as due.
            if odds_feed.price_is_stale(doc.get("fetched_at"),
                                        doc.get("kickoff") or kick_of.get(fid),
                                        now=now):
                refresh += 1
            else:
                have.add(fid)
        elif doc.get("checked_at"):
            looked[fid] = (doc["checked_at"], doc.get("checks") or 0)
    out, taken_preferred, skipped_recent = [], 0, 0
    for fx in rows:
        if fx["fixture_id"] in have:
            continue
        # ASKED RECENTLY AND STILL NOTHING: leave it. The market has not opened, and the
        # whole point of the stamp is that a second look an hour later costs a call and
        # returns the same empty answer. recheck_after_hours decides when it is due.
        seen = looked.get(fx["fixture_id"])
        if seen:
            when, checks = seen
            last = _iso(when)
            ko = _iso(fx.get("date"))
            if last is not None:
                hours_out = ((ko - now).total_seconds() / 3600) if ko else 999
                if (now - last).total_seconds() / 3600 < recheck_after_hours(hours_out,
                                                                            checks):
                    skipped_recent += 1
                    continue
        api_fid = fx.get("api_fixture_id") or str(fx.get("fixture_id", "")).split("-")[-1]
        if not str(api_fid).isdigit():
            continue
        out.append((fx, int(api_fid)))
        if fx["fixture_id"] in wanted:
            taken_preferred += 1
        if len(out) >= limit:
            break
    return out, len(have), taken_preferred, skipped_recent, refresh


async def fetch_ahead(db, days: int = AHEAD_DAYS, from_days: int = AHEAD_FROM_DAYS,
                      limit: int = AHEAD_LIMIT, leagues=None, prefer=None) -> dict:
    """Price the week ahead, once, as each market opens.

    WHAT THIS BUYS. Until it existed the board could not show a weekend game until the
    hourly pass reached it, about a day out — so the only prices anybody saw were the ones
    left after the market had already moved. This reads them when they open.

    `skipped_priced` is reported because it is the number that says the rule is working:
    it should climb through the week while `calls` falls towards nothing.
    """
    todo, already, preferred, recent, refresh = await unpriced_ahead(
        db, days, from_days, leagues, limit, prefer)
    out = {"fixtures": len(todo), "calls": 0, "priced": 0, "unpriced": 0, "errors": 0,
           "lines": 0, "capped": len(todo) >= limit, "skipped_priced": already,
           # HOW MANY OF THE CALLS WENT TO A GAME THE BOARD WOULD RECOMMEND. With a ceiling
           # that is being hit, this is the number that says the budget is aimed.
           "preferred": preferred, "preferred_offered": len(prefer or ()),
           # NOT A SKIP TO WORRY ABOUT: asked recently, market still shut. This is what
           # makes running several times a day cost little more than running once.
           "skipped_recent": recent,
           # PRICES THE BOARD HAD AGED OUT, now re-asked rather than left to rot. Books
           # post a Saturday corner market on the Monday, so without this the only
           # prices a weekend ever showed were whatever happened to be fetched in the
           # last twelve hours. See odds_feed.allowed_age_hours.
           "stale_refreshed": refresh,
           "from_days": from_days, "days": days}
    if not todo:
        return out
    async with httpx.AsyncClient() as hc:
        for fx, fid in todo:
            # Counted before the call, for the reason fetch_window's loop explains: a call
            # that is made is a call that is charged, whatever happens to the answer.
            out["calls"] += 1
            try:
                r = await fetch_one(hc, db, fx, fid)
            except Exception as e:
                out["errors"] += 1
                out.setdefault("last_error", f"{type(e).__name__}: {e}"[:200])
                continue
            if r["priced"]:
                out["priced"] += 1
                out["lines"] += r["priced"]
            else:
                out["unpriced"] += 1
    return out


#: How close to kick-off a capture counts as the closing price. The real closing line is
#: the last price before the off; this is the last price we can reliably reach.
CLOSING_MINUTES = 90


async def kicking_off_soon(db, minutes: int, limit: int):
    """Fixtures inside the closing window that have not kicked off yet."""
    now = _now()
    q = {"date": {"$gte": now.isoformat(),
                  "$lte": (now + timedelta(minutes=minutes)).isoformat()}}
    rows = await db.fixtures.find(q, {"_id": 0}).sort("date", 1).to_list(limit * 3)
    out = []
    for fx in rows:
        api_fid = fx.get("api_fixture_id") or str(fx.get("fixture_id", "")).split("-")[-1]
        if not str(api_fid).isdigit():
            continue
        out.append((fx, int(api_fid)))
        if len(out) >= limit:
            break
    return out


async def fetch_closing(db, minutes: int = CLOSING_MINUTES, limit: int = DEFAULT_LIMIT,
                        write: bool = True) -> dict:
    """Capture the last price before kick-off, so CLV can be computed at all.

    THIS CANNOT BE DONE AFTER THE GAME, which is the fact that shapes the whole design.
    The provider's /odds endpoint serves PRE-MATCH markets; once a fixture is played
    there is nothing left to ask for. So a closing price is not something to backfill
    later — it is something that is either captured in the hour before the off or lost for
    that fixture for good. That is why this is a separate scheduled pass rather than part
    of the twice-daily sync: the sync runs at 07:00 and 19:00, and a 15:00 kick-off is not
    near either.

    WHY IT IS WORTH A SCHEDULED JOB OF ITS OWN. A hundred settled bets cannot separate a
    5% edge from noise, but the closing price is a second opinion on every one of them,
    win or lose. It is the only evidence available that does not need hundreds of games.

    IT OVERWRITES NOTHING IT SHOULD NOT. Each capture is stamped with how many minutes
    before kick-off it was taken, and a later capture replaces an earlier one only when it
    is CLOSER to the off — so a job that runs twice in the window keeps the better
    reading, and a re-run after kick-off cannot overwrite a good capture with an empty one.
    """
    todo = await kicking_off_soon(db, minutes, limit)
    out = {"fixtures": len(todo), "calls": 0, "captured": 0, "unpriced": 0,
           "errors": 0, "kept_earlier": 0}
    if not todo:
        return out
    now = _now()
    async with httpx.AsyncClient() as hc:
        for fx, api_fid in todo:
            # Before the call, for the reason fetch_window's loop explains: a charged
            # call that is not counted is worse than one counted twice.
            out["calls"] += 1
            try:
                entry = first_entry(await af_get(hc, "/odds", {"fixture": api_fid}))
                if entry is None:
                    out["unpriced"] += 1
                    continue
                doc = feed_doc(fx["fixture_id"], api_fid, entry, now.isoformat())
                if not doc["odds"]:
                    out["unpriced"] += 1
                    continue
                try:
                    ko = datetime.fromisoformat((fx.get("date") or "").replace("Z", "+00:00"))
                    if ko.tzinfo is None:
                        ko = ko.replace(tzinfo=timezone.utc)
                    before = round((ko - now).total_seconds() / 60, 1)
                except Exception:
                    before = None
                doc["minutes_before_kickoff"] = before
                doc["captured_at"] = now.isoformat()
                doc["kickoff"] = fx.get("date")
                if write:
                    prev = await db.odds_closing.find_one(
                        {"fixture_id": doc["fixture_id"]},
                        {"_id": 0, "minutes_before_kickoff": 1})
                    old = (prev or {}).get("minutes_before_kickoff")
                    # Closer to the off wins. A capture with no readable clock never
                    # displaces one that has it.
                    if prev is not None and (before is None or
                                             (old is not None and old <= before)):
                        out["kept_earlier"] += 1
                        continue
                    await db.odds_closing.update_one({"fixture_id": doc["fixture_id"]},
                                                     {"$set": doc}, upsert=True)
                out["captured"] += 1
            except Exception as e:
                out["errors"] += 1
                out.setdefault("last_error", f"{type(e).__name__}: {e}"[:200])
    return out


async def fetch_window(db, days: int = DEFAULT_DAYS, limit: int = DEFAULT_LIMIT,
                       leagues=None) -> dict:
    """Price the next `days` of fixtures. The entry point the sync calls.

    ONE API CALL PER FIXTURE, and the returned `calls` says how many were made, because
    this is the only step in the sync that spends per-fixture rather than per-league.
    Whoever turns it on should be able to read the bill off the run record.

    A FAILURE HERE IS NEVER THE SYNC'S FAILURE. Form, fixtures and results are the data
    the whole site is built on; a price is a convenience on top of it. So every fixture is
    caught individually and the summary reports `errors` rather than raising — a provider
    hiccup on the odds endpoint must not mark a successful form sync as failed.
    """
    todo = await upcoming(db, days, leagues, limit)
    out = {"fixtures": len(todo), "calls": 0, "priced": 0, "unpriced": 0, "errors": 0,
           "lines": 0, "capped": len(todo) >= limit}
    if not todo:
        return out
    async with httpx.AsyncClient() as hc:
        for fx, fid in todo:
            # COUNTED BEFORE THE CALL, NOT AFTER IT SUCCEEDS. It was the other way round
            # and sixty calls went out against a mapping bug while this reported `calls:
            # 0` — so the run read as free as well as empty, and the one number that was
            # supposed to make the cost visible hid it instead. A call that is made is a
            # call that is charged, whatever happens to the answer, and over-counting a
            # request that never left is the safe direction for a bill.
            out["calls"] += 1
            try:
                r = await fetch_one(hc, db, fx, fid)
            except Exception as e:
                out["errors"] += 1
                out.setdefault("last_error", f"{type(e).__name__}: {e}"[:200])
                continue
            if r["priced"]:
                out["priced"] += 1
                out["lines"] += r["priced"]
            else:
                out["unpriced"] += 1
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS)
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    ap.add_argument("--leagues", nargs="*", default=None)
    ap.add_argument("--dry-run", action="store_true",
                    help="list what would be fetched; no API calls and no writes")
    ap.add_argument("--closing", action="store_true",
                    help="capture the last price before kick-off (db.odds_closing) "
                         "instead of pricing the days ahead")
    ap.add_argument("--minutes", type=int, default=CLOSING_MINUTES,
                    help="how close to kick-off counts as closing (with --closing)")
    a = ap.parse_args()

    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]

    if a.closing:
        todo = await kicking_off_soon(db, a.minutes, a.limit)
        print(f"fixtures kicking off within {a.minutes}m: {len(todo)}")
        print(f"this run will make {0 if a.dry_run else len(todo)} API call(s)\n")
        for fx, _fid in todo:
            print(f"  {fx['date'][:16]}  {fx.get('home_name')} v {fx.get('away_name')}")
        if a.dry_run:
            return
        got = await fetch_closing(db, a.minutes, a.limit)
        print(f"\ncaptured {got['captured']}/{got['fixtures']}; {got['unpriced']} had no "
              f"lines, {got['kept_earlier']} already had a closer reading, "
              f"{got['errors']} error(s)")
        print("A closing price CANNOT be fetched after the game — the provider serves "
              "pre-match markets only. Run this on a schedule or it is lost per fixture.")
        return

    todo = await upcoming(db, a.days, a.leagues, a.limit)

    print(f"fixtures in the next {a.days}d with a provider id: {len(todo)}"
          f"{' (capped at --limit)' if len(todo) >= a.limit else ''}")
    print(f"this run will make {0 if a.dry_run else len(todo)} API call(s)\n")
    if a.dry_run:
        for fx, fid in todo:
            print(f"  would fetch {fx['date'][:16]}  {fx.get('home_name')} v "
                  f"{fx.get('away_name')}  ({fx.get('league_id')})")
        return

    priced = unpriced = 0
    async with httpx.AsyncClient() as hc:
        for fx, fid in todo:
            try:
                r = await fetch_one(hc, db, fx, fid)
            except Exception as e:                       # one bad fixture is not the run
                print(f"  !! {fx['fixture_id']}: {type(e).__name__}: {e}")
                continue
            if r["priced"]:
                priced += 1
                print(f"  {fx.get('home_name','?')[:20]:<20} v "
                      f"{fx.get('away_name','?')[:20]:<20} "
                      f"{r['priced']:>2} line(s) from {r['books']} book(s)  "
                      f"{','.join(r['keys'][:6])}")
            else:
                unpriced += 1
                print(f"  {fx.get('home_name','?')[:20]:<20} v "
                      f"{fx.get('away_name','?')[:20]:<20}  -- {r.get('note','no lines')}")

    print(f"\nstored prices for {priced}/{len(todo)} fixtures; {unpriced} had none")
    print(f"written to db.odds_feed with source={SOURCE!r}; db.odds (manual) untouched")


if __name__ == "__main__":
    asyncio.run(main())
