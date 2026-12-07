"""FIND SIMILAR GAMES: what happened the last hundred times a matchup looked like this one.

THE JOB THIS DOES BY HAND TODAY. Picking a corner bet here means reading a fixture page
and asking "is this the same situation as the one that worked last week" — a side that
wins a lot of corners, against a side that gives a lot away, in a game the first side
probably will not score many in. That reading is done by eye, over the handful of games
somebody happens to remember, and it is the slowest part of finding a bet.

So this asks the database instead. Describe the matchup as four or five numbers, find
every historical match-side whose numbers looked like that BEFORE it kicked off, and
report what those games actually produced at each corner rung.

WHAT COMES BACK IS A SECOND OPINION, NOT THE MODEL. The negative binomial on the rest of
the site answers "what should this side's corner count do, given a projected lambda". This
answers a different question — "when the setup looked like this, what did happen" — with
no distributional assumption at all. The two disagreeing is informative. Neither overrides
the other, and nothing here writes a fair price or an EV. A caller that wants to bet on
these numbers compares them to a price itself and owns that decision.

────────────────────────────────────────────────────────────────────────────────────────
THE ONE THING THAT WOULD MAKE THIS LIE, AND WHAT IS DONE ABOUT IT

Leakage. A historical match's features must be computed from games played BEFORE it. The
tempting shortcut is to use each team's season averages — they are already on the team
document, and a season average is one line of code instead of thirty. It would also be
wrong in the exact direction that makes this look good: the match's own corner count is
inside its own season average, so a high-corner game would be matched partly on the fact
that it was a high-corner game, and every hit rate would come back inflated. The number
would be unfalsifiable and useless.

So every feature here is built from a PRIOR SLICE — the subject's games before that date,
and the opponent's games before that date — and a row with too few prior games on either
side is dropped rather than filled in with a season figure. That is the reason this module
takes date-sorted match lists rather than the averages the rest of the site passes around,
and the reason `build_corpus` is the long function in the file.

────────────────────────────────────────────────────────────────────────────────────────
OTHER CHOICES, STATED SO THEY CAN BE ARGUED WITH

VENUE IS A HARD FILTER, NOT A FEATURE. An away side's corner count is systematically lower
than a home side's, and letting the distance metric trade a venue mismatch against a close
corner rate would quietly mix the two populations. A home-subject row is only ever compared
to home-subject rows.

FEATURES ARE RATIOS TO THE LEAGUE AVERAGE where the quantity scales with the league.
"6.2 corners a game" means different things in two divisions; "1.25 times what a side in
this league averages" travels. Goal rates are kept absolute: they vary far less between
leagues than corner counts do, and dividing them by a league average mostly adds noise.

FIVE FEATURES, AND NOT FIFTEEN. Every feature added to a nearest-neighbour search dilutes
the ones that matter — with enough of them every row is equidistant and the "closest"
hundred are an arbitrary hundred. These five are the ones the question is actually about:
how many corners the subject wins, how many its opponent gives up, how much each side
scores, and how much the opponent attacks back.

EQUAL WEIGHTS, AFTER STANDARDISING. Each feature is divided by its own spread across the
corpus, so a feature that happens to be measured in bigger units does not dominate. No
feature is weighted above another, because nothing has measured which of them predicts a
corner count best, and inventing a weighting would be the kind of unbacktested confidence
this codebase keeps out of its boards.

Pure functions. No database, no HTTP, no clock.
"""
import math
from typing import Dict, List, Optional, Sequence, Tuple

from calibration import TEAM_LINES, wilson

#: The matchup, as the numbers the search runs on. Order is fixed: vectors are tuples and
#: every function here indexes them positionally.
FEATURES = (
    "corners_for_ratio",      # subject's own corners, over the league's per-team average
    "opp_conceded_ratio",     # what the opponent gives away, same yardstick
    "goals_for",              # subject's goals a game — "strong at corners, shy at goals"
    "opp_goals_against",      # what the opponent ships
    "opp_corners_for_ratio",  # how much the opponent attacks back: is this an open game
)

#: Prior games the SUBJECT needs at the venue before its rates are used. Six, matching
#: matchSim.MIN_GOAL_GAMES and for the same reason: goals are rare enough that a five-game
#: mean moves a third of a goal on one result, and two of these five features are goals.
MIN_SUBJECT_PRIOR = 6

#: Prior games the OPPONENT needs. Lower than the subject's on purpose. The opponent
#: contributes "what it concedes", a denser quantity than goals scored, and requiring six
#: at the opposite venue too would throw away most of the first half of every season.
MIN_OPPONENT_PRIOR = 5

#: Neighbours returned unless the caller asks for fewer. Chosen for the width of the
#: interval it produces rather than by measurement: at 80 rows a 70% hit rate carries a
#: 95% interval of roughly ±10 points, which is wide enough to be honest and tight enough
#: to be worth reading. Fewer rows and the interval swallows the signal; more and the
#: neighbours stop resembling the target.
DEFAULT_K = 80

#: Furthest a row may be and still count as similar, in standardised units — a row at 2.0
#: differs by about 0.9 of a standard deviation on each of the five features.
#:
#: THIS IS A CHOSEN NUMBER, NOT A MEASURED ONE, and it is the weakest constant in the
#: file. It exists so that a fixture with no real analogues reports that instead of
#: silently returning the eighty least-unlike rows in the database, which is what an
#: uncapped k-nearest search does and is the classic way this kind of tool misleads.
#: `distances` travels with every result so a caller can see whether it is near the cap.
MAX_DISTANCE = 2.0

#: Corner rungs reported, as "N or more". Taken from calibration rather than redeclared so
#: this cannot drift from the lines the rest of the site prices.
LINES = TEAM_LINES


def _num(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    return float(v) if isinstance(v, (int, float)) else None


def _mean(vals: Sequence[float]) -> Optional[float]:
    vals = [v for v in (_num(x) for x in vals) if v is not None]
    return sum(vals) / len(vals) if vals else None


def prior_slice(matches: List[dict], before: str, home: Optional[bool]) -> List[dict]:
    """A side's games before a date, optionally at one venue.

    STRICTLY BEFORE, and string-compared because every date on file is a stored ISO
    string. A same-day comparison would admit the match itself whenever a side plays
    twice in a day — rare, and exactly the sort of rare thing that makes a hit rate
    inexplicably good.
    """
    cut = str(before or "")
    out = []
    for m in matches or []:
        d = str((m or {}).get("date") or "")
        if not d or d >= cut:
            continue
        if home is not None and bool((m or {}).get("home")) != home:
            continue
        out.append(m)
    return out


def rates(pool: List[dict]) -> Optional[dict]:
    """Mean corners for/against and goals for/against over a pool, or None if it is empty.

    Every key must be present: a pool whose corner figures are there but whose goals are
    missing cannot fill three features out of five, and a half-built vector compared
    against full ones is a silent distance error rather than a visible gap.
    """
    if not pool:
        return None
    cf = _mean([m.get("corners_for") for m in pool])
    ca = _mean([m.get("corners_against") for m in pool])
    gf = _mean([m.get("goals_for") for m in pool])
    ga = _mean([m.get("goals_against") for m in pool])
    if None in (cf, ca, gf, ga):
        return None
    return {"n": len(pool), "corners_for": cf, "corners_against": ca,
            "goals_for": gf, "goals_against": ga}


def vector(subject: dict, opponent: dict, lg_avg: float) -> Optional[Tuple[float, ...]]:
    """The five features, from the subject's and opponent's PRIOR rates.

    `lg_avg` is corners per team per game in the league the subject plays in — the same
    yardstick the fixture page measures every trait against. A missing or zero average
    makes three of the five features undefined, so the row is refused rather than divided
    by a fallback: a ratio against a made-up denominator is not a smaller signal, it is a
    different quantity wearing the same name.
    """
    if not subject or not opponent:
        return None
    avg = _num(lg_avg)
    if not avg or avg <= 0:
        return None
    return (
        subject["corners_for"] / avg,
        opponent["corners_against"] / avg,
        subject["goals_for"],
        opponent["goals_against"],
        opponent["corners_for"] / avg,
    )


#: The four quantities a prior slice is averaged over, in the order `rates` reports them.
_RATE_KEYS = ("corners_for", "corners_against", "goals_for", "goals_against")


class _Venue:
    """One side's games at one venue, date-sorted, with running sums.

    WHY THIS EXISTS AND WHAT IT IS NOT ALLOWED TO CHANGE. `prior_slice` + `rates` are the
    readable definition of a prior slice and stay the reference implementation — every
    rule about leakage is stated there. But build_corpus calls them once per match-side
    for both teams, and each call walks the whole list: teams x matches x matches work.

    WHAT THAT ACTUALLY COSTS, MEASURED RATHER THAN ASSERTED, because the first version of
    this comment claimed "tens of seconds" and the benchmark did not support it. At the
    shape this database is really in — real_matches keeps the last 20 per side — 3000
    teams build in 0.21s here against 0.44s for the slow path, so roughly 2x and about
    two seconds on a tenth of a CPU. Both are survivable. The compute was never the
    frightening part; the read of every team document is, which is why _similar_corpus
    projects to seven fields.

    So this is kept for the margin rather than because it rescued the feature: the
    quadratic term is in matches-per-side, and the day real_matches keeps 50 instead of
    20 the slow path grows with the square while this one does not.

    The result must be IDENTICAL to the slow path, not merely close, and a test asserts
    that over randomised records — including records with holes and duplicate dates —
    rather than trusting this comment.

    PER-KEY COUNTS, because `rates` averages each quantity over the games that carry it
    and refuses the slice if any of the four has nothing — so a single shared denominator
    would quietly change the answer on a record with patchy goal data.
    """

    __slots__ = ("dates", "sums", "counts", "n")

    def __init__(self, matches: List[dict], home: bool):
        rows = sorted(
            [m for m in matches if m.get("date") and bool(m.get("home")) == home],
            key=lambda m: str(m["date"]))
        self.dates = [str(m["date"]) for m in rows]
        self.n = len(rows)
        self.sums = {k: [0.0] * (self.n + 1) for k in _RATE_KEYS}
        self.counts = {k: [0] * (self.n + 1) for k in _RATE_KEYS}
        for i, m in enumerate(rows):
            for k in _RATE_KEYS:
                v = _num(m.get(k))
                self.sums[k][i + 1] = self.sums[k][i] + (v or 0.0)
                self.counts[k][i + 1] = self.counts[k][i] + (1 if v is not None else 0)

    def before(self, date: str) -> int:
        """How many games fall strictly before `date` — the same cut prior_slice makes."""
        import bisect
        return bisect.bisect_left(self.dates, str(date))

    def rates_before(self, date: str):
        """(rates dict, games) for the prior slice, matching `rates` exactly."""
        i = self.before(date)
        if i == 0:
            return None, 0
        out = {"n": i}
        for k in _RATE_KEYS:
            c = self.counts[k][i]
            if not c:
                return None, i          # `rates` refuses a slice missing a quantity
            out[k] = self.sums[k][i] / c
        return out, i


def build_corpus(teams: List[dict], league_avgs: Dict[str, float]) -> List[dict]:
    """Every historical match-side that can be described without looking at its own result.

    One row per (team, match): a match contributes twice, once with each side as the
    subject, because "Sheffield United's corners" and "West Ham's corners" are two
    different bets on the same afternoon.

    `teams` are team documents carrying `real_matches`; `league_avgs` maps league_id to
    corners per team per game. A team in a league with no average is skipped — see
    `vector` for why no fallback is substituted.

    THE OPPONENT IS FOUND BY NAME, because that is what real_matches stores (sync_real
    writes the opponent's name, not its id). Normalised on case and space only, the same
    rule the H2H lookup uses. A name that does not resolve drops the row: attributing one
    club's defensive record to another would corrupt the feature silently, and a thinner
    corpus is the cheaper mistake.
    """
    by_name: Dict[str, dict] = {}
    for t in teams or []:
        key = str((t or {}).get("name") or "").strip().lower()
        if not key:
            continue
        prev = by_name.get(key)
        if prev is None or len(t.get("real_matches") or []) > len(prev.get("real_matches") or []):
            by_name[key] = t

    # Two running-sum views per side, built once and reused by every match-side that asks
    # about this team — including the ones where it is the OPPONENT, which is most of them.
    venue_cache: Dict[str, Dict[bool, _Venue]] = {}

    def venues(key: str, team: dict) -> Dict[bool, _Venue]:
        got = venue_cache.get(key)
        if got is None:
            ms = [m for m in ((team or {}).get("real_matches") or []) if (m or {}).get("date")]
            got = {True: _Venue(ms, True), False: _Venue(ms, False)}
            venue_cache[key] = got
        return got

    corpus: List[dict] = []
    for key, team in by_name.items():
        lid = (team or {}).get("league_id")
        lg_avg = league_avgs.get(lid)
        if not lg_avg:
            continue
        own = venues(key, team)
        for m in ((team or {}).get("real_matches") or []):
            if not (m or {}).get("date"):
                continue
            realised = _num(m.get("corners_for"))
            if realised is None:
                continue
            date, is_home = str(m.get("date")), bool(m.get("home"))
            opp_key = str(m.get("opponent") or "").strip().lower()
            opp = by_name.get(opp_key)
            if not opp:
                continue
            subj_rates, subj_n = own[is_home].rates_before(date)
            if subj_n < MIN_SUBJECT_PRIOR or subj_rates is None:
                continue
            # The opponent at the OPPOSITE venue: it was away if the subject was home.
            opp_rates, opp_n = venues(opp_key, opp)[not is_home].rates_before(date)
            if opp_n < MIN_OPPONENT_PRIOR or opp_rates is None:
                continue
            vec = vector(subj_rates, opp_rates, lg_avg)
            if vec is None:
                continue
            corpus.append({
                "vector": vec, "corners": realised, "is_home": is_home,
                "date": date, "team": team.get("name"), "opponent": m.get("opponent"),
                "league_id": lid, "subject_prior": subj_n,
                "opponent_prior": opp_n,
                "goals_for": _num(m.get("goals_for")),
                "goals_against": _num(m.get("goals_against")),
            })
    return corpus


def spread(corpus: List[dict]) -> Tuple[float, ...]:
    """Each feature's standard deviation across the corpus, for standardising distances.

    A feature with no spread returns 0.0 and `distance` then ignores it: every row agrees
    on it, so it cannot separate them, and dividing by it would be a division by zero
    dressed as infinite importance.
    """
    out = []
    for i in range(len(FEATURES)):
        vals = [r["vector"][i] for r in corpus if r.get("vector")]
        if len(vals) < 2:
            out.append(0.0)
            continue
        mu = sum(vals) / len(vals)
        var = sum((v - mu) ** 2 for v in vals) / (len(vals) - 1)
        out.append(math.sqrt(var))
    return tuple(out)


def distance(a: Tuple[float, ...], b: Tuple[float, ...], sds: Tuple[float, ...]) -> float:
    """Standardised Euclidean distance, averaged over the features that have spread.

    AVERAGED RATHER THAN SUMMED so the number means the same thing whatever the feature
    count: with a sum, dropping a zero-spread feature would make every row look closer
    and MAX_DISTANCE would quietly change meaning.
    """
    total, used = 0.0, 0
    for i, sd in enumerate(sds):
        if sd <= 0:
            continue
        total += ((a[i] - b[i]) / sd) ** 2
        used += 1
    return math.sqrt(total / used) if used else 0.0


def nearest(target: Tuple[float, ...], corpus: List[dict], *, is_home: bool,
            k: int = DEFAULT_K, max_distance: float = MAX_DISTANCE,
            sds: Optional[Tuple[float, ...]] = None,
            exclude: Optional[set] = None) -> List[dict]:
    """The k most similar match-sides, nearest first, none further than max_distance.

    `is_home` is applied as a filter, not scored — see the module note on venue.

    `exclude` holds (team, date) pairs to leave out, which is how a fixture's own two
    sides keep their past meetings from being offered as evidence about themselves. It is
    the caller's job to pass it; nothing is excluded by default because the historical
    use (measuring the method) wants every row.
    """
    pool = [r for r in corpus if r.get("is_home") is is_home and r.get("vector")]
    if not pool:
        return []
    sds = sds if sds is not None else spread(pool)
    if exclude:
        pool = [r for r in pool if (r.get("team"), r.get("date")) not in exclude]
    scored = []
    for r in pool:
        d = distance(target, r["vector"], sds)
        if d <= max_distance:
            scored.append({**r, "distance": round(d, 4)})
    scored.sort(key=lambda r: (r["distance"], str(r.get("date") or ""), str(r.get("team") or "")))
    return scored[:max(1, k)]


def outcome_table(rows: List[dict], lines: Sequence[int] = LINES) -> List[dict]:
    """How often the neighbours cleared each rung, with an interval on every rate.

    THE INTERVAL IS NOT DECORATION. 55 of 80 is 68.8%, and the honest version of that
    number is "between 58 and 78". A reader comparing 68.8% to a price of 1.45 (69.0%
    implied) would otherwise conclude the bet is exactly fair, when the evidence does not
    distinguish a 58% shot from a 78% one. Wilson, for the reason calibration.py gives.
    """
    n = len(rows)
    out = []
    for line in lines:
        hits = sum(1 for r in rows if (_num(r.get("corners")) or 0) >= line)
        lo, hi = wilson(hits, n)
        out.append({
            "line": line, "label": f"{line}+", "hits": hits, "n": n,
            "pct": round(hits / n * 100, 1) if n else None,
            "lo": round(lo, 1), "hi": round(hi, 1),
            # The price at which the empirical rate is break-even. Offered as a yardstick
            # to hold a quoted price against, NOT as a fair price: it carries none of the
            # model's shrinkage and the interval above says how much it could move.
            "break_even": round(n / hits, 2) if hits else None,
        })
    return out


def summarise(rows: List[dict]) -> dict:
    """What the neighbour set is, so a reader can judge whether to trust the table.

    Every field here exists because without it the table could be read as stronger than
    it is: how many rows, how alike they actually were, and how far back they reach.
    """
    if not rows:
        return {"n": 0, "mean_corners": None, "distance": None, "span": None}
    ds = sorted(r["distance"] for r in rows)
    dates = sorted(str(r.get("date") or "") for r in rows if r.get("date"))
    return {
        "n": len(rows),
        "mean_corners": round(sum(r["corners"] for r in rows) / len(rows), 2),
        "distance": {"min": ds[0], "median": ds[len(ds) // 2], "max": ds[-1]},
        "span": {"first": dates[0], "last": dates[-1]} if dates else None,
        "leagues": len({r.get("league_id") for r in rows}),
    }
