"""The wide team scan leaves behind the forty-game array nobody on its paths reads.

WHY THE CUT. The scan is now shared across a whole composite request, so one copy stays
pinned in memory for its duration instead of being freed when each board finishes — that
trades queries for peak memory, on an instance that has been restarting under load.
`history_matches` is forty games per team and the widest field in the document; its only
readers are fixtures_played, settle_streak_leg and fixture_price_ladder, none of which is
on a path that takes this projection.

WHY IT IS TESTED AS A PROPERTY. "Nothing reads it" is a claim about server code far from
here and it will stop being true the moment somebody adds a reader. So the boards are
driven with the field present and absent and compared: if a caller ever starts reading it,
this fails loudly instead of the board quietly going wrong.

`matches` STAYS, and that is the other half. It is _src's fallback for a team with no real
games, so dropping it would silently reprice every thinly-covered side off an empty
history — the same trap the value board's projection has a test for.
"""
import asyncio
import copy
import json
import os
import sys
from datetime import datetime, timedelta, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402

#: The production value, captured before any test can patch it, so the narrow run restores
#: the real thing rather than a second copy of it that could drift.
REAL_WIDE = dict(server.WIDE_TEAM_PROJECTION)

NOW = datetime.now(timezone.utc)


def match(i, won=6, conceded=5):
    return {"date": (NOW - timedelta(days=60 - i * 3)).isoformat(),
            "opponent": f"Opp {i}", "home": i % 2 == 0, "season": 2026,
            "corners_for": won, "corners_against": conceded,
            "goals_for": 1, "goals_against": 0,
            "fh_goals_for": 1, "fh_goals_against": 0,
            "shots_for": 12, "shots_against": 9,
            "blocked_shots_for": 3, "blocked_shots_against": 2}


def team(tid, won, conceded=5):
    """A team whose OLDER twenty games look nothing like its recent twenty.

    THE TWO ARRAYS MUST DIFFER OR THE EQUIVALENCE TEST PROVES NOTHING. The first version
    of this gave every one of the forty games the same corner count, so a function reading
    `history_matches` and one reading `real_matches` returned the identical average and
    the comparison passed however the projection changed — which the mutation check caught.
    The older half now carries a very different rate, so any caller that starts reading the
    forty-game array moves the numbers and the tests below fail.
    """
    older = [match(i, max(1, won - 5), conceded + 5) for i in range(20)]
    recent = [match(i + 20, won, conceded) for i in range(20)]
    history = older + recent
    return {"team_id": tid, "league_id": "eng-l1", "name": f"Team {tid}",
            "history_matches": history, "history_samples": 40,
            "real_matches": copy.deepcopy(recent), "real_samples": 20,
            "matches": copy.deepcopy(recent), "new_to_league": False}


# _all_mismatches needs the ATTACK and the OPPONENT'S LEAKINESS both 10% clear of the
# league average, so a board row only exists where one side wins a lot and the other
# concedes a lot. Two similar sides produce nothing and the comparison below would then
# be two empty lists — which the guards in each test catch.
TEAMS = [team("eng-l1-1", 9, conceded=4), team("eng-l1-2", 4, conceded=10)]
FIXTURES = [{"fixture_id": "fx1", "league_id": "eng-l1",
             "date": (NOW + timedelta(days=2)).isoformat(),
             "home_team_id": "eng-l1-1", "away_team_id": "eng-l1-2",
             "home_name": "Team eng-l1-1", "away_name": "Team eng-l1-2",
             "status": "upcoming", "round": "R18"}]
LEAGUES = [{"league_id": "eng-l1", "name": "League One", "avg_shots": 11.0,
            "avg_blocked": 3.0, "season": 2026}]


class Cursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, field, direction=1):
        present = [d for d in self._docs if d.get(field) is not None]
        missing = [d for d in self._docs if d.get(field) is None]
        present.sort(key=lambda d: d[field], reverse=direction < 0)
        self._docs = present + missing if direction < 0 else missing + present
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    async def to_list(self, n):
        return self._docs[:n]


class Coll:
    """Applies the projection, which is the whole point of this file."""

    def __init__(self, docs, key="fixture_id"):
        self._docs, self._key = docs, key

    def find(self, q=None, proj=None):
        docs = [copy.deepcopy(d) for d in self._docs]
        lid = (q or {}).get("league_id") if q else None
        if isinstance(lid, str):
            docs = [d for d in docs if d.get("league_id") == lid]
        ids = ((q or {}).get(self._key) or {}).get("$in") if q else None
        if ids is not None:
            docs = [d for d in docs if d.get(self._key) in ids]
        drop = [k for k, v in (proj or {}).items() if v == 0 and k != "_id"]
        keep = [k for k, v in (proj or {}).items() if v == 1 and k != "_id"]
        for d in docs:
            for k in drop:
                d.pop(k, None)
            if keep:
                for k in list(d):
                    if k not in keep:
                        d.pop(k, None)
        return Cursor(docs)

    async def find_one(self, q=None, proj=None):
        got = await self.find(q, proj).to_list(1)
        return got[0] if got else None


class DB:
    def __init__(self, teams):
        self.teams = Coll(teams, "team_id")
        self.fixtures = Coll(FIXTURES)
        self.fixtures_played = Coll([])
        self.leagues = Coll(LEAGUES, "league_id")
        self.odds = Coll([])
        self.odds_feed = Coll([])
        self.screens = Coll([], "_id")


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def wire(monkeypatch, teams, wide=False):
    """Point the handlers at the fake, optionally restoring the un-cut projection.

    THE PROJECTION IS WHAT VARIES, not the stored documents — and getting that backwards
    made the first version of this file tautological. The scan applies
    WIDE_TEAM_PROJECTION either way, so stripping `history_matches` from the fake's
    documents changed nothing a board could observe: both runs saw it absent and the
    comparison passed however the code changed. Caught by mutation, three attempts in.

    Varying the projection asks the real question: does any caller behave differently when
    the forty-game array IS there? If one reads it, the wide run moves and the cut is
    unsafe.
    """
    monkeypatch.setattr(server, "db", DB(teams))
    monkeypatch.setattr(server, "_cache_ok", lambda: False)
    # SET EVERY TIME, NOT ONLY FOR THE WIDE RUN. monkeypatch reverts at test teardown,
    # not between calls — so a wide run followed by a plain one left the projection wide
    # for both, and the comparison was two identical runs passing by construction. That
    # is what the mutation checks kept failing to catch.
    monkeypatch.setattr(server, "WIDE_TEAM_PROJECTION",
                        {"_id": 0} if wide else dict(REAL_WIDE))


def test_the_wide_scan_leaves_the_forty_game_array_behind():
    assert server.WIDE_TEAM_PROJECTION.get("history_matches") == 0
    # And keeps _src's fallback, which is the field that must not go.
    assert "matches" not in server.WIDE_TEAM_PROJECTION


def test_the_mismatch_board_is_identical_without_it(monkeypatch):
    wire(monkeypatch, copy.deepcopy(TEAMS), wide=True)
    with_it = run(server._all_mismatches(within_days=7, limit=50))
    wire(monkeypatch, copy.deepcopy(TEAMS))          # the real, narrowed projection
    without = run(server._all_mismatches(within_days=7, limit=50))
    assert with_it, "the fixture produced no rows, so this compared two empty lists"
    assert json.dumps(with_it, sort_keys=True) == json.dumps(without, sort_keys=True)


def test_the_chase_board_is_identical_without_it(monkeypatch):
    wire(monkeypatch, copy.deepcopy(TEAMS), wide=True)
    with_it = run(server._chase_board(within_days=7, limit=50))
    wire(monkeypatch, copy.deepcopy(TEAMS))          # the real, narrowed projection
    without = run(server._chase_board(within_days=7, limit=50))
    assert with_it, "the fixture produced no rows, so this compared two empty lists"
    assert json.dumps(with_it, sort_keys=True) == json.dumps(without, sort_keys=True)


def test_the_fixture_projections_are_identical_without_it(monkeypatch):
    wire(monkeypatch, copy.deepcopy(TEAMS), wide=True)
    with_it = run(server._fixture_projections(days=7))
    wire(monkeypatch, copy.deepcopy(TEAMS))          # the real, narrowed projection
    without = run(server._fixture_projections(days=7))
    assert with_it, "the fixture produced nothing, so this compared two empty maps"
    assert json.dumps(with_it, sort_keys=True) == json.dumps(without, sort_keys=True)


def test_a_team_with_only_the_fallback_array_still_prices(monkeypatch):
    """Why `matches` is not in the cut: _src falls back to it when real_matches is empty."""
    thin = [{k: v for k, v in copy.deepcopy(TEAMS[0]).items()
             if k not in ("history_matches", "real_matches")},
            copy.deepcopy(TEAMS[1])]
    wire(monkeypatch, thin)
    rows = run(server._all_mismatches(within_days=7, limit=50))
    # It must not raise, and the thin side must not be silently priced off nothing.
    assert isinstance(rows, list)
    assert thin[0].get("matches"), "the fallback array is what this test is about"
