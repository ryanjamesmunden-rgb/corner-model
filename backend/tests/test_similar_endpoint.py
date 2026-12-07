"""/api/similar/{fixture_id} over a database small enough to read.

test_similar_games covers the maths and the leakage rule. This covers the wiring, and
specifically the three ways the endpoint could mislead without raising:

  - returning a table built from the two teams' OWN past games, which would restate the
    run already printed at the top of the fixture page and call it corroboration;
  - returning a confident table when the sides have barely any history, instead of saying
    there is not enough;
  - letting a cached corpus outlive the data it was built from.
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
os.environ.setdefault("API_FOOTBALL_KEY", "test-key")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import server  # noqa: E402
import similar_games as sg  # noqa: E402
from tests.test_cup_board import FakeDB  # noqa: E402

NOW = datetime.now(timezone.utc)


def day(n):
    """n days ago, as the ISO string the sync stores."""
    return (NOW - timedelta(days=n)).isoformat()


def games(n, *, cf, ca, opponent, gf=1, ga=1, start=400):
    """n games on descending dates, alternating venue."""
    return [{"date": day(start - i * 7), "opponent": opponent, "home": i % 2 == 0,
             "corners_for": cf, "corners_against": ca, "goals_for": gf, "goals_against": ga,
             "possession_for": 50, "possession_against": 50}
            for i in range(n)]


def team(name, matches, lid="eng-pl"):
    return {"team_id": name, "api_team_id": abs(hash(name)) % 9999, "league_id": lid,
            "name": name, "real_samples": len(matches), "real_matches": matches,
            "matches": matches}


def fixture(fid, home, away, lid="eng-pl", hours=48):
    return {"fixture_id": fid, "league_id": lid,
            "date": (NOW + timedelta(hours=hours)).isoformat(),
            "home_team_id": home["team_id"], "away_team_id": away["team_id"],
            "home_name": home["name"], "away_name": away["name"], "status": "upcoming"}


def pairing(tag, cf, ca, n=30, lid="eng-pl"):
    """An attacking side winning `cf` corners and the side that ships them."""
    att = games(n, cf=cf, ca=ca, opponent=f"{tag}-def")
    deff = [{**g, "home": not g["home"], "opponent": f"{tag}-att",
             "corners_for": g["corners_against"], "corners_against": g["corners_for"]}
            for g in att]
    return [team(f"{tag}-att", att, lid), team(f"{tag}-def", deff, lid)]


@pytest.fixture(autouse=True)
def _isolate():
    """Undo both globals this module writes.

    THE CORPUS CACHE is a module global with a six-hour TTL, so without clearing it one
    test's database answers the next test's request.

    `server.db` IS THE ONE THAT ESCAPED THE MODULE. These tests assign it directly, and
    the first version of this fixture did not put it back — which passed every run here
    and failed in CI, because pytest.ini runs `--dist loadscope` and the next module to
    land on the same worker inherited a FakeDB. test_favourite_team_form then called
    `monkeypatch.setattr(server.db, "favourite_teams", ...)`, which requires the attribute
    to exist: a real Motor database conjures a collection for any name, a FakeDB does not.
    Six tests in a file this one never mentions.

    The neighbouring suites avoid it by going through `monkeypatch.setattr(server, "db",
    ...)`, which restores on its own. This does it explicitly instead, because `call()`
    below is used from tests that take no monkeypatch fixture.
    """
    original_db = server.db
    server._similar_cache = (0.0, [], (), {})
    yield
    server.db = original_db
    server._similar_cache = (0.0, [], (), {})


def call(db, fid="fx1", **kw):
    server.db = db
    return asyncio.get_event_loop().run_until_complete(
        server.similar_fixture(fid, user={}, **kw))


def _world(extra_pairings=6):
    """A corpus with two populations: busy matchups and quiet ones."""
    teams = []
    for i in range(extra_pairings):
        teams += pairing(f"big{i}", cf=8, ca=8)
    for i in range(extra_pairings):
        teams += pairing(f"small{i}", cf=2, ca=2)
    return teams


def test_both_sides_get_their_own_neighbour_set():
    teams = _world()
    home, away = teams[0], teams[1]
    db = FakeDB(teams, [fixture("fx1", home, away)])
    out = call(db)
    assert set(out) == {"home", "away", "corpus"}
    assert out["home"]["team"] == home["name"]
    assert out["away"]["team"] == away["name"]
    assert out["corpus"]["rows"] > 0


def test_neither_side_is_offered_as_evidence_about_itself():
    """THE MISLEADING CASE. The target vector is built from these two sides' records, so
    their own match-sides are the closest rows in the corpus by construction. Including
    them would make the table restate the run already on the page."""
    teams = _world()
    home, away = teams[0], teams[1]
    db = FakeDB(teams, [fixture("fx1", home, away)])
    out = call(db)
    for side in ("home", "away"):
        names = {r["team"] for r in out[side]["rows"]}
        assert home["name"] not in names
        assert away["name"] not in names


def test_the_table_reflects_the_similar_games_not_the_league():
    """A busy matchup should return busy analogues: the rungs must come back high."""
    teams = _world()
    db = FakeDB(teams, [fixture("fx1", teams[0], teams[1])])
    out = call(db, max_distance=1.0)
    rows = out["away"]["rows"] or out["home"]["rows"]
    assert rows, "a matchup with this much history should find analogues"
    table = {t["line"]: t for t in (out["away"]["table"] or out["home"]["table"])}
    assert table[3]["pct"] == 100.0, "an 8-corner population always clears 3+"
    assert table[3]["n"] >= 10


def test_every_rung_carries_its_denominator_and_interval():
    teams = _world()
    db = FakeDB(teams, [fixture("fx1", teams[0], teams[1])])
    out = call(db, max_distance=1.0)
    table = out["away"]["table"] or out["home"]["table"]
    assert table
    for row in table:
        assert row["n"] == out["away"]["summary"]["n"] or row["n"] == out["home"]["summary"]["n"]
        assert row["lo"] <= (row["pct"] or 0) <= row["hi"]


def test_a_side_with_almost_no_history_says_so_rather_than_guessing():
    thin = team("Thin", games(3, cf=6, ca=5, opponent="small0-def"))
    teams = _world() + [thin]
    db = FakeDB(teams, [fixture("fx1", thin, teams[1])])
    out = call(db)
    assert out["home"]["rows"] == []
    assert out["home"]["table"] == []
    assert out["home"]["reason"]
    assert out["home"]["basis"]["enough"] is False
    # the OTHER side has plenty on file, so it is still answered
    assert out["away"]["basis"]["subject_games"] > 0


def test_the_basis_says_what_the_query_was_built_from():
    teams = _world()
    db = FakeDB(teams, [fixture("fx1", teams[0], teams[1])])
    basis = call(db)["home"]["basis"]
    assert basis["subject_games"] >= sg.MIN_SUBJECT_PRIOR
    assert basis["opponent_games"] >= sg.MIN_OPPONENT_PRIOR
    assert basis["league_avg"] is not None
    assert basis["subject"]["corners_for"] > 0


def test_a_missing_fixture_is_a_404_not_an_empty_table():
    db = FakeDB(_world(), [])
    with pytest.raises(server.HTTPException) as e:
        call(db, fid="nope")
    assert e.value.status_code == 404


def test_a_fixture_whose_teams_are_gone_is_a_404():
    teams = _world()
    fx = fixture("fx1", teams[0], teams[1])
    fx["home_team_id"] = "vanished"
    db = FakeDB(teams, [fx])
    with pytest.raises(server.HTTPException) as e:
        call(db)
    assert e.value.status_code == 404


def test_k_and_max_distance_are_clamped_not_trusted():
    teams = _world()
    db = FakeDB(teams, [fixture("fx1", teams[0], teams[1])])
    out = call(db, k=100000, max_distance=99.0)
    assert out["corpus"]["k"] <= 400
    assert out["corpus"]["max_distance"] <= 5.0
    out2 = call(db, k=1, max_distance=0.0)
    assert out2["corpus"]["k"] >= 10
    assert out2["corpus"]["max_distance"] > 0


def test_a_tighter_cap_returns_fewer_and_closer_games():
    teams = _world()
    db = FakeDB(teams, [fixture("fx1", teams[0], teams[1])])
    wide = call(db, max_distance=5.0)["away"]
    tight = call(db, max_distance=0.5)["away"]
    assert tight["summary"]["n"] <= wide["summary"]["n"]
    if tight["summary"]["n"]:
        assert tight["summary"]["distance"]["max"] <= 0.5


def test_an_unreadable_database_leaves_the_page_standing():
    """A corpus that cannot be built must degrade to "not enough history", not a 500 —
    this endpoint hangs off a fixture page that has plenty else to show.

    `find_one` is left working, so the fixture and both teams still load; it is the
    corpus-wide scan that fails, which is the realistic failure on a backend that times
    out on big reads long before it refuses small ones.
    """
    teams = _world()
    db = FakeDB(teams, [fixture("fx1", teams[0], teams[1])])

    def boom(*a, **kw):
        raise RuntimeError("mongo is having a day")

    db.teams.find = boom
    server.db = db
    out = asyncio.get_event_loop().run_until_complete(
        server.similar_fixture("fx1", user={}))
    assert out["corpus"]["rows"] == 0
    assert out["home"]["rows"] == [] and out["away"]["rows"] == []
    assert out["home"]["reason"] and out["away"]["reason"]


def test_the_corpus_is_cached_between_requests():
    teams = _world()
    db = FakeDB(teams, [fixture("fx1", teams[0], teams[1])])
    calls = {"n": 0}
    real_find = db.teams.find

    def counting(*a, **kw):
        calls["n"] += 1
        return real_find(*a, **kw)

    db.teams.find = counting
    server.db = db
    loop = asyncio.get_event_loop()
    loop.run_until_complete(server.similar_fixture("fx1", user={}))
    after_first = calls["n"]
    loop.run_until_complete(server.similar_fixture("fx1", user={}))
    assert calls["n"] == after_first, "the second request must reuse the built corpus"
