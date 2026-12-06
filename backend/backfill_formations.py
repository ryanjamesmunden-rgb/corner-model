"""Backfill starting formations onto cached fixtures, so the fixture page can say what
shape a side lines up in and what its corners do in each.

formations.py explains at length why this is a BACKFILL over played fixtures rather than
a lookup for the game you are about to bet: the provider publishes a lineup roughly
twenty to forty minutes before kick-off, which is after the corner market has moved, so
asking about an upcoming fixture spends a call to be told nothing.

WHAT IT COSTS, SAID PLAINLY, because it is the second thing in this repo that spends per
fixture rather than per league: ONE API CALL PER FIXTURE, and unlike the statistics block
— where possession, cards and fouls all ride along free — lineups are their own endpoint
and buy exactly one thing. The backfill is therefore capped, resumable and newest-first.

RESUMABLE, AND THAT IS WHAT MAKES IT AFFORDABLE. A fixture that has been through this
carries `formations_at`, and a re-run skips it. So the cap is a per-run budget rather
than a limit on how much can ever be filled: run it daily and the record fills in over a
week without a single fixture being paid for twice.

NEWEST FIRST, because a formation from fourteen months ago describes a squad that has
since changed manager and half its midfield — the same reasoning the fixture page's form
windows already use. If the budget only reaches part of the backlog, it should reach the
part anybody will read.

A FIXTURE WITH NO LINEUP IS STILL STAMPED. The provider has no lineup at all for plenty
of lower-division fixtures, and without a stamp those would be re-requested on every run
for ever — the whole budget spent re-asking the same unanswerable questions. They get
`formations_at` with both shapes null, which reads as "asked, nothing there".

Run: python backfill_formations.py                 (200 fixtures, newest first)
     python backfill_formations.py --limit 50
     python backfill_formations.py --league eng-ch
     python backfill_formations.py --dry-run       (what it WOULD ask, no calls)
"""
import argparse
import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient

import formations
from sync_real import HEADERS, af_get

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")

#: The stamp that makes a re-run cheap. Its presence means "asked", not "found".
STAMPED = "formations_at"

#: Default per-run budget. Two hundred calls fills a busy weekend's fixtures in one go and
#: is a number a daily job can spend without thinking about it. The cap exists because
#: this endpoint has no free ride — see the header.
DEFAULT_LIMIT = 200


def pending_filter(league_id=None) -> dict:
    """Fixtures that have never been asked about.

    Only fixtures carrying a corner count qualify, and that is not a tidiness rule: a
    formation is only useful here beside the corners it produced, and a fixture with no
    corner figure is one the statistics pass has not reached either — so paying for its
    lineup buys a shape with nothing to pair it with.
    """
    q = {STAMPED: {"$exists": False}, "home_corners": {"$ne": None}}
    if league_id:
        q["league_id"] = league_id
    return q


async def fill(db, hc, limit=DEFAULT_LIMIT, league_id=None, dry_run=False) -> dict:
    """Ask the provider for the lineups of fixtures that have not been asked about."""
    limit = max(1, min(int(limit), 1000))
    pending = await db.fixture_stats.find(
        pending_filter(league_id), {"_id": 1, "home_id": 1, "away_id": 1, "date": 1},
    ).sort("date", -1).to_list(limit)

    out = {"pending": len(pending), "calls": 0, "filled": 0, "empty": 0, "errors": 0,
           "last_error": None, "dry_run": bool(dry_run), "limit": limit}
    if dry_run or not pending:
        return out

    now = datetime.now(timezone.utc).isoformat()
    for fx in pending:
        try:
            resp = await af_get(hc, "/fixtures/lineups", {"fixture": fx["_id"]})
        except Exception as e:
            out["errors"] += 1
            out["last_error"] = f"{type(e).__name__}: {e}"
            # KEEP GOING RATHER THAN ABORT. One fixture the provider chokes on should not
            # cost the rest of the run, and the stamp is deliberately NOT written — a
            # failure is not an answer, so this fixture is asked again next time.
            continue
        out["calls"] += 1
        shapes = formations.from_lineups(resp, fx.get("home_id"), fx.get("away_id"))
        if shapes["home"] or shapes["away"]:
            out["filled"] += 1
        else:
            out["empty"] += 1
        await db.fixture_stats.update_one({"_id": fx["_id"]}, {"$set": {
            "home_formation": shapes["home"], "away_formation": shapes["away"],
            STAMPED: now}})
    return out


async def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    ap.add_argument("--league", default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    async with httpx.AsyncClient(headers=HEADERS) as hc:
        got = await fill(db, hc, limit=args.limit, league_id=args.league,
                         dry_run=args.dry_run)
    print(f"pending={got['pending']} calls={got['calls']} filled={got['filled']} "
          f"empty={got['empty']} errors={got['errors']}")
    if got["last_error"]:
        print(f"last error: {got['last_error']}")


if __name__ == "__main__":
    asyncio.run(main())
