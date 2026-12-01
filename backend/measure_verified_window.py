"""IS THE VERIFIED CARD BETTER OFF READING 10 VENUE GAMES OR 20?

THE QUESTION. verified.py grades a priced rung on counts of played games: the attacking
side's record at the line and the defence's record of conceding it, each at the venue being
played, both against break-even. It gets those games from `_src(team)`, which returns
`real_matches` — 20 games, so roughly TEN per venue. The fixture page's own panels read
`history_matches`, which is 40, so roughly TWENTY. The two disagree often enough to flip a
verdict: Barnsley 5+ at home passes on the short window and fails on the long one.

Nobody has ever measured which is right. This does.

WHY IT IS NOT OBVIOUS EITHER WAY. More games is less sampling noise — ten games can read
70% off a run that is really 50%. Fewer games is more current — a side that changed manager,
sold its winger or came up a division is a different team twenty games ago, and the long
window is still quoting it. Those pull opposite ways and the winner is an empirical
question about THIS data, not a thing to reason out.

HOW IT IS SCORED. Walk-forward over every played match: a side's venue history holds only
games played BEFORE the one being scored, and is appended to afterwards. For each window
the prediction is the number verified.py actually acts on — `min(own record, opponent's
conceded record)`, the WEAKER END, because that is what `check()` compares to break-even —
and the outcome is whether that side cleared the line. Brier score is the headline: lower is
better, and it rewards being right AND being honest about how right.

THE TWO WINDOWS ARE SCORED ON AN IDENTICAL POPULATION, which is the whole validity of this
harness. Requiring only ten venue games for the short window would hand it thousands of
extra rows from sides with thin histories — different teams, different leagues, different
difficulty — and the comparison would be measuring the population rather than the window.
So a row counts only when BOTH sides have twenty venue games on file, and then both windows
score that same row.

CONTROLS. RANDOM is a coin flip per row and must come out at the base rate with a Brier
near 0.25. SHUFFLE reuses the real predictions in a random order, so it keeps the exact
distribution of predicted values and destroys only their link to the outcome: if the real
windows cannot beat SHUFFLE, the record is not telling us anything and the window question
is moot.

WHAT WOULD COUNT. A Brier gap bigger than the gap between the two controls, in the same
direction at 5+, 6+ and 7+, over tens of thousands of rows. Anything smaller and the answer
is "it does not matter, keep the cheaper one" — which is a real answer and the one that
should stop this being re-litigated a fourth time.

Usage:  python measure_verified_window.py
"""
import asyncio
import os
import random
from collections import defaultdict, deque
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from motor.motor_asyncio import AsyncIOMotorClient  # noqa: E402

#: The two windows, in VENUE games. `real_matches` is 20 games across both venues and
#: `history_matches` is 40, so the venue split each one supports is half of that — which is
#: the number verified.py is really working with and therefore the number to compare.
SHORT, LONG = 10, 20

#: The lines the card is actually asked about. 4+ is priced too short to matter and 8+ is
#: thin enough that neither window has much to say.
LINES = (5, 6, 7)

#: Buckets for the calibration table, as fractions.
BANDS = ((0.0, 0.3), (0.3, 0.45), (0.45, 0.55), (0.55, 0.65), (0.65, 0.75), (0.75, 1.01))


def rate(rows, line, key):
    """How often these games reached `line` on `key`. Rows are oldest-first."""
    if not rows:
        return None
    return sum(1 for r in rows if r[key] >= line) / len(rows)


def band_of(p):
    for lo, hi in BANDS:
        if lo <= p < hi:
            return f"{int(lo * 100)}-{int(hi * 100)}%"
    return "?"


class Score:
    """Brier, mean error and a calibration table for one predictor at one line."""

    def __init__(self):
        self.n = 0
        self.brier = 0.0
        self.abs_err = 0.0
        self.hits = 0
        self.pred_sum = 0.0
        self.bands = defaultdict(lambda: [0, 0, 0.0])   # n, hits, predicted total

    def add(self, pred, actual):
        self.n += 1
        self.brier += (pred - actual) ** 2
        self.abs_err += abs(pred - actual)
        self.hits += actual
        self.pred_sum += pred
        b = self.bands[band_of(pred)]
        b[0] += 1
        b[1] += actual
        b[2] += pred

    @property
    def mean_brier(self):
        return self.brier / self.n if self.n else float("nan")

    @property
    def actual_rate(self):
        return self.hits / self.n if self.n else float("nan")

    @property
    def mean_pred(self):
        return self.pred_sum / self.n if self.n else float("nan")


async def run():
    db = AsyncIOMotorClient(os.environ["MONGO_URL"])[os.environ["DB_NAME"]]
    matches = await db.fixture_stats.find({}, {"_id": 0}).to_list(80000)
    matches = [m for m in matches
               if m.get("home_corners") is not None and m.get("away_corners") is not None
               and m.get("home_id") and m.get("away_id") and m.get("date")]
    matches.sort(key=lambda m: m["date"])
    print(f"played matches on file = {len(matches):,}")

    # VENUE-SPLIT HISTORIES, which is the whole shape of the thing being measured: a team's
    # home corner record and its away one are different quantities, and verified.py, the
    # board and the ladder all split them already.
    hist = defaultdict(lambda: deque(maxlen=LONG))

    rng = random.Random(20261201)
    scores = {(w, L): Score() for w in ("short", "long", "random", "shuffle")
              for L in LINES}
    # SHUFFLE needs the real predictions kept aside and re-dealt, so it is filled in a
    # second pass once every prediction exists.
    deferred = {L: [] for L in LINES}
    scored = thin = 0

    for m in matches:
        h, a = m["home_id"], m["away_id"]
        for side, us, them in (("home", h, "away"), ("away", a, "home")):
            them_id = a if side == "home" else h
            mine = list(hist[(us, side)])
            # The OPPONENT's record is read at THEIR venue, which is the other one.
            theirs = list(hist[(them_id, them)])
            if len(mine) < LONG or len(theirs) < LONG:
                thin += 1
                continue
            actual_corners = m[f"{side}_corners"]
            scored += 1
            for L in LINES:
                actual = 1 if actual_corners >= L else 0
                for name, w in (("short", SHORT), ("long", LONG)):
                    own = rate(mine[-w:], L, "for")
                    opp = rate(theirs[-w:], L, "against")
                    # THE WEAKER END IS THE PREDICTION, because that is the number
                    # verified.check() compares to break-even. Scoring the attacking side
                    # alone would measure a check this card does not make.
                    pred = min(own, opp)
                    scores[(name, L)].add(pred, actual)
                    if name == "short":
                        deferred[L].append([pred, actual])
                scores[("random", L)].add(rng.random(), actual)

        hist[(h, "home")].append({"for": m["home_corners"], "against": m["away_corners"]})
        hist[(a, "away")].append({"for": m["away_corners"], "against": m["home_corners"]})

    print(f"team-matches scored = {scored:,}   "
          f"(skipped {thin:,} without {LONG} venue games on file for both sides)")
    if not scored:
        print("\nNothing to measure.")
        return

    # SHUFFLE: the same predictions, re-dealt against the same outcomes.
    for L in LINES:
        preds = [p for p, _ in deferred[L]]
        rng.shuffle(preds)
        for p, (_, actual) in zip(preds, deferred[L]):
            scores[("shuffle", L)].add(p, actual)

    print(f"\n{'':10}" + "".join(f"{f'{L}+ corners':>26}" for L in LINES))
    print(f"{'window':10}" + "".join(f"{'brier':>9}{'mean err':>9}{'said':>8}"
                                     for _ in LINES))
    for name in ("short", "long", "random", "shuffle"):
        label = {"short": f"last {SHORT}", "long": f"last {LONG}"}.get(name, name.upper())
        cells = []
        for L in LINES:
            s = scores[(name, L)]
            cells.append(f"{s.mean_brier:>9.4f}{s.abs_err / s.n:>9.3f}"
                         f"{s.mean_pred * 100:>7.1f}%")
        print(f"{label:10}" + "".join(cells))

    print(f"\n{'actual':10}"
          + "".join(f"{scores[('short', L)].actual_rate * 100:>25.1f}%" for L in LINES))

    # THE GAP, SAID OUT LOUD, because reading four decimal places off two rows and
    # subtracting them in your head is how this gets mis-remembered.
    print("\nBRIER GAP (long minus short). NEGATIVE means the LONG window is better.")
    for L in LINES:
        d = scores[("long", L)].mean_brier - scores[("short", L)].mean_brier
        control = (scores[("shuffle", L)].mean_brier
                   - min(scores[("short", L)].mean_brier, scores[("long", L)].mean_brier))
        print(f"  {L}+  {d:+.4f}      "
              f"(for scale, the better window beats SHUFFLE by {control:.4f})")

    # CALIBRATION, which is the half a Brier score hides: two windows can score the same and
    # be wrong in opposite directions, and only one of those is fixable by moving a bar.
    for L in LINES:
        print(f"\n{L}+ — what the window SAID against what happened")
        print(f"{'':12}{f'last {SHORT}':>29}{f'last {LONG}':>29}")
        print(f"{'band':12}" + "".join(f"{'n':>10}{'said':>10}{'got':>9}"
                                       for _ in ("short", "long")))
        for lo, hi in BANDS:
            key = f"{int(lo * 100)}-{int(hi * 100)}%"
            cells = []
            for name in ("short", "long"):
                b = scores[(name, L)].bands.get(key)
                if not b or not b[0]:
                    cells.append(f"{'-':>10}{'-':>10}{'-':>9}")
                else:
                    cells.append(f"{b[0]:>10,}{b[2] / b[0] * 100:>9.1f}%"
                                 f"{b[1] / b[0] * 100:>8.1f}%")
            print(f"{key:12}" + "".join(cells))

    print("\nHOW TO READ IT. 'said' is the window's own number, 'got' is what actually "
          "happened in those games. A window whose 'got' sits BELOW its 'said' in the high "
          "bands is overrating the spots the card leads with, which is exactly the failure "
          "verified.py exists to catch — and the band that matters is the one the card's "
          "passes come from, not the average over all of them.")
    print("\nCORNERS ARE FULL-MATCH ONLY. Neither window knows anything about halves.")


if __name__ == "__main__":
    asyncio.run(run())
