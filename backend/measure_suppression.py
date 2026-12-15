"""DOES A BOTH-DEFENCES-TIGHT MATCHUP ACTUALLY SUPPRESS THE CORNER COUNT?

THE CLAIM, and the game that prompted it. Benfica v Braga, 14 December. Benfica concede
2.3 corners a game at home and Braga 3.8 away, against a Liga Portugal average of 4.71 —
both defences below 0.85 of the league at the venue they were about to play. The fixture
page now prints a note saying so, and the note ends "expect the count nearer the lower
end of the ladder."

THE GAME FINISHED ON 12 CORNERS, which is above par, so the note was wrong on the
full-match total. It was right on both team lines (Benfica 8, needed 9; Braga 4, needed
6). This harness exists because one fixture cannot tell those two apart, and a note that
is right about the wrong thing is worse than no note.

THE CONTROL IS THE WHOLE POINT. "Both defences tight" bundles two things:

  the defences being good          ... what the note claims to be reading
  one side being much better       ... which already has a known, large effect

measure_chase_filter found the second on its own: a side 0.4+ goals a game better than
its opponent had the model overrating its corners by 4.6-4.9 points across 19,738
team-matches. Benfica v Braga was exactly that game. So a both-tight bucket that shows
the same few points is the strength gap wearing a defensive shirt, and the note is
measuring something the board already knows. Every bucket below is therefore ALSO cut by
the gap band, so a both-tight mismatch can be compared against an ordinary mismatch.

WHAT IS NOT MEASURED HERE, AND WHY. The sharper version of the claim is about the FIRST
HALF: a suppressed game starts slowly and the total catches up once it opens. Benfica v
Braga had 2 corners in the first half and 10 in the second, off 9 shots and then 30.
Nothing in this harness tests that, because fixture_stats stores `home_fh_goals` and
`away_fh_goals` but NO first-half corners — on any route, from any league, for any
season. That gap is a provider limitation (see issue #260), not an oversight here, and
it cannot be closed by replaying what is stored. The closest proxy available is the
first-half GOALS, which this prints as a separate panel: a both-tight bucket that is also
goalless at the break is evidence the mechanism is real, but it is goals standing in for
corners and must not be read as more than that.

WALK-FORWARD. Every side's record holds only games played before the fixture being
scored, and the league average is the running one, so a bucket can never see a number
that did not exist at kick-off.

THE MODEL is the plain one every harness in this folder uses: the side's corners won and
the opponent's corners conceded, averaged, through the shipped negative binomial. The
match total is the two sides' lambdas added.

  actual BELOW model  -> the matchup suppresses. THE CLAIM.
  actual ABOVE model  -> it does not, and the note should not say it does.

CONTROLS. RANDOM A / RANDOM B are a coin flip per row and must come out flat. If they
separate, the harness is manufacturing structure and nothing else here means anything.

WHAT WOULD COUNT. The both-tight bucket's suppression must beat the SAME GAP BAND's
ordinary bucket by more than the random rows wander, on a few hundred fixtures. Equal
means the note is reading the strength gap and should be dropped.

Usage:  python measure_suppression.py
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

#: MATCH TOTAL lines, which is what the note's "lower end of the ladder" refers to.
LINES = [8, 9, 10, 11, 12]
NB_R = 11            # what ships
MIN_BUCKET = 40      # below this a bucket is an anecdote and is labelled one

#: THE NOTE'S OWN THRESHOLDS, imported rather than restated, so the harness cannot
#: measure a rule the site does not apply. lib/suppression.js holds the same two numbers
#: and a test pins them to game_state's.
TIGHT_RATIO = gs.TIGHT_RATIO
MIN_VENUE_GAMES = 5
VENUE_WINDOW = 10    # the fixture page's ladder window, which the note reads

#: A league needs this many games on the clock before its running average is a yardstick
#: rather than a rumour.
MIN_LEAGUE_GAMES = 60

#: Fixed so two runs agree. The controls exist to be flat, not to be surprising.
RNG = random.Random(20261215)


def nb_ge(L, lam, r=NB_R):
    if lam <= 0:
        return 0.0
    p = r / (r + lam)

    def pmf(k):
        return math.exp(math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1)
                        + r * math.log(p) + k * math.log(1 - p))
    return max(0.0, min(1.0, 1 - sum(pmf(k) for k in range(L))))


def avg(d):
    return sum(d) / len(d) if d else 0.0


def gap_band(gap):
    """Same bands as measure_chase_filter and measure_euro_away, so all three read
    side by side. `gap` is the OPPONENT's goal difference per game minus ours."""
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
    o = "away" if side == "home" else "home"
    return {"home": side == "home",
            "corners_for": m[f"{side}_corners"], "corners_against": m[f"{o}_corners"],
            "goals_for": m.get(f"{side}_goals"), "goals_against": m.get(f"{o}_goals"),
            "fh_goals_for": m.get(f"{side}_fh_goals"),
            "fh_goals_against": m.get(f"{o}_fh_goals"),
            "shots_for": m.get(f"{side}_shots") or 0}


def venue_conceded(rows, at_home):
    """What this side has allowed at the venue it is about to play, over the same window
    the fixture page's ladder uses. None when the record is too thin to read — the note
    refuses those rather than calling a 3-game sample a defence."""
    pool = [r for r in rows if r["home"] is at_home][-VENUE_WINDOW:]
    if len(pool) < MIN_VENUE_GAMES:
        return None
    return avg([r["corners_against"] for r in pool])


def report(name, stat, rows, lam_sum, act_sum, fh_blank, fh_seen):
    n = rows
    tag = "" if n >= MIN_BUCKET else "   <- thin, an anecdote"
    print(f"\n{name}  ({n} fixtures){tag}")
    if not n:
        return
    print(f"   match total: model expected {lam_sum / n:.2f}, actually {act_sum / n:.2f}"
          f"  ({act_sum / n - lam_sum / n:+.2f})")
    if fh_seen:
        print(f"   goalless at the break: {fh_blank / fh_seen * 100:.1f}% of {fh_seen}"
              f"   (a PROXY for a slow first half — goals, not corners)")
    print(f"   {'line':>9} {'model over%':>12} {'actual over%':>13} {'gap':>7}")
    for L in LINES:
        model_pc, hits, seen = stat[L]
        if not seen:
            continue
        mp = model_pc / seen * 100.0
        ap = hits / seen * 100.0
        print(f"   over {L:>3} {mp:>12.1f}% {ap:>12.1f}% {ap - mp:>+7.1f}")


async def run():
    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    matches = await db.fixture_stats.find({}, {"_id": 0}).to_list(60000)
    matches = [m for m in matches
               if m.get("home_corners") is not None and m.get("away_corners") is not None
               and m.get("home_id") and m.get("away_id") and m.get("date")]
    matches.sort(key=lambda m: m["date"])
    print(f"{len(matches)} stored fixtures with corners on both sides.")

    hist = defaultdict(lambda: deque(maxlen=gs.STATE_WINDOW))
    lg_corners = defaultdict(list)      # running corners-per-side, per league
    stat = defaultdict(lambda: {L: [0.0, 0, 0] for L in LINES})
    rows = defaultdict(int)
    lam_sum = defaultdict(float)
    act_sum = defaultdict(float)
    fh_blank = defaultdict(int)
    fh_seen = defaultdict(int)
    thin = no_league = both_tight = 0

    for m in matches:
        h, a = m["home_id"], m["away_id"]
        lid = m.get("league_id")
        hh, ah = list(hist[h]), list(hist[a])

        # The running league average, from games already played. A league the sync only
        # just reached has no yardstick, and the note would not fire there either.
        pool = lg_corners[lid]
        lg_avg = avg(pool) if len(pool) >= MIN_LEAGUE_GAMES else None

        if (len(hh) >= gs.FORM_WINDOW and len(ah) >= gs.FORM_WINDOW
                and lg_avg and lg_avg > 0):
            h_con = venue_conceded(hh, True)
            a_con = venue_conceded(ah, False)
            both = (h_con is not None and a_con is not None
                    and h_con <= lg_avg * TIGHT_RATIO
                    and a_con <= lg_avg * TIGHT_RATIO)
            either = (h_con is not None and a_con is not None
                      and ((h_con <= lg_avg * TIGHT_RATIO)
                           != (a_con <= lg_avg * TIGHT_RATIO)))
            if both:
                both_tight += 1

            gd_h = gs.goal_diff_per_game(hh)
            gd_a = gs.goal_diff_per_game(ah)
            # Signed from the HOME side's view, so one band labels the fixture.
            gap = (gd_a - gd_h) if (gd_h is not None and gd_a is not None) else None
            band = gap_band(gap)
            mismatch = gap is not None and abs(gap) >= 0.4

            lam = ((avg([r["corners_for"] for r in hh[-gs.FORM_WINDOW:]])
                    + avg([r["corners_against"] for r in ah[-gs.FORM_WINDOW:]])) / 2.0
                   + (avg([r["corners_for"] for r in ah[-gs.FORM_WINDOW:]])
                      + avg([r["corners_against"] for r in hh[-gs.FORM_WINDOW:]])) / 2.0)
            actual = m["home_corners"] + m["away_corners"]

            hfg, afg = m.get("home_fh_goals"), m.get("away_fh_goals")
            blank = (hfg == 0 and afg == 0) if (hfg is not None and afg is not None) else None

            label = "BOTH TIGHT" if both else ("one tight" if either else "neither tight")
            buckets = [f"{label}  (all)"]
            # THE CONTROL THAT DECIDES IT: the same gap band, with and without the
            # defences. If these two match, the note is reading the gap.
            if band:
                buckets.append(f"{label}  {band}")
            buckets.append(f"{label}  {'mismatch' if mismatch else 'close game'}")
            buckets.append("[control] RANDOM A" if RNG.random() < 0.5
                           else "[control] RANDOM B")

            for b in buckets:
                rows[b] += 1
                lam_sum[b] += lam
                act_sum[b] += actual
                if blank is not None:
                    fh_seen[b] += 1
                    fh_blank[b] += 1 if blank else 0
                for L in LINES:
                    s = stat[b][L]
                    s[0] += nb_ge(L, lam)
                    s[1] += 1 if actual >= L else 0
                    s[2] += 1
        elif not lg_avg:
            no_league += 1
        else:
            thin += 1

        if lid:
            lg_corners[lid] += [m["home_corners"], m["away_corners"]]
        hist[h].append(row_for(m, "home"))
        hist[a].append(row_for(m, "away"))

    print(f"{both_tight} fixtures where BOTH defences were below "
          f"{TIGHT_RATIO:.2f} of their league at the venue.")
    print(f"{thin} skipped for thin team history, {no_league} for no league yardstick yet.")
    print("\nA NEGATIVE gap means the total came in BELOW what the model priced — "
          "which is\nwhat the note on the fixture page claims will happen.")

    order = [b for b in rows if b.startswith("BOTH TIGHT")]
    order += [b for b in rows if b.startswith("one tight")]
    order += [b for b in rows if b.startswith("neither")]
    order.sort(key=lambda b: (not b.endswith("(all)"), b))
    order += sorted(b for b in rows if b.startswith("[control]"))
    for b in order:
        report(b, stat[b], rows[b], lam_sum[b], act_sum[b], fh_blank[b], fh_seen[b])

    print("\nREAD IT LIKE THIS. Compare 'BOTH TIGHT  mismatch' against 'neither tight"
          "\nmismatch'. If the two suppressions match, the note is reading the strength"
          "\ngap, which the board already knows, and the note should go. The random rows"
          "\nsay how far a bucket can wander on its own."
          "\n\nThe goalless-at-the-break line is a PROXY and nothing more. First-half"
          "\ncorners are not stored by any provider route this project has, so the"
          "\nsharper claim — that suppression is a FIRST-HALF effect that the full-time"
          "\ntotal recovers from — cannot be tested from this database at all.")


if __name__ == "__main__":
    asyncio.run(run())
