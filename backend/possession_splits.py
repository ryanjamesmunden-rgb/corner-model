"""How a side plays against good opposition versus bad, out of the data already on file.

THE QUESTION THIS ANSWERS, AND WHY THE CORNER AVERAGE COULD NOT. Two sides can win 6.0
corners a game and be opposite kinds of team. One dominates the ball, camps in the
opposition half and wins corners by attacking. The other defends deep, concedes the ball
all afternoon and wins corners on the counter. The fixture page showed both as "6.0" and
there was no column that told them apart.

It matters for a bet because the two react differently to a good opponent. The side that
wins corners by dominating stops dominating against a better team, and its corner count
goes with it. The side that counters gets MORE of what it wants when the opponent comes
out — a deep block against a side that attacks is the situation that produces its
corners. So "strong corner team" is not one thing, and which one it is changes whether a
run of 5+ survives a step up in class.

POSSESSION IS THE COLUMN THAT SEPARATES THEM, and it was in the statistics block all
along — see the note on STAT_TYPES in sync_real.py for why it costs nothing.

WHAT IT IS NOT. Nothing here enters lambda, the fair price or an EV. measure_features.py
is where a feature earns a place in the projection and possession has not been through it,
so no caller may sort a board on these numbers. They are read beside the price, like
game_state, and the panel says so in words.

STRENGTH IS PPG OVER THE GAMES ON FILE, NOT THE LEAGUE TABLE. The app does not store a
table, but every match sample carries goals_for and goals_against, and that is a result —
so points per game is derivable from what is already there without an API call. Two
honest limits come with it, and callers must surface both:

  * real_matches is capped at the last 20 per side (sync_real), so this is recent form
    standing in for class. A side that started badly and is now excellent reads as middling.
  * Points come from the 90-minute score. A cup tie settled on penalties counts as a draw
    here, which is what it was after 90 minutes and not what the competition recorded.

BANDS ARE RANKED WITHIN A LEAGUE, not against an absolute PPG. 1.7 points a game is a
title race in one division and mid-table in another, and the question is always "how did
this side do against the better teams IT plays", so the comparison set is its own league.
Terciles, because thirds are what "top third of the table" already means to a reader and
a quantile needs no tuning constant.

Pure functions. No database, no HTTP, no clock — so every rule here is testable directly.
"""
from typing import Dict, List, Optional

#: Fewest games in a bucket before its average is reported at all. A possession average
#: over three matches moves four points on one game, and a panel that prints it next to a
#: twelve-game average invites the reader to compare them as equals. Deliberately lower
#: than the corner side's floors: possession is far less dispersed than a corner count —
#: a team's match share sits in a 10-15 point band where corners swing 0 to 14 — so fewer
#: games pin the mean down. It is still a floor, not a blessing: `games` rides with every
#: average so the caller can show the denominator.
MIN_BUCKET_GAMES = 4

#: Fewest games before a team's own PPG is trusted enough to band it. Below this the side
#: is left unrated rather than guessed at, and its matches fall out of both buckets.
MIN_PPG_GAMES = 5

#: Fewest teams in a league before terciles mean anything. Under this, ranking three sides
#: into thirds produces one team per band and a "top third" that is a single opponent.
MIN_LEAGUE_TEAMS = 6

STRONG, MIDDLE, WEAK = "strong", "middle", "weak"


def name_key(name) -> str:
    """The join key for an opponent.

    real_matches stores the opponent's NAME and not its id (sync_real writes `aname`), so
    looking up who the opponent actually was means matching on text. Case and surrounding
    space are normalised, which is the same rule the H2H lookup in server.py already uses.
    Nothing further is attempted: no accent folding, no "FC" stripping. A near-miss must
    fail to match and leave the match unrated, because the alternative is quietly
    attributing one club's record to another.
    """
    return str(name or "").strip().lower()


def _num(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    return float(v) if isinstance(v, (int, float)) else None


def team_ppg(matches: List[dict]) -> tuple:
    """(points per game, games counted) from the 90-minute scores on file.

    Only matches carrying both goal figures count. A match missing either is dropped
    rather than read as a goalless draw, which would hand out a point that was never won.
    """
    pts, n = 0, 0
    for m in matches or []:
        gf, ga = _num((m or {}).get("goals_for")), _num((m or {}).get("goals_against"))
        if gf is None or ga is None:
            continue
        n += 1
        pts += 3 if gf > ga else 1 if gf == ga else 0
    return (pts / n, n) if n else (None, 0)


def strength_index(teams: List[dict]) -> Dict[str, dict]:
    """{name_key: {ppg, games, league_id, rank, of, band}} for every team that has enough
    games on file, banded into terciles against the other sides in its own league.

    Teams below MIN_PPG_GAMES, and whole leagues below MIN_LEAGUE_TEAMS, are left out
    entirely — absent from the index means "unrated", which callers treat as neither
    strong nor weak rather than as middling.

    A duplicate name within one league keeps the record with more games, so a stale or
    half-synced second entry cannot displace the real one.
    """
    rows: Dict[str, dict] = {}
    for t in teams or []:
        key = name_key((t or {}).get("name"))
        if not key:
            continue
        ppg, n = team_ppg((t or {}).get("real_matches") or [])
        if ppg is None or n < MIN_PPG_GAMES:
            continue
        row = {"ppg": round(ppg, 3), "games": n,
               "league_id": (t or {}).get("league_id"), "team_id": (t or {}).get("team_id")}
        prev = rows.get(key)
        if prev is None or n > prev["games"]:
            rows[key] = row

    by_league: Dict[Optional[str], List[str]] = {}
    for key, row in rows.items():
        by_league.setdefault(row["league_id"], []).append(key)

    out: Dict[str, dict] = {}
    for lid, keys in by_league.items():
        if len(keys) < MIN_LEAGUE_TEAMS:
            continue
        # Strongest first. The name breaks ties so the ranking is stable run to run
        # rather than depending on the order the teams came back from the database.
        keys.sort(key=lambda k: (-rows[k]["ppg"], k))
        of = len(keys)
        cut = of / 3.0
        for i, key in enumerate(keys):
            band = STRONG if i < cut else WEAK if i >= of - cut else MIDDLE
            out[key] = {**rows[key], "rank": i + 1, "of": of, "band": band}
    return out


def _avg(pool: List[dict], key: str) -> Optional[float]:
    vals = [_num(m.get(key)) for m in pool]
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 1) if vals else None


def _bucket(pool: List[dict]) -> dict:
    """The numbers reported for one band of opposition.

    `games` is how many matches fell in the band; `covered` is how many of those actually
    carried a possession figure. They differ whenever the provider's coverage is patchy,
    and a bucket of twelve games with possession on three is not a twelve-game average —
    so both travel, and `possession` is withheld unless the covered count clears the floor.
    """
    covered = [m for m in pool if _num(m.get("possession_for")) is not None]
    enough = len(covered) >= MIN_BUCKET_GAMES
    return {
        "games": len(pool),
        "covered": len(covered),
        "possession": _avg(covered, "possession_for") if enough else None,
        "corners_for": _avg(pool, "corners_for"),
        "corners_against": _avg(pool, "corners_against"),
        "goals_for": _avg(pool, "goals_for"),
        "goals_against": _avg(pool, "goals_against"),
        "enough": enough,
    }


def possession_splits(matches: List[dict], strength: Dict[str, dict],
                      split: str = "overall") -> dict:
    """A side's possession and corners against strong, middle and weak opposition.

    `split` narrows to one venue ("home"/"away") because a side's share of the ball at
    home and away are different quantities, and every other number on the fixture page is
    venue-split already — a panel pooling both would disagree with the chart beside it
    about which games it means.

    Matches whose opponent is not in `strength` land in `unrated` and are counted but
    never averaged, so a thin index shows up as a large unrated count instead of silently
    shrinking the two buckets that matter.
    """
    pool = list(matches or [])
    if split == "home":
        pool = [m for m in pool if (m or {}).get("home")]
    elif split == "away":
        pool = [m for m in pool if not (m or {}).get("home")]

    bands: Dict[str, List[dict]] = {STRONG: [], MIDDLE: [], WEAK: []}
    unrated = 0
    for m in pool:
        entry = strength.get(name_key((m or {}).get("opponent")))
        if not entry:
            unrated += 1
            continue
        bands[entry["band"]].append(m)

    out = {"split": split, "games": len(pool), "unrated": unrated,
           **{b: _bucket(bands[b]) for b in (STRONG, MIDDLE, WEAK)}}
    out["delta"] = _delta(out[STRONG], out[WEAK])
    out["shape"] = shape_label(out["delta"])
    return out


def _delta(strong: dict, weak: dict) -> Optional[float]:
    """Possession against strong opposition minus against weak, in percentage points.

    Negative for every normal side — everybody has less of the ball against better teams —
    so the number that carries information is HOW negative, read against the -14 and -24
    cuts below. None unless both buckets cleared the floor, because a difference between
    an average and a missing average is not a difference.
    """
    a, b = strong.get("possession"), weak.get("possession")
    if a is None or b is None:
        return None
    return round(a - b, 1)


#: WHERE THESE TWO NUMBERS COME FROM, SAID PLAINLY: they are round numbers chosen to split
#: a continuum into three readable labels, not a measured threshold. A league-wide
#: distribution of this delta has not been computed, so a side sitting at -17 is near a
#: boundary and not meaningfully different from one at -15. The labels are a reading aid
#: for a human looking at the panel; nothing branches on them and no board is sorted by
#: them. If they are ever to mean more than that, the measurement comes first.
HOLDS_UP_AT, COLLAPSES_AT = -14.0, -24.0


def shape_label(delta: Optional[float]) -> str:
    """What kind of side the possession split says this is."""
    if delta is None:
        return "unknown"
    if delta >= HOLDS_UP_AT:
        return "holds_the_ball"      # keeps its share against better teams
    if delta <= COLLAPSES_AT:
        return "cedes_the_ball"      # hands the ball over as soon as the class rises
    return "normal"
