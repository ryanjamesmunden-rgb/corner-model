"""IS THE AWAY SIDE'S UNDER A REAL ANGLE IN EUROPE, OR JUST AN AWAY-FAVOURITE ANGLE?

THE CLAIM. A strong side away in a UEFA tie — Juventus or Celtic at a smaller club — wins
comfortably and takes fewer corners than its league form implies, so the away side's UNDER
is underpriced. This replays every stored fixture and scores it.

THE CONTROL IS THE WHOLE POINT, and it is why this harness exists rather than a filter on
the value board. "UEFA away favourite" bundles three things that each move corners:

  being away            ... measured by the domestic away rows here
  being the favourite   ... measured by the gap buckets, in BOTH competitions
  the tie being European ... what is left once the first two are held still

measure_chase_filter already found the second on its own: a side 0.4+ goals a game better
than its opponent had the model overrating its corners by 4.6-4.9 points across 19,738
team-matches, in domestic football, with no European tie anywhere near it. So a UEFA-away
bucket that shows the same 4-5 points is that finding wearing a European shirt, and the
competition adds nothing you could not have had from the gap alone. The question this
answers is not "does the under land" — it is "does EUROPE do anything the gap does not".

WALK-FORWARD, and history is every competition. A side's rows only ever hold games played
before the match being scored. The history is NOT filtered to domestic games, because the
live board does not filter it either: the claim under test is about a projection built the
way the site builds it, so a harness that cleaned the history would be measuring a model
nobody ships.

THE MODEL is the plain one every harness in this folder uses — the side's corners won and
the opponent's corners conceded, averaged, through the shipped negative binomial. A
bucket's gap is therefore how far that bucket sits from a fair price, not from a book's.

  model under% BELOW actual under%  -> unders land more often than priced. THE CLAIM.
  model under% ABOVE actual under%  -> unders land less often than priced.

NO PRICES. Stored odds cover a fifth of settled claims and almost no European ties, so
there is nothing here to compute a realised ROI from and this prints none. What it prints
instead is the actual under-rate and the price that rate needs, which is the number that
decides whether an angle survives contact with a real book.

CONTROLS. RANDOM A / RANDOM B are a coin flip per row and must come out flat. If they
separate, the harness is manufacturing structure and nothing else in the output means
anything.

WHAT WOULD COUNT. The UEFA-away-favourite bucket's gap must beat the DOMESTIC
away-favourite bucket's gap by more than the random rows wander, on a few hundred rows.
Equal gaps mean the angle is the strength gap, which is already known and does not need
a competition filter.

Usage:  python measure_euro_away.py
"""
import asyncio
import math
import os
import random
from collections import defaultdict, deque
from pathlib import Path

from dotenv import load_dotenv
from motor.motor_asyncio import AsyncIOMotorClient

import game_state as gs

ROOT = Path(__file__).parent
load_dotenv(ROOT / ".env")

#: The away side's OWN corner count, under each of these.
LINES = [3, 4, 5, 6]
NB_R = 11            # what ships
MIN_BUCKET = 40      # below this a bucket is an anecdote and is labelled one

#: The three UEFA competitions in CUP_META. eflt is a cup too and is not European, so it
#: is deliberately not here: it would put League One reserve sides in the European bucket.
EURO_IDS = {"ucl", "uel", "uecl"}

#: Fixed so two runs agree. The controls exist to be flat, not to be surprising.
RNG = random.Random(20261210)


def nb_ge(L, lam, r=NB_R):
    if lam <= 0:
        return 0.0
    p = r / (r + lam)

    def pmf(k):
        return math.exp(math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1)
                        + r * math.log(p) + k * math.log(1 - p))
    return max(0.0, min(1.0, 1 - sum(pmf(k) for k in range(L))))


def nb_under(L, lam, r=NB_R):
    """P(X < L) — the away side stays UNDER L corners."""
    return 1.0 - nb_ge(L, lam, r)


def avg(d):
    return sum(d) / len(d) if d else 0.0


def gap_band(gap):
    """Same bands as measure_chase_filter, so the two outputs can be read side by side.

    `gap` is the OPPONENT's goal difference per game minus ours, so negative means we are
    the stronger side — which is the case the claim is about.
    """
    if gap is None:
        return None
    if gap >= 1.5:
        return "opp 1.5+ better"
    if gap >= gs.MISMATCH_GD:
        return f"opp {gs.MISMATCH_GD}-1.5 better"
    if gap >= 0.4:
        return "opp 0.4-1.0 better"
    if gap >= gs.CLOSE_LOW:
        return "level (+/-0.4)"
    if gap >= -1.5:
        return "we are 0.4-1.5 better"
    return "we are 1.5+ better"


def row_for(m: dict, side: str) -> dict:
    """One fixture_stats document -> one real_matches-shaped row for `side`."""
    o = "away" if side == "home" else "home"
    return {"home": side == "home",
            "corners_for": m[f"{side}_corners"], "corners_against": m[f"{o}_corners"],
            "goals_for": m.get(f"{side}_goals"), "goals_against": m.get(f"{o}_goals"),
            "fh_goals_for": m.get(f"{side}_fh_goals"),
            "fh_goals_against": m.get(f"{o}_fh_goals"),
            "shots_for": m.get(f"{side}_shots") or 0}


def report(name, stat, rows, lam_sum, act_sum):
    n = rows
    tag = "" if n >= MIN_BUCKET else "   <- thin, an anecdote"
    print(f"\n{name}  ({n} away games){tag}")
    if not n:
        return
    print(f"   corners: model expected {lam_sum / n:.2f} a game, actually {act_sum / n:.2f}"
          f"  ({act_sum / n - lam_sum / n:+.2f})")
    print(f"   {'line':>8} {'model under%':>13} {'actual under%':>14} "
          f"{'gap':>7} {'price that rate needs':>23}")
    for L in LINES:
        model_pc, hits, seen = stat[L]
        if not seen:
            continue
        mp = model_pc / seen * 100.0
        ap = hits / seen * 100.0
        need = (100.0 / ap) if ap else float("inf")
        print(f"   under {L:>2} {mp:>12.1f}% {ap:>13.1f}% {ap - mp:>+7.1f} "
              f"{need:>22.2f}")


async def run():
    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    matches = await db.fixture_stats.find({}, {"_id": 0}).to_list(60000)
    matches = [m for m in matches
               if m.get("home_corners") is not None and m.get("away_corners") is not None
               and m.get("home_id") and m.get("away_id") and m.get("date")]
    matches.sort(key=lambda m: m["date"])
    print(f"{len(matches)} stored fixtures with corners on both sides.")

    hist = defaultdict(lambda: deque(maxlen=gs.STATE_WINDOW))
    stat = defaultdict(lambda: {L: [0.0, 0, 0] for L in LINES})
    rows = defaultdict(int)
    lam_sum = defaultdict(float)
    act_sum = defaultdict(float)
    euro_seen = thin = 0

    for m in matches:
        h, a = m["home_id"], m["away_id"]
        lid = m.get("league_id")
        euro = lid in EURO_IDS
        if euro:
            euro_seen += 1

        # ONLY THE AWAY SIDE IS SCORED. The claim is about the away team's own corner
        # count, so the home side is history and nothing else.
        mine, theirs = list(hist[a]), list(hist[h])
        if len(mine) >= gs.FORM_WINDOW and len(theirs) >= gs.FORM_WINDOW:
            gd_us = gs.goal_diff_per_game(mine)
            gd_them = gs.goal_diff_per_game(theirs)
            gap = (gd_them - gd_us) if (gd_us is not None and gd_them is not None) else None
            band = gap_band(gap)
            lam = (avg([r["corners_for"] for r in mine[-gs.FORM_WINDOW:]])
                   + avg([r["corners_against"] for r in theirs[-gs.FORM_WINDOW:]])) / 2.0
            actual = m["away_corners"]
            comp = "UEFA" if euro else "domestic"

            buckets = [f"{comp} away ALL"]
            if band:
                buckets.append(f"{comp} away, {band}")
            # The claim's exact shape, in one bucket, in both competitions so they compare.
            if gap is not None and gap < gs.CLOSE_LOW:
                buckets.append(f"{comp} away FAVOURITE (any margin)")
            buckets.append("[control] RANDOM A" if RNG.random() < 0.5
                           else "[control] RANDOM B")

            for b in buckets:
                rows[b] += 1
                lam_sum[b] += lam
                act_sum[b] += actual
                for L in LINES:
                    s = stat[b][L]
                    s[0] += nb_under(L, lam)
                    s[1] += 1 if actual < L else 0
                    s[2] += 1
        else:
            thin += 1

        hist[h].append(row_for(m, "home"))
        hist[a].append(row_for(m, "away"))

    print(f"{euro_seen} of them are UEFA ties (ucl/uel/uecl).")
    print(f"{thin} away sides skipped for having under {gs.FORM_WINDOW} games of history.")
    print("\nA POSITIVE gap means the under landed MORE often than the model priced it.")

    order = [b for b in ("UEFA away ALL", "UEFA away FAVOURITE (any margin)",
                         "domestic away ALL", "domestic away FAVOURITE (any margin)")
             if b in rows]
    order += sorted(b for b in rows
                    if b not in order and not b.startswith("[control]"))
    order += sorted(b for b in rows if b.startswith("[control]"))
    for b in order:
        report(b, stat[b], rows[b], lam_sum[b], act_sum[b])

    print("\nREAD IT LIKE THIS. Compare 'UEFA away FAVOURITE' against 'domestic away"
          "\nFAVOURITE'. If the two gaps match, the angle is the strength gap and the"
          "\ncompetition is doing nothing. The random rows say how far a bucket can"
          "\nwander on its own.")


if __name__ == "__main__":
    asyncio.run(run())
