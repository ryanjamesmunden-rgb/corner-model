"""Unit tests for the possession backfill.

The rules worth pinning are the three that stop it being expensive or destructive: it
only asks about fixtures that have no possession and do have corners, it writes the
possession keys and nothing else, and a fixture the provider has no figure for is still
stamped so the budget is not spent re-asking it for ever."""
import os
import sys

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
os.environ.setdefault("API_FOOTBALL_KEY", "test-key")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backfill_possession as bp  # noqa: E402


# --- the query ---
def test_it_only_asks_about_fixtures_with_corners_and_no_possession():
    q = bp.pending_filter()
    assert q["home_possession"] == {"$exists": False}, "resume marker"
    assert q["home_corners"] == {"$ne": None}, \
        "a fixture with no corner count buys a percentage with nothing to pair it against"
    assert "features_at" not in q, \
        "features_at means the SHOT features landed and must not gate this pass"


def test_a_league_can_be_named():
    assert bp.pending_filter("eng-ch")["league_id"] == "eng-ch"
    assert "league_id" not in bp.pending_filter()


# --- a database small enough to read ---
class FakeCursor:
    def __init__(self, docs): self._docs = docs
    def sort(self, *a, **kw): return self
    async def to_list(self, n): return [dict(d) for d in self._docs[:n]]


class FakeStats:
    def __init__(self, docs): self.docs = docs; self.updates = []
    def _pending(self):
        return [d for d in self.docs
                if ("home_possession" not in d) and d.get("home_corners") is not None]
    def find(self, q=None, proj=None):
        return FakeCursor(self._pending())
    async def count_documents(self, q):
        return len(self._pending())
    async def update_one(self, q, update):
        self.updates.append((q["_id"], update["$set"]))


class FakeDB:
    def __init__(self, docs): self.fixture_stats = FakeStats(docs)


class FakeHC:
    """Returns a statistics response per fixture id, or raises for the ids in `boom`."""
    def __init__(self, by_fixture, boom=()): self.by = by_fixture; self.boom = set(boom); self.asked = []


async def fake_af_get(hc, path, params=None):
    fid = (params or {}).get("fixture")
    hc.asked.append(fid)
    if fid in hc.boom:
        raise RuntimeError("provider said no")
    return hc.by.get(fid, [])


def stats_for(tid, poss, corners=5):
    block = [{"type": "Corner Kicks", "value": corners}, {"type": "Total Shots", "value": 11}]
    if poss is not None:
        block.append({"type": "Ball Possession", "value": f"{poss}%"})
    return {"team": {"id": tid}, "statistics": block}


def fixture(fid, **kw):
    return {"_id": fid, "home_id": 10, "away_id": 20, "date": f"2026-12-0{fid}",
            "home_corners": 6, "away_corners": 4, **kw}


async def run(db, hc, **kw):
    return await bp.fill(db, hc, **kw)


@pytest.fixture(autouse=True)
def _patch_af(monkeypatch):
    monkeypatch.setattr(bp, "af_get", fake_af_get)


def call(db, hc, **kw):
    import asyncio
    return asyncio.get_event_loop().run_until_complete(run(db, hc, **kw))


def test_it_writes_both_sides_possession():
    db = FakeDB([fixture(1)])
    hc = FakeHC({1: [stats_for(10, 58), stats_for(20, 42)]})
    got = call(db, hc)
    assert got["calls"] == 1 and got["filled"] == 1
    fid, update = db.fixture_stats.updates[0]
    assert update == {"home_possession": 58, "away_possession": 42}


def test_it_writes_nothing_but_possession():
    """Refreshing shot counts here would silently change prices the live lambda already
    consumes, with no record of why."""
    db = FakeDB([fixture(1)])
    hc = FakeHC({1: [stats_for(10, 55, corners=99), stats_for(20, 45, corners=99)]})
    call(db, hc)
    _, update = db.fixture_stats.updates[0]
    assert set(update) == {"home_possession", "away_possession"}
    assert "home_corners" not in update and "features_at" not in update


def test_a_fixture_with_no_possession_is_still_stamped():
    """Without this the whole budget goes on re-asking the same unanswerable fixtures."""
    db = FakeDB([fixture(1)])
    hc = FakeHC({1: [stats_for(10, None), stats_for(20, None)]})
    got = call(db, hc)
    assert got["empty"] == 1 and got["filled"] == 0
    _, update = db.fixture_stats.updates[0]
    assert update == {"home_possession": None, "away_possession": None}


def test_one_side_reported_is_enough_to_count_as_filled():
    db = FakeDB([fixture(1)])
    hc = FakeHC({1: [stats_for(10, 61), stats_for(20, None)]})
    got = call(db, hc)
    assert got["filled"] == 1
    _, update = db.fixture_stats.updates[0]
    assert update["home_possession"] == 61 and update["away_possession"] is None


def test_a_fixture_already_carrying_possession_is_never_asked():
    db = FakeDB([fixture(1), {**fixture(2), "home_possession": 50}])
    hc = FakeHC({1: [stats_for(10, 55), stats_for(20, 45)]})
    got = call(db, hc)
    assert got["batch"] == 1
    assert hc.asked == [1]


def test_a_fixture_with_no_corner_count_is_never_asked():
    db = FakeDB([{**fixture(2), "home_corners": None}])
    hc = FakeHC({})
    got = call(db, hc)
    assert got["batch"] == 0 and hc.asked == []


def test_a_provider_error_does_not_stamp_and_does_not_stop_the_run():
    db = FakeDB([fixture(1), fixture(2), fixture(3)])
    hc = FakeHC({1: [stats_for(10, 55), stats_for(20, 45)],
                 3: [stats_for(10, 60), stats_for(20, 40)]}, boom=[2])
    got = call(db, hc)
    assert got["errors"] == 1 and got["calls"] == 2
    assert got["last_error"] and "provider said no" in got["last_error"]
    assert [fid for fid, _ in db.fixture_stats.updates] == [1, 3], \
        "the failed fixture must be left unstamped so it is asked again"


def test_dry_run_spends_nothing():
    db = FakeDB([fixture(1), fixture(2)])
    hc = FakeHC({})
    got = call(db, hc, dry_run=True)
    assert got["batch"] == 2 and got["calls"] == 0
    assert hc.asked == [] and db.fixture_stats.updates == []


def test_the_limit_is_clamped():
    db = FakeDB([fixture(1)])
    hc = FakeHC({1: [stats_for(10, 50), stats_for(20, 50)]})
    assert call(db, hc, limit=10 ** 9)["limit"] <= 2000
    assert call(db, hc, limit=0)["limit"] >= 1


def test_nothing_pending_is_not_an_error():
    got = call(FakeDB([]), FakeHC({}))
    assert got["batch"] == 0 and got["calls"] == 0 and got["errors"] == 0


def test_the_backlog_is_the_whole_queue_not_this_batch():
    """The one question an operator has is "do I run this again", and the first version
    could not answer it: it reported len(batch), which is capped at `limit`, so a run of
    50 always said 50 whatever was left behind it."""
    db = FakeDB([fixture(i) for i in range(1, 8)])
    hc = FakeHC({i: [stats_for(10, 50), stats_for(20, 50)] for i in range(1, 8)})
    got = call(db, hc, limit=3)
    assert got["batch"] == 3, "only three were fetched"
    assert got["backlog"] == 7, "but seven were waiting"
    assert got["calls"] == 3


def test_a_failed_count_does_not_fail_the_run():
    """A count is reporting, not work. Losing it must not cost the fill."""
    db = FakeDB([fixture(1)])

    async def boom(q):
        raise RuntimeError("count unavailable")

    db.fixture_stats.count_documents = boom
    hc = FakeHC({1: [stats_for(10, 57), stats_for(20, 43)]})
    got = call(db, hc)
    assert got["backlog"] is None
    assert got["filled"] == 1 and got["errors"] == 0
