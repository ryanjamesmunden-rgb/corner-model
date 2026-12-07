"""Fill possession onto fixtures that were synced before possession was captured.

WHY THIS IS NEEDED AT ALL, since possession costs nothing on a fresh sync. Adding it to
STAT_TYPES means every fixture fetched FROM NOW ON carries it free, riding in the
statistics block the sync was already paying for. It does nothing for the thousands of
fixtures already on file: sync_real caches per fixture id and backfill_shots skips
anything stamped `features_at`, so an already-synced fixture would never be asked again
and `home_possession` would simply never appear on it.

The panel needs four games in a bucket before it reports an average, so without this the
possession split would show nothing at all for about six weeks and then appear one team at
a time. That is not a feature shipping late, it is a feature that looks broken.

WHAT IT COSTS. One statistics call per fixture — the same endpoint the sync uses, so the
same price as backfill_shots. Capped, newest-first and resumable on exactly the rule
backfill_formations uses, and for the same reasons: see that file's header.

IT WRITES THE POSSESSION KEYS AND NOTHING ELSE. The response carries every statistic, and
refreshing all of them while here would be free in calls and wrong in principle: the
provider revises figures, so a second fetch can disagree with the first, and silently
rewriting shot counts that the live lambda already consumes would change prices with no
record of why. Possession is the one thing that was never captured, so it is the one thing
written.

`features_at` IS DELIBERATELY NOT RE-STAMPED. It means "the shot features were captured",
which was already true; moving it would make the fixture look freshly synced to
backfill_shots. The possession keys' own presence is what makes this pass resumable.

Run: python backfill_possession.py                (300 fixtures, newest first)
     python backfill_possession.py --limit 1000
     python backfill_possession.py --dry-run      (what it WOULD ask, no calls)
     python backfill_possession.py --project-only (no API: fixture_stats -> real_matches)
"""
import argparse
import asyncio
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient

from sync_real import HEADERS, af_get, parse_team_stats

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")

#: The keys this pass exists to write. Presence of the home one is the resume marker.
FIELDS = ("home_possession", "away_possession")

DEFAULT_LIMIT = 300


def pending_filter(league_id=None) -> dict:
    """Fixtures that carry a corner count but no possession figure.

    The corner-count condition is not tidiness: possession is only read beside the corners
    it was won with, and a fixture with no corner figure is one the statistics pass never
    completed — so paying for it buys a percentage with nothing to pair it against.
    """
    q = {"home_possession": {"$exists": False}, "home_corners": {"$ne": None}}
    if league_id:
        q["league_id"] = league_id
    return q


async def fill(db, hc, limit=DEFAULT_LIMIT, league_id=None, dry_run=False) -> dict:
    limit = max(1, min(int(limit), 2000))
    q = pending_filter(league_id)
    pending = await db.fixture_stats.find(
        q, {"_id": 1, "home_id": 1, "away_id": 1, "date": 1},
    ).sort("date", -1).to_list(limit)

    # THE WHOLE BACKLOG, NOT THIS BATCH. The first version reported len(pending), which is
    # capped at `limit` — so a run of 50 always said "50", whatever was left, and the one
    # question an operator has (do I run this again?) was unanswerable from the output.
    # A separate count costs one indexed query and is the number the summary leads on.
    try:
        backlog = await db.fixture_stats.count_documents(q)
    except Exception:                                   # a count must never fail the run
        backlog = None

    out = {"backlog": backlog, "batch": len(pending), "calls": 0, "filled": 0,
           "empty": 0, "errors": 0, "last_error": None,
           "dry_run": bool(dry_run), "limit": limit}
    if dry_run or not pending:
        return out

    for fx in pending:
        try:
            resp = await af_get(hc, "/fixtures/statistics", {"fixture": fx["_id"]})
        except Exception as e:
            out["errors"] += 1
            out["last_error"] = f"{type(e).__name__}: {e}"
            # The stamp is NOT written on a failure — a failure is not an answer, so the
            # fixture is asked again next run.
            continue
        out["calls"] += 1
        per_team = {t["team"]["id"]: parse_team_stats(t.get("statistics")) for t in (resp or [])}
        home = (per_team.get(fx.get("home_id")) or {}).get("possession")
        away = (per_team.get(fx.get("away_id")) or {}).get("possession")
        if home is None and away is None:
            # STAMPED NULL ANYWAY. Plenty of lower divisions have no possession figure at
            # all, and without a stamp the whole budget would go on re-asking them for ever.
            out["empty"] += 1
        else:
            out["filled"] += 1
        await db.fixture_stats.update_one(
            {"_id": fx["_id"]},
            {"$set": {"home_possession": home, "away_possession": away}})
    return out


async def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    ap.add_argument("--league", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--project-only", action="store_true",
                    help="no API calls; copy what is cached onto team.real_matches")
    args = ap.parse_args()

    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    if not args.project_only:
        async with httpx.AsyncClient(headers=HEADERS) as hc:
            got = await fill(db, hc, limit=args.limit, league_id=args.league,
                             dry_run=args.dry_run)
        print(f"backlog={got['backlog']} batch={got['batch']} calls={got['calls']} "
              f"filled={got['filled']} empty={got['empty']} errors={got['errors']}")
        if got["last_error"]:
            print(f"last error: {got['last_error']}")
        if args.dry_run:
            return

    # THE SECOND HALF, AND THE PANEL IS BLANK WITHOUT IT. possession_splits reads
    # team.real_matches, not fixture_stats, so a fixture carrying possession is still
    # invisible until it is projected across. backfill_shots already walks STAT_TYPES —
    # which now includes possession — so its projector does this with no new code.
    import backfill_shots
    await backfill_shots.project_onto_teams()


if __name__ == "__main__":
    asyncio.run(main())
