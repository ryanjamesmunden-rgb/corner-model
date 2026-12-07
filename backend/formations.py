"""Formations: what shape a side lines up in, and what its corner count does in each.

WHY THE OBVIOUS VERSION OF THIS FEATURE IS NOT THE ONE BUILT. The obvious version shows
the formation for the fixture you are looking at. The provider will not give you that:
/fixtures/lineups returns nothing for a match until roughly twenty to forty minutes before
kick-off, which is after the corner markets have moved and long after anybody researching
a bet has stopped looking. Asking for it earlier spends one call per fixture to be told
nothing, which is the most expensive possible way to learn a fixture has not started.

So this does the version the data supports: the side's RECORD. Every fixture already
played carries a real lineup, so a backfill over stored fixtures produces "West Ham have
started 4-2-3-1 in nine of their last ten", and — because corners are already stored
against the same fixtures — "they averaged 7.2 corners in that shape and 4.1 in a back
three". For an upcoming fixture that is an expectation drawn from history, labelled as
one, rather than a lineup nobody has published yet.

WHAT A FORMATION SPLIT IS WORTH, STATED BEFORE ANYONE QUOTES ONE. Nothing here has been
measured against corner outcomes — measure_features.py is where a feature earns a place in
lambda and this has not been through it. Worse than unmeasured, it is the kind of split
that manufactures findings: a side plays four or five different shapes in a season, so
cutting twenty games by formation leaves buckets of three and four games, and the gap
between the best and worst bucket will look large in EVERY team's panel whether or not
formation does anything. MIN_SHAPE_GAMES and the `thin` flag exist for that reason, and
the panel prints the denominator next to every average.

CONFOUNDED BY CONSTRUCTION, TOO, and this is the part a reader has to be told rather than
left to work out. A manager picks a back three for the away game at the league leaders and
a front-loaded shape at home to the bottom club. So "fewer corners in a 5-3-2" is mostly
"played the better teams, away" wearing a formation's name. The split is a prompt to go
and look, never a reason on its own.

Pure functions. No database, no HTTP.
"""
import re
from typing import Dict, List, Optional

#: Fewest games in a shape before its corner average is reported. Four is low, and it is
#: low because the alternative is reporting nothing for most teams: a side that changes
#: shape three times in a season has no bucket that clears ten. The number travels with
#: the average and anything under MIN_TRUST_GAMES is flagged `thin` so the panel can
#: render it differently rather than printing it as a fact.
MIN_SHAPE_GAMES = 4

#: Above this a bucket is worth reading without a warning. Still not "enough" in any
#: measured sense — see the module note.
MIN_TRUST_GAMES = 8

#: Most-used shapes reported. Beyond three the tail is single games and a reader comparing
#: a 1-game bucket to a 9-game one is being invited to make exactly the error this file
#: spends its header warning about.
TOP_SHAPES = 3

_SHAPE = re.compile(r"^\d(?:-\d){1,4}$")


def normalise(raw) -> Optional[str]:
    """The provider's formation string, or None if it is not one.

    ACCEPTS ONLY DIGITS AND HYPHENS, and the strictness is deliberate: this string is
    printed as a fact about how a team set up, and the feed carries empty strings, nulls
    and the occasional free-text note. Anything that is not a shape becomes "we don't
    know", which the callers already handle, rather than a label nobody can interpret.

    The goalkeeper is dropped where the provider includes one ("1-4-4-2"), so a shape is
    always written the way it is said out loud.
    """
    s = str(raw or "").strip()
    if not s:
        return None
    s = re.sub(r"\s+", "", s).replace("–", "-").replace("—", "-")
    if not _SHAPE.match(s):
        return None
    parts = s.split("-")
    if len(parts) > 2 and parts[0] == "1":
        parts = parts[1:]
    if sum(int(p) for p in parts) != 10:
        # An outfield ten is what every real formation adds up to. Anything else is a
        # mis-parse, and printing "4-4-3" beside a corner average would discredit the
        # numbers next to it.
        return None
    return "-".join(parts)


def from_lineups(response, home_id, away_id) -> Dict[str, Optional[str]]:
    """{'home': shape, 'away': shape} out of a /fixtures/lineups response.

    Matched on team id rather than on position in the list: the provider's order is not
    documented as home-first, and silently transposing two formations would be invisible
    in every downstream number.
    """
    out = {"home": None, "away": None}
    for entry in (response or []):
        tid = ((entry or {}).get("team") or {}).get("id")
        shape = normalise((entry or {}).get("formation"))
        if tid == home_id:
            out["home"] = shape
        elif tid == away_id:
            out["away"] = shape
    return out


def usage(games: List[dict], top: int = TOP_SHAPES) -> List[dict]:
    """The shapes a side has used, commonest first, with corners in each.

    `games` are {'formation': str|None, 'corners_for': int|None, 'corners_against': ...,
    'date': str, 'home': bool} — one per match, newest last.
    """
    buckets: Dict[str, List[dict]] = {}
    for g in games or []:
        shape = normalise((g or {}).get("formation"))
        if shape:
            buckets.setdefault(shape, []).append(g)

    rows = []
    for shape, pool in buckets.items():
        cf = [g["corners_for"] for g in pool
              if isinstance(g.get("corners_for"), (int, float))
              and not isinstance(g.get("corners_for"), bool)]
        ca = [g["corners_against"] for g in pool
              if isinstance(g.get("corners_against"), (int, float))
              and not isinstance(g.get("corners_against"), bool)]
        enough = len(cf) >= MIN_SHAPE_GAMES
        rows.append({
            "formation": shape,
            "games": len(pool),
            "corners_for": round(sum(cf) / len(cf), 2) if enough else None,
            "corners_against": round(sum(ca) / len(ca), 2) if len(ca) >= MIN_SHAPE_GAMES else None,
            "covered": len(cf),
            "thin": len(cf) < MIN_TRUST_GAMES,
            "last": max((str(g.get("date") or "") for g in pool), default=None),
        })
    # Commonest first; the shape used most recently breaks a tie, because between two
    # shapes used five times each the current one is the one to expect.
    rows.sort(key=lambda r: (-r["games"], str(r["last"] or "")), reverse=False)
    rows.sort(key=lambda r: -r["games"])
    return rows[:max(1, top)]


def expected(games: List[dict], recent: int = 6) -> Optional[dict]:
    """The shape to expect: the one used most over the last `recent` games with a lineup.

    LAST FEW, NOT THE SEASON, because a side that changed manager in October has a season
    record describing a team that no longer exists — the same reason the fixture page's
    form windows are short. Returns the count it is based on so the caller can say "four
    of their last six" rather than asserting a formation.
    """
    pool = [g for g in (games or []) if normalise((g or {}).get("formation"))]
    if not pool:
        return None
    pool = sorted(pool, key=lambda g: str(g.get("date") or ""))[-max(1, recent):]
    counts: Dict[str, int] = {}
    for g in pool:
        shape = normalise(g["formation"])
        counts[shape] = counts.get(shape, 0) + 1
    shape, n = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
    return {"formation": shape, "games": n, "of": len(pool),
            "settled": n >= max(2, (len(pool) + 1) // 2)}


def coverage(games: List[dict]) -> dict:
    """How much of this side's record actually carries a formation.

    The first thing to check before reading a split: a backfill that has reached four of
    twenty games produces buckets that look like findings and are not.
    """
    total = len(games or [])
    known = sum(1 for g in (games or []) if normalise((g or {}).get("formation")))
    return {"games": total, "known": known,
            "pct": round(known / total * 100, 1) if total else 0.0}
