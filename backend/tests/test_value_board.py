"""The value board must never lose a price without saying so.

This is the regression test for a week of "nothing is coming up". The board used to walk
FIXTURES and end every failure path in a bare `continue`: no fixture matched the stored
id, the game had kicked off, no stored key matched a market, nothing cleared the floor.
Five ways for a price to vanish, all of them rendering the same empty screen, and no way
to tell them apart from outside. Days went into guessing which one was firing.

So the invariant tested here is stronger than "returns the right rows": EVERY stored
price produces a row, and a row that cannot become a bet carries a status saying why.
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import odds_feed  # noqa: E402
import server  # noqa: E402


# --- a database small enough to read ------------------------------------------------

class FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, field, direction=1):
        # Mongo sorts a missing field as null — the lowest value — so descending puts
        # documents without it last. The board leans on exactly that: legacy prices
        # carry no `updated_at` and must not outrank one entered this morning.
        present = [d for d in self._docs if d.get(field) is not None]
        missing = [d for d in self._docs if d.get(field) is None]
        present.sort(key=lambda d: d[field], reverse=direction < 0)
        self._docs = present + missing if direction < 0 else missing + present
        return self

    async def to_list(self, n):
        return self._docs[:n]


def _project(doc, proj):
    """A document as Mongo would return it under `proj`.

    The three shapes this codebase uses:

      `{"_id": 0}` and friends            drop the named fields
      `{"_id": 0, "a": 1, "b": 1}`        keep only the named ones
      `{"history": {"$slice": -2}}`       the WHOLE document, with that array trimmed

    THE THIRD ONE IS WHY THIS COMMENT IS LONGER THAN THE FUNCTION. `$slice` is neither an
    inclusion nor an exclusion in Mongo — it trims an array and leaves the projection's
    include/exclude decision entirely to the OTHER keys. A fake that treats
    `{"$slice": -2}` as a truthy inclusion returns a document holding nothing but
    `history`, so the board's prices vanish and six tests in this file fail against code
    that is correct. It fails loudly, which is the good case; the bad case is the mirror
    image — a projection that really does drop a field the model reads, passing here
    because the fake was generous. That is the bug the paragraph in `find` is about.
    """
    if not proj:
        return dict(doc)
    # Pull the $slice directives out first: they are instructions about an array's
    # CONTENTS, not about which fields come back.
    slices = {k: v["$slice"] for k, v in proj.items()
              if isinstance(v, dict) and "$slice" in v}
    flags = {k: v for k, v in proj.items() if k not in slices}

    def sliced(d):
        out = dict(d)
        for key, n in slices.items():
            arr = out.get(key)
            if isinstance(arr, list):
                out[key] = arr[n:] if n < 0 else arr[:n]
        return out

    keep = {k for k, v in flags.items() if v and k != "_id"}
    if keep:
        # An inclusion projection returns the named fields AND any field named by a
        # $slice, which is itself an inclusion when nothing else includes anything.
        keep |= set(slices)
        return {k: v for k, v in sliced(doc).items() if k in keep}
    drop = {k for k, v in flags.items() if not v}
    return {k: v for k, v in sliced(doc).items() if k not in drop}


class FakeCollection:
    def __init__(self, docs, key):
        self._docs, self._key = docs, key
        # Both halves of every call, so a test can assert what the board ASKED FOR and
        # not merely what it did with the answer. The cost of this board is in the asking.
        self.calls = []

    def find(self, q=None, proj=None):
        self.calls.append((dict(q or {}), dict(proj or {})))
        # THE PROJECTION IS APPLIED, because the board's cost is in what it asks Mongo
        # for and a fake that ignores that cannot test it. The teams query asks for the
        # match array the model prices from and nothing else; handing back the whole
        # document here would let a projection that drops a field the model reads pass
        # every test in this file, which is exactly what happened.
        self.last_projection = proj
        return FakeCursor([_project(d, proj) for d in self._match(q)])

    async def find_one(self, q=None, proj=None):
        """Mongo's own: the first match, or None. The board reads db.screens this way to
        find the prebuilt payload and its build time, and a fake without it raised
        AttributeError from inside _screen — which reads as a fault in the day filter."""
        self.calls.append((dict(q or {}), dict(proj or {})))
        for d in self._match(q):
            return _project(d, proj)
        return None

    async def delete_many(self, q):
        doomed = list(self._match(q))
        self._docs[:] = [d for d in self._docs if d not in doomed]
        return type("Result", (), {"deleted_count": len(doomed)})()

    def _match(self, q):
        docs = list(self._docs)
        want = (q or {}).get(self._key) if q else None
        # A SCALAR ON THE KEY IS AN EQUALITY, which Mongo has always allowed and this fake
        # did not: it assumed every key query was {"$in": [...]} and called .get on it, so
        # find_one({"_id": "value_board"}) raised AttributeError on a string.
        if isinstance(want, dict):
            ids = want.get("$in")
            if ids is not None:
                docs = [d for d in docs if d[self._key] in ids]
        elif want is not None:
            docs = [d for d in docs if d.get(self._key) == want]
        # RANGE FILTERS ARE APPLIED, because the value board now asks the price store for
        # only the window in which a price can still be valid. A fake that ignored
        # `$gte` would hand back the whole collection and the scoping would be untested —
        # the same way ignoring projections hid the over-fetch above it.
        for field, cond in (q or {}).items():
            if field == self._key or not isinstance(cond, dict):
                continue
            if "$gte" in cond:
                docs = [d for d in docs
                        if d.get(field) is not None and d[field] >= cond["$gte"]]
            if "$lte" in cond:
                docs = [d for d in docs
                        if d.get(field) is not None and d[field] <= cond["$lte"]]
        return docs


class FakeDB:
    def __init__(self, odds, fixtures, teams, leagues, odds_feed=None):
        self.odds = FakeCollection(odds, "fixture_id")
        # The second price store. The board reads BOTH now and merges them per market key
        # with a hand-typed price always winning — see server._merged_prices. Defaulting
        # it to empty keeps every test below asking its original question: what the board
        # does with the prices somebody entered.
        self.odds_feed = FakeCollection(list(odds_feed or []), "fixture_id")
        self.fixtures = FakeCollection(fixtures, "fixture_id")
        self.teams = FakeCollection(teams, "team_id")
        self.leagues = FakeCollection(leagues, "league_id")
        # EMPTY ON PURPOSE, so these tests keep asking what the LIVE path does. A day
        # request now reaches the prebuilt board first (see _value_board_for_day), and a
        # fake with no `screens` at all raised AttributeError rather than falling through
        # — which read as "the day filter broke" when the day filter was fine. No document
        # means no cached payload, which is exactly the state these tests want: the board
        # computed from the prices in front of it.
        self.screens = FakeCollection([], "_id")


NOW = datetime.now(timezone.utc)


def iso(hours):
    return (NOW + timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


def fixture(fid, hours=48, home="t-home", away="t-away"):
    return {"fixture_id": fid, "league_id": "eng-pl", "date": iso(hours),
            "home_team_id": home, "away_team_id": away,
            "home_name": "Home", "away_name": "Away", "round": "R5"}


def market(ev):
    return {"key": "total_over_9.5", "group": "total", "group_label": "Total",
            "label": "Over 9.5", "line": 9.5, "book_odds": 1.8, "fair_odds": 1.63,
            "prob": 61.5, "ev": ev, "tier": "small"}


def install(monkeypatch, *, odds, fixtures, teams=None, markets=None, feed=None):
    """Wire a board up over the fake db, with the model stubbed to a fixed ladder."""
    teams = teams if teams is not None else [{"team_id": "t-home"}, {"team_id": "t-away"}]
    monkeypatch.setattr(server, "db",
                        FakeDB(odds, fixtures, teams,
                               [{"league_id": "eng-pl", "name": "Premier League"}],
                               odds_feed=feed))
    ladder = markets if markets is not None else [market(6.0), market(1.0)]
    monkeypatch.setattr(server, "fixture_model_from",
                        lambda h, a, lg, o: {"markets": ladder,
                                             "confidence": {"score": 70, "label": "High"},
                                             "lambdas": {"total": 10.4}})


MEMBER = {"member": True}


def run(coro):
    """Sync runner, like the rest of the suite — the repo has no async pytest plugin.

    Deliberately NOT asyncio.run(): that clears the process's event loop on the way out,
    and the modules that reach for get_event_loop() then fail when they happen to share
    an xdist worker with this file.
    """
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def board(**kw):
    kw.setdefault("within_days", 0)
    kw.setdefault("min_ev", -100.0)
    kw.setdefault("user", MEMBER)
    return run(server.value_board(**kw))


def priced(fid):
    return {"fixture_id": fid, "odds": {"total_over_9.5": 1.8}, "updated_at": iso(-1)}


def seeded(fid):
    """A price from before timestamps existed — i.e. the demo seed data."""
    return {"fixture_id": fid, "odds": {"total_over_9.5": 1.8}}


# --- the invariant ------------------------------------------------------------------

def test_every_stored_price_produces_a_row(monkeypatch):
    """Six prices in, six rows out — whatever is wrong with them."""
    install(monkeypatch,
            odds=[priced(f"f{i}") for i in range(6)],
            fixtures=[fixture("f0"),                          # fine
                      fixture("f1", hours=-3),                # kicked off
                      fixture("f2", away="missing"),          # team not in db
                      fixture("f3", hours=24 * 30)])          # far future
    # f4 and f5 have no fixture at all.
    rows = board()
    assert len(rows) == 6
    assert {r["fixture_id"] for r in rows} == {f"f{i}" for i in range(6)}
    assert all(r["status"] for r in rows)


def test_each_failure_names_itself(monkeypatch):
    install(monkeypatch,
            odds=[priced("gone"), priced("late"), priced("teamless"), priced("live")],
            fixtures=[fixture("late", hours=-3), fixture("teamless", away="missing"),
                      fixture("live")])
    by_id = {r["fixture_id"]: r for r in board()}
    assert by_id["gone"]["status"] == "no_fixture"
    assert by_id["late"]["status"] == "kicked_off"
    assert by_id["teamless"]["status"] == "no_teams"
    assert by_id["live"]["status"] == "ok"
    # And each of those says something a reader can act on.
    for fid in ("gone", "late", "teamless"):
        assert len(by_id[fid]["note"]) > 20


def test_stored_keys_matching_no_market_are_not_silence(monkeypatch):
    """The failure that is invisible from the fixture page: prices stored, none priced up."""
    install(monkeypatch, odds=[priced("f0")], fixtures=[fixture("f0")],
            markets=[dict(market(0), ev=None, book_odds=None)])
    rows = board()
    assert [r["status"] for r in rows] == ["no_market"]
    assert rows[0]["best"] is None
    assert rows[0]["market_count"] == 1


def test_the_edge_filter_greys_out_rather_than_deletes(monkeypatch):
    """A floor nothing clears used to empty the board. Now it re-labels it."""
    install(monkeypatch, odds=[priced("f0")], fixtures=[fixture("f0")],
            markets=[market(-6.6)])
    rows = board(min_ev=0.0)
    assert [r["status"] for r in rows] == ["below_floor"]
    assert rows[0]["best"]["ev"] == -6.6           # still shown, still ranked
    assert (board(min_ev=-100.0))[0]["status"] == "ok"


def test_the_window_filter_greys_out_rather_than_deletes(monkeypatch):
    install(monkeypatch, odds=[priced("f0")], fixtures=[fixture("f0", hours=24 * 10)])
    assert (board(within_days=3))[0]["status"] == "outside_window"
    assert (board(within_days=0))[0]["status"] == "ok"


def test_backable_rows_come_first_and_rank_by_edge(monkeypatch):
    install(monkeypatch, odds=[priced("f0"), priced("dead")], fixtures=[fixture("f0")])
    rows = board()
    assert rows[0]["status"] == "ok" and rows[1]["status"] == "no_fixture"
    assert rows[0]["best"]["ev"] == 6.0                      # the ladder's top line
    assert [a["ev"] for a in rows[0]["alternatives"]] == [1.0]
    assert rows[0]["other_count"] == 1


def test_empty_only_when_nothing_is_stored(monkeypatch):
    install(monkeypatch, odds=[], fixtures=[fixture("f0")])
    assert board() == []


def test_a_price_with_no_odds_on_it_is_not_a_price(monkeypatch):
    install(monkeypatch, odds=[{"fixture_id": "f0", "odds": {}}], fixtures=[fixture("f0")])
    assert board() == []


# --- the prices that were never even read --------------------------------------------

def test_purge_removes_prices_whose_fixture_is_gone(monkeypatch):
    """The demo seeder's leak: mock fixtures deleted, their unstamped prices left behind."""
    install(monkeypatch, odds=[priced("live"), seeded("dead-1"), seeded("dead-2")],
            fixtures=[fixture("live")])
    assert run(server.purge_orphan_odds()) == 2
    assert [r["fixture_id"] for r in board()] == ["live"]
    assert run(server.purge_orphan_odds()) == 0        # idempotent


def test_purge_keeps_a_price_you_entered_recently(monkeypatch):
    """A played game leaves the fixture list, which orphans its price through nobody's
    fault. Deleting that on the spot would erase the record of what you backed."""
    install(monkeypatch, odds=[priced("played-yesterday")], fixtures=[fixture("other")])
    assert run(server.purge_orphan_odds()) == 0
    row = board()[0]
    assert row["status"] == "no_fixture"
    assert "record of what you priced" in row["note"]        # not "re-enter it"


def test_purge_lets_go_of_a_price_once_it_is_ancient(monkeypatch):
    old = dict(priced("long-gone"), updated_at=iso(-24 * (server.ORPHAN_KEEP_DAYS + 1)))
    install(monkeypatch, odds=[old], fixtures=[fixture("other")])
    assert run(server.purge_orphan_odds()) == 1


def test_purge_does_nothing_when_there_are_no_fixtures(monkeypatch):
    """A half-loaded database must not read as "no fixtures exist, so delete the lot"."""
    install(monkeypatch, odds=[seeded("a"), seeded("b")], fixtures=[])
    assert run(server.purge_orphan_odds()) == 0
    assert len(board()) == 2


def test_the_board_reads_the_newest_prices_not_the_oldest(monkeypatch):
    """What actually emptied the board: dead seed data filled the read cap, so every
    price entered on the live site sat past it and was never looked at."""
    monkeypatch.setattr(server, "ODDS_SCAN", 2)
    old = [{"fixture_id": f"seed{i}", "odds": {"total_over_9.5": 1.8}} for i in range(5)]
    mine = dict(priced("mine"), updated_at=iso(-1))
    install(monkeypatch, odds=old + [mine], fixtures=[fixture("mine")])
    assert [r["fixture_id"] for r in board()][0] == "mine"


def test_a_flood_of_dead_prices_cannot_bury_the_live_rows(monkeypatch):
    monkeypatch.setattr(server, "ORPHAN_ROWS", 2)
    install(monkeypatch, odds=[priced("live")] + [seeded(f"dead{i}") for i in range(5)],
            fixtures=[fixture("live")])
    rows = board()
    assert [r["status"] for r in rows] == ["ok", "no_fixture", "no_fixture"]
    assert rows[-1]["more_orphans"] == 3


# --- two price stores, one board ----------------------------------------------------
#
# Prices now arrive two ways: typed in on a fixture page (db.odds, source "manual") and
# fetched from the bookmaker feed (db.odds_feed, source "api"). They are kept in separate
# collections because db.odds is ONE document per fixture with a single `source` flag that
# set_odds merges dicts into — so a fetched price written there would either overwrite a
# price somebody chose or be overwritten by one, and that one flag could never say which
# key came from where.
#
# So the merge happens on the read, per market key, and these are its rules.

def fetched(fid, odds=None, hours_ago=1):
    return {"fixture_id": fid, "source": "api",
            "odds": odds if odds is not None else {"total_over_9.5": 2.10},
            "books": {"total_over_9.5": "Pinnacle"},
            "fetched_at": iso(-hours_ago)}


def test_a_fetched_price_alone_still_makes_a_row(monkeypatch):
    """The point of the whole pipeline: a board that works without anybody typing."""
    install(monkeypatch, odds=[], fixtures=[fixture("fx1")], feed=[fetched("fx1")])
    rows = board()
    assert [r["fixture_id"] for r in rows] == ["fx1"]
    assert rows[0]["status"] == "ok"
    assert rows[0]["odds_source"] == "api"
    assert rows[0]["best"]["price_source"] == "api"


def test_a_hand_typed_price_beats_a_fetched_one_on_the_same_market(monkeypatch):
    """A person typing a price has looked at the market and chosen that number. A fetched
    price is whatever was quoted when the job last ran."""
    install(monkeypatch, odds=[priced("fx1")], fixtures=[fixture("fx1")],
            feed=[fetched("fx1")])
    rows = board()
    assert rows[0]["best"]["price_source"] == "manual"
    # And the fixture-level flag still answers its own, older question: did a human type
    # anything here at all.
    assert rows[0]["odds_source"] != "api"


def test_a_better_fetched_price_is_reported_beside_it_never_swapped_in(monkeypatch):
    """So the row can say "2.10 is available elsewhere" without overriding a choice
    somebody made. Switching silently would mean the board quoting a price the owner
    never agreed to take."""
    install(monkeypatch, odds=[priced("fx1")], fixtures=[fixture("fx1")],
            feed=[fetched("fx1", {"total_over_9.5": 2.10})])
    best = board()[0]["best"]
    assert best["price_source"] == "manual"
    assert best["feed_price"] == 2.10


def test_a_worse_fetched_price_is_not_mentioned_at_all(monkeypatch):
    install(monkeypatch, odds=[priced("fx1")], fixtures=[fixture("fx1")],
            feed=[fetched("fx1", {"total_over_9.5": 1.50})])
    assert "feed_price" not in board()[0]["best"]


def test_a_stale_fetched_price_is_dropped_rather_than_ranked_on(monkeypatch):
    """An edge measured against a price that was available yesterday is not an edge. A
    hand-typed price is left alone at any age — somebody chose to put it there."""
    install(monkeypatch, odds=[], fixtures=[fixture("fx1")],
            feed=[fetched("fx1", hours_ago=server.FEED_PRICE_STALE_HOURS + 2)])
    assert board() == []


def test_a_fetched_price_with_no_readable_clock_is_not_trusted(monkeypatch):
    """It cannot be aged, so it cannot be shown to be current."""
    doc = fetched("fx1")
    doc.pop("fetched_at")
    install(monkeypatch, odds=[], fixtures=[fixture("fx1")], feed=[doc])
    assert board() == []


def test_the_two_stores_combine_rather_than_replace(monkeypatch):
    """A fixture can carry one typed line and a fetched ladder around it, and both reach
    the model. Merging on the FIXTURE rather than on the market key would throw one of
    them away — which is the mistake that made two collections necessary in the first
    place."""
    install(monkeypatch,
            odds=[{"fixture_id": "fx1", "odds": {"total_over_9.5": 1.8},
                   "updated_at": iso(-1), "source": "manual"}],
            fixtures=[fixture("fx1")],
            feed=[fetched("fx1", {"total_over_10.5": 2.40, "home_over_4.5": 1.75})])

    seen = {}
    monkeypatch.setattr(server, "fixture_model_from",
                        lambda h, a, lg, o: seen.update(o) or {
                            "markets": [market(6.0)],
                            "confidence": {"score": 70, "label": "High"},
                            "lambdas": {"total": 10.4}})
    rows = board()
    assert len(rows) == 1
    # All three prices are handed to the model, each from whichever store had it.
    assert seen == {"total_over_9.5": 1.8, "total_over_10.5": 2.40,
                    "home_over_4.5": 1.75}


# --- how big is too big ------------------------------------------------------------
#
# A board ranked by EV is ranked by how far the model disagrees with the market, so its
# top rows were a mix of real edges and the model's worst misreads — under a footnote
# that said so and changed nothing. These cover the two halves of the fix: the verdict,
# and the sort that acts on it.

class TestEvCredibility:
    def test_an_ordinary_edge_is_credible_and_unlabelled(self):
        for ev in (0.0, 5.0, 12.5, 30.0):
            v = server.ev_credibility(ev)
            assert v["band"] == "credible", ev
            # No note: labelling the normal case labels every row, which says nothing.
            assert v["note"] == ""

    def test_no_ev_gets_no_opinion(self):
        # A row with no priced market must come back exactly as it was rather than
        # being called fine.
        assert server.ev_credibility(None) is None

    def test_past_the_hard_cap_it_is_not_an_edge_at_all(self):
        v = server.ev_credibility(240.0, {"books": 6, "over_second": 0.5})
        assert v["band"] == "implausible"
        assert "wrong line" in v["note"]

    def test_one_book_clear_of_the_market_points_at_the_line(self):
        # 2.90 where the next five books are near 2.00: far more often a wrong
        # half-point than a gift, and the thing to check is the stored line.
        v = server.ev_credibility(45.0, {"books": 6, "over_second": 31.0})
        assert v["band"] == "outlier"
        assert "clear of the next best" in v["note"]
        assert "check the line" in v["note"]

    def test_a_market_agreeing_with_itself_points_at_the_model(self):
        # Every book within a whisker of the price, so the PRICE is real and the
        # disagreement is the model's. Opposite job from the row above, same number
        # on screen — which is why one threshold cannot do this.
        v = server.ev_credibility(45.0, {"books": 6, "over_second": 1.4})
        assert v["band"] == "stretch"
        assert "the model is the one out on its own" in v["note"]
        assert "projection" in v["note"]

    def test_without_a_quorum_it_says_there_is_nothing_to_check_against(self):
        for spread in (None, {"books": 1, "over_second": None},
                       {"books": 2, "over_second": 40.0}):
            v = server.ev_credibility(45.0, spread)
            assert v["band"] == "stretch", spread
            assert "nothing to check it against" in v["note"]

    def test_the_boundary_belongs_to_credible(self):
        assert server.ev_credibility(server.EV_CREDIBLE_MAX)["band"] == "credible"
        assert server.ev_credibility(server.EV_CREDIBLE_MAX + 0.1)["band"] == "stretch"
        assert server.ev_credibility(server.EV_HARD_CAP)["band"] != "implausible"
        assert server.ev_credibility(server.EV_HARD_CAP + 0.1)["band"] == "implausible"


def test_a_believable_edge_outranks_a_bigger_broken_one(monkeypatch):
    """THE FIX, in one assertion. The board sorted purely by EV, so the misprices led
    the page and the rows worth backing sat under them."""
    install(monkeypatch,
            odds=[priced("real"), priced("broken")],
            fixtures=[fixture("real"), fixture("broken")])

    # Two fixtures, same shape, different edges: +8% and +250%.
    def model(h, a, lg, o):
        ev = 250.0 if model.calls == 0 else 8.0
        model.calls += 1
        return {"markets": [market(ev)], "confidence": {"score": 70, "label": "High"},
                "lambdas": {"total": 10.4}}
    model.calls = 0
    monkeypatch.setattr(server, "fixture_model_from", model)

    rows = board()
    assert [r["best"]["ev"] for r in rows] == [8.0, 250.0], \
        "the +250% row must not head the board"
    assert rows[0]["best"]["credibility"] == "credible"
    assert rows[1]["best"]["credibility"] == "implausible"
    # Still on the board — flagged and demoted, never dropped.
    assert rows[1]["status"] == "ok"
    assert rows[1]["best"]["credibility_note"]


def test_within_a_band_the_bigger_edge_still_wins(monkeypatch):
    """Credibility is the first key, not the only one."""
    install(monkeypatch, odds=[priced("a"), priced("b")],
            fixtures=[fixture("a"), fixture("b")])

    def model(h, a, lg, o):
        ev = 4.0 if model.calls == 0 else 19.0
        model.calls += 1
        return {"markets": [market(ev)], "confidence": {"score": 70, "label": "High"},
                "lambdas": {"total": 10.4}}
    model.calls = 0
    monkeypatch.setattr(server, "fixture_model_from", model)
    assert [r["best"]["ev"] for r in board()] == [19.0, 4.0]


def test_a_fixture_leads_with_its_soundest_rung_not_its_biggest(monkeypatch):
    """THE SAME BUG ONE LEVEL DOWN, and the one the board fix alone would have made
    worse. A ladder ranked by raw EV makes a game's headline line its most broken rung,
    so a fixture with a sound +7% and a mispriced +180% led with the +180% — and once
    flagged rows sort to the bottom, that whole fixture including the good line would
    have gone with it."""
    install(monkeypatch, odds=[priced("fx1")], fixtures=[fixture("fx1")],
            markets=[market(7.0), market(180.0), market(2.0)])
    row = board()[0]
    assert row["best"]["ev"] == 7.0
    assert row["best"]["credibility"] == "credible"
    # Still reachable, still flagged: the drawer is bet off exactly as the headline is.
    bands = [m["credibility"] for m in row["alternatives"]]
    assert "implausible" in bands, bands
    assert row["other_count"] == 2


def test_a_high_floor_surfaces_the_broken_rung_so_it_can_be_fixed(monkeypatch):
    """Asking for 100%+ is asking to see the misprices, not to be protected from them.
    The floor filters RUNGS, so the rung that cleared it is the one shown."""
    install(monkeypatch, odds=[priced("fx1")], fixtures=[fixture("fx1")],
            markets=[market(7.0), market(180.0), market(2.0)])
    row = board(min_ev=100.0)[0]
    assert row["status"] == "ok"
    assert row["best"]["ev"] == 180.0
    assert row["best"]["credibility"] == "implausible"
    assert row["best"]["credibility_note"]


def test_a_row_clearing_nothing_keeps_its_best_line(monkeypatch):
    """below_floor is a label on a row, never a row with no price on it."""
    install(monkeypatch, odds=[priced("fx1")], fixtures=[fixture("fx1")],
            markets=[market(7.0), market(2.0)])
    row = board(min_ev=50.0)[0]
    assert row["status"] == "below_floor"
    assert row["best"]["ev"] == 7.0


# --- one day, for one post ----------------------------------------------------------
#
# The windows are cumulative — "next 3 days" is today AND tomorrow AND the day after —
# which is right for browsing and wrong for the card that goes to the channel. A day is
# a day.

def at_day(fid, iso, **kw):
    """A fixture at an exact instant rather than N hours from now."""
    return {"fixture_id": fid, "league_id": "eng-pl", "date": iso,
            "home_team_id": "t-home", "away_team_id": "t-away",
            "home_name": "Home", "away_name": "Away", "round": "R5", **kw}


def test_a_day_takes_that_day_and_leaves_the_rest(monkeypatch):
    soon = (NOW + timedelta(days=2)).astimezone(server.VALUE_PICK_TZ).date()
    after = soon + timedelta(days=1)
    install(monkeypatch,
            odds=[priced("on"), priced("off")],
            fixtures=[at_day("on", f"{soon.isoformat()}T15:00:00Z"),
                      at_day("off", f"{after.isoformat()}T15:00:00Z")])
    rows = {r["fixture_id"]: r["status"] for r in board(day=soon.isoformat())}
    assert rows["on"] == "ok"
    assert rows["off"] == "outside_window"


def test_the_day_wins_over_the_horizon(monkeypatch):
    """`day` IS the window; passing both must not narrow it twice or widen it."""
    far = (NOW + timedelta(days=9)).astimezone(server.VALUE_PICK_TZ).date()
    install(monkeypatch, odds=[priced("far")],
            fixtures=[at_day("far", f"{far.isoformat()}T15:00:00Z")])
    # within_days=3 would normally file this as outside_window.
    assert board(day=far.isoformat(), within_days=3)[0]["status"] == "ok"


def test_a_late_kick_off_is_filed_under_its_london_day(monkeypatch):
    """A 23:30Z game in summer is 00:30 the next morning in London. Filing it under the
    UTC date puts Saturday's game in Sunday's post."""
    # A date in a FUTURE summer: British Summer Time is the only time the two dates
    # differ, and a past kick-off would come back "kicked_off" before the day filter was
    # ever consulted.
    summer = NOW.year + 1
    install(monkeypatch, odds=[priced("late")],
            fixtures=[at_day("late", f"{summer}-06-21T23:30:00Z")])
    assert board(day=f"{summer}-06-22")[0]["status"] == "ok"
    assert board(day=f"{summer}-06-21")[0]["status"] == "outside_window"


def test_without_a_day_nothing_changes(monkeypatch):
    """The horizon still works for the people and jobs that use it."""
    install(monkeypatch, odds=[priced("soon"), priced("far")],
            fixtures=[fixture("soon", hours=24), fixture("far", hours=24 * 30)])
    rows = {r["fixture_id"]: r["status"] for r in board(within_days=3)}
    assert rows["soon"] == "ok"
    assert rows["far"] == "outside_window"


# --- the game-state label -----------------------------------------------------------
#
# Every team line carries game_state.side_verdict for the side it is on; a total line has
# no side and carries none. And the label never reorders the board: it is unmeasured
# until measure_chase_filter has replayed it.

def team_market(ev, group="away"):
    return {"key": f"{group}_over_4.5", "group": group, "group_label": group.title(),
            "label": "Over 4.5", "line": 4.5, "book_odds": 2.2, "fair_odds": 1.9,
            "prob": 52.0, "ev": ev, "tier": "small"}


def history(gf, ga, n=10):
    return [{"home": i % 2 == 0, "corners_for": 5, "corners_against": 5,
             "goals_for": gf, "goals_against": ga, "fh_goals_for": 0,
             "fh_goals_against": 0, "shots_for": 12} for i in range(n)]


def test_a_team_line_carries_the_verdict_for_its_own_side(monkeypatch):
    # The away side is two goals a game worse than the home side: the Bayern v Köln shape.
    teams = [{"team_id": "t-home", "real_matches": history(3, 1)},
             {"team_id": "t-away", "real_matches": history(0, 2)}]
    install(monkeypatch, odds=[priced("f0")], fixtures=[fixture("f0")], teams=teams,
            markets=[team_market(20.0, "away")])
    gs_ = board()[0]["game_state"]
    assert gs_["verdict"] == "avoid" and "mismatch" in gs_["flags"]
    assert gs_["measured"] is False


def test_the_opponents_market_price_is_read_from_the_right_side(monkeypatch):
    teams = [{"team_id": "t-home", "real_matches": history(1, 1)},
             {"team_id": "t-away", "real_matches": history(1, 1)}]
    feed = [{**fetched("f0"), "match_odds": {"home": 0.70, "draw": 0.2, "away": 0.10}}]
    install(monkeypatch, odds=[], fixtures=[fixture("f0")], teams=teams, feed=feed,
            markets=[team_market(8.0, "away")])
    # an AWAY line: the opponent is the home side, 70% to win
    assert board()[0]["game_state"]["opp_win_prob"] == 0.70


def test_a_total_line_has_no_side_and_no_verdict(monkeypatch):
    install(monkeypatch, odds=[priced("f0")], fixtures=[fixture("f0")])
    assert board()[0]["game_state"] is None


def test_the_label_does_not_reorder_the_board(monkeypatch):
    # "avoid" carries the bigger edge, "chase" the smaller. If the label sorted the board
    # the chase spot would lead; it must not, until the harness says it works.
    teams = [{"team_id": "a-home", "real_matches": history(3, 1)},
             {"team_id": "a-away", "real_matches": history(0, 2)},     # swamped: avoid
             {"team_id": "c-home", "real_matches": history(1, 1)},
             {"team_id": "c-away", "real_matches": history(1, 1)}]
    install(monkeypatch, odds=[priced("avoid"), priced("chase")],
            fixtures=[fixture("avoid", home="a-home", away="a-away"),
                      fixture("chase", home="c-home", away="c-away")], teams=teams)
    ev = {"a-home": 20.0, "c-home": 6.0}
    monkeypatch.setattr(server, "fixture_model_from",
                        lambda h, a, lg, o: {"markets": [team_market(ev[h["team_id"]])],
                                             "confidence": {"score": 70, "label": "High"},
                                             "lambdas": {"total": 10.4}})
    rows = board()
    assert [r["fixture_id"] for r in rows] == ["avoid", "chase"]
    assert rows[0]["game_state"]["verdict"] == "avoid"
    assert rows[1]["game_state"]["verdict"] != "avoid"


# --- what the board asks Mongo for ---------------------------------------------------
#
# The board builds a model for every priced fixture, so the team documents it loads are
# the largest thing in the request. A team document holds `history_matches` (forty games),
# `real_matches` (the last twenty of those) and `matches` (a copy of the twenty), and the
# board was loading all three for every team on every priced fixture — on one worker.
# That is why /api/value-board answered 502 while /api/health stayed up.
#
# The cut is safe only while the model reads nothing outside it, and that is a property of
# server code far from here: _src, the intent helpers, team_split, confidence_for and
# markets.pair_counts. So it is tested as a property rather than asserted as a field list —
# reducing a team document to what the board asks for must not move the price.

def _full_team(tid):
    """A team document with all three match arrays, as sync_real writes it."""
    games = history(2, 1, n=20)
    return {"team_id": tid, "name": f"Team {tid}", "league_id": "eng-pl",
            "real_matches": games,
            "matches": history(1, 1, n=20),
            # Forty games, the biggest array and the one nothing on this path reads.
            "history_matches": history(2, 1, n=40),
            "real_samples": 20, "history_samples": 40}


def test_the_board_asks_for_the_games_it_prices_from_and_not_the_rest(monkeypatch):
    install(monkeypatch, odds=[priced("f0")],
            fixtures=[fixture("f0")], teams=[_full_team("t-home"), _full_team("t-away")])
    board()
    proj = server.db.teams.last_projection
    assert proj, "the teams query must carry a projection, or it loads whole documents"
    assert proj.get("history_matches") is None, \
        "history_matches is forty games per team and nothing on this path reads it"
    # `matches` is the _src fallback for a team with no real games. Dropping it would
    # silently reprice every thinly-covered team off an empty history.
    assert proj.get("matches") == 1


def test_trimming_a_team_to_that_projection_does_not_move_the_model(monkeypatch):
    # THE REAL MODEL, captured before `install` stubs it. Called through the stub both
    # sides of this comparison return the same constant ladder and the test passes
    # whatever the projection drops — which is how the first version of it passed.
    model_of = server.fixture_model_from
    install(monkeypatch, odds=[priced("f0")],
            fixtures=[fixture("f0")], teams=[_full_team("t-home"), _full_team("t-away")])
    board()                                   # capture the projection the board uses
    proj = server.db.teams.last_projection

    league = {"league_id": "eng-pl", "avg_shots": 12.0, "avg_blocked": 3.0}
    odds = {"total_over_9.5": 1.8, "home_over_4.5": 2.2, "away_over_4.5": 2.2}
    full_h, full_a = _full_team("t-home"), _full_team("t-away")
    thin_h, thin_a = _project(full_h, proj), _project(full_a, proj)

    whole = model_of(full_h, full_a, league, odds)
    trimmed = model_of(thin_h, thin_a, league, odds)
    assert trimmed["lambdas"] == whole["lambdas"]
    assert trimmed["confidence"] == whole["confidence"]
    assert ([(m["key"], m["prob"], m["ev"]) for m in trimmed["markets"]]
            == [(m["key"], m["prob"], m["ev"]) for m in whole["markets"]])


def test_a_team_with_no_real_games_still_prices_off_its_stored_ones(monkeypatch):
    """The reason `matches` stays in the projection, stated as a test.

    _src prefers `real_matches` and falls back to `matches`. A team mid-backfill has the
    second and not the first, and must price off it rather than off nothing.
    """
    model_of = server.fixture_model_from          # before install stubs it
    fallback = {"team_id": "t-home", "matches": history(2, 1, n=20)}
    install(monkeypatch, odds=[priced("f0")],
            fixtures=[fixture("f0")], teams=[fallback, _full_team("t-away")])
    board()
    proj = server.db.teams.last_projection
    league = {"league_id": "eng-pl", "avg_shots": 12.0, "avg_blocked": 3.0}
    thin = _project(fallback, proj)
    assert thin.get("matches"), "the fallback array must survive the projection"
    lam = model_of(thin, _project(_full_team("t-away"), proj),
                   league, {"total_over_9.5": 1.8})["lambdas"]
    assert lam["home"] > 0, "a team with only `matches` must still get a lambda"


# --- how old is too old depends on when the game is ----------------------------------
#
# A flat twelve-hour rule and the fetcher's "never re-ask a fixture that has a price" are
# each defensible and together made a weekend unbettable. Books post Saturday corner
# markets on the Monday or Tuesday; the ahead pass took them then and never looked again;
# by midweek every one was over twelve hours old and the board showed nothing. Measured on
# a real weekend: 239 fixtures the fetcher called priced, 0 of Sunday's 59 with a price on
# the board.
#
# A Monday price for a Saturday game IS the market for that game — no fresher quote
# exists, nothing has happened to the teams, and the alternative on screen is a blank. So
# the tolerance scales with the distance to kick-off and tightens as it closes. The rule
# lives in odds_feed so fetch_odds obeys the same one.

def fetched_for(fid, hours_ago, kickoff_hours, odds=None):
    """A fetched price that knows when its game is."""
    return {"fixture_id": fid, "source": "api",
            "odds": odds if odds is not None else {"total_over_9.5": 2.10},
            "books": {"total_over_9.5": "Pinnacle"},
            "fetched_at": iso(-hours_ago), "kickoff": iso(kickoff_hours)}


def test_a_price_older_than_twelve_hours_still_shows_for_a_game_days_away(monkeypatch):
    # THE WEEKEND FIX. Saturday is five days out and the price was taken a day ago: under
    # the old flat rule this row vanished, which is why Sunday showed nothing all week.
    install(monkeypatch, odds=[], fixtures=[fixture("fx1", hours=120)],
            feed=[fetched_for("fx1", hours_ago=24, kickoff_hours=120)])
    rows = board()
    assert rows and rows[0]["best"]["ev"] is not None


def test_the_same_price_is_dropped_once_the_game_is_hours_away(monkeypatch):
    # Inside half a day it is back to the original rule: lineups and team news move a
    # corner line, and a price from before them is a memory.
    install(monkeypatch, odds=[], fixtures=[fixture("fx1", hours=6)],
            feed=[fetched_for("fx1", hours_ago=24, kickoff_hours=6)])
    assert board() == []


def test_a_price_past_the_ceiling_is_dropped_however_distant_the_game(monkeypatch):
    # Three days is the cap: past that a quote has had a week of nothing happen to it.
    install(monkeypatch, odds=[], fixtures=[fixture("fx1", hours=240)],
            feed=[fetched_for("fx1", hours_ago=100, kickoff_hours=240)])
    assert board() == []


def test_a_document_with_no_kickoff_keeps_the_flat_twelve_hour_rule(monkeypatch):
    """Written before `kickoff` was stored, so it gets no extra rope — and no migration."""
    doc = fetched("fx1", hours_ago=server.FEED_PRICE_STALE_HOURS + 2)
    doc.pop("kickoff", None)
    install(monkeypatch, odds=[], fixtures=[fixture("fx1", hours=120)], feed=[doc])
    assert board() == []


# --- the board asks the price store for the window that can still matter -------------
#
# `_merged_prices` was `find({})` sorted on `fetched_at` with no index and no projection:
# an in-memory sort of every price document ever written, each carrying its `quoted` map
# of every book's price for every market, to produce a board that returns forty rows. The
# collection only grows, so it got slower every day the feed ran — and fastest once
# coverage jumped, which is why the page felt worse AFTER the odds arrived.
#
# The scope is lossless rather than a trim, and that is the part worth pinning: a price
# older than PRICE_MAX_AGE_HOURS is refused by price_is_stale whatever its kick-off, so
# the documents left out are exactly the ones the merge would have discarded anyway.

def test_the_feed_query_is_scoped_to_the_age_a_price_can_still_be(monkeypatch):
    install(monkeypatch, odds=[], fixtures=[fixture("fx1", hours=120)],
            feed=[fetched_for("fx1", hours_ago=1, kickoff_hours=120)])
    board()
    calls = [q for q, _ in server.db.odds_feed.calls]
    assert any("fetched_at" in q and "$gte" in (q.get("fetched_at") or {})
               for q in calls), \
        "the board must ask for a window, not the whole price history"


def test_a_price_beyond_the_window_is_not_loaded_at_all(monkeypatch):
    # Before: loaded, sorted, then discarded as stale. Now: never fetched.
    old = odds_feed.PRICE_MAX_AGE_HOURS + 48
    install(monkeypatch, odds=[], fixtures=[fixture("fx1", hours=120)],
            feed=[fetched_for("fx1", hours_ago=old, kickoff_hours=120)])
    assert board() == []


def test_the_window_does_not_drop_a_price_the_board_would_have_shown(monkeypatch):
    """The scope must not cost a row. Just inside the ceiling, a distant game: shown."""
    install(monkeypatch, odds=[], fixtures=[fixture("fx1", hours=240)],
            feed=[fetched_for("fx1", hours_ago=odds_feed.PRICE_MAX_AGE_HOURS - 2,
                              kickoff_hours=240)])
    rows = board()
    assert rows and rows[0]["best"]["ev"] is not None


def test_nothing_older_than_the_ceiling_is_ever_usable(monkeypatch):
    """The invariant the scope rests on, checked directly rather than assumed.

    If any kick-off could make a price older than the ceiling acceptable, the query above
    would be silently dropping real rows.
    """
    for age in (odds_feed.PRICE_MAX_AGE_HOURS + 1, 100, 500, 5000):
        for kick in (-10, 0, 1, 12, 48, 120, 1000):
            assert odds_feed.price_is_stale(iso(-age), iso(kick)) is True, \
                f"age {age}h with kickoff in {kick}h was accepted"


# --- a typed price is not a licence to invent an edge -------------------------------
#
# JONG AZ v FC OSS, typed 27 November and still setting the ladder on 7 December. Sixteen
# of its twenty-four rungs sat above every live quote, the worst at 4.50 against an
# available 3.30, and the board published +83.2% EV on it. Two other rungs' entire edge
# was the typed figure: priced at the real market they were -4.7% and -9.5%.
#
# Both halves are needed. Capping alone leaves a ten-day-old price setting rungs the feed
# does not quote; ageing alone leaves a fresh typed price above the market unchallenged.

class TestATypedPriceNeverBeatsTheMarket:
    def test_a_typed_price_above_every_quote_is_capped_to_the_quote(self):
        merged = odds_feed.merge_prices({"total_over_13.5": 4.50},
                                        {"total_over_13.5": 3.30})
        row = merged["total_over_13.5"]
        assert row["price"] == 3.30
        assert row["typed_price"] == 4.50
        assert row["above_market"] is True

    def test_the_capped_price_is_attributed_to_the_feed_so_the_book_can_be_named(self):
        # feed_book_names only names a book when the source is the feed's, and gives the
        # reason: attributing a typed number to a book that never quoted it is a false
        # provenance. A capped price IS that book's number, so it carries their label.
        merged = odds_feed.merge_prices({"total_over_13.5": 4.50},
                                        {"total_over_13.5": 3.30})
        assert merged["total_over_13.5"]["source"] == odds_feed.SOURCE
        named = server.feed_book_names({"total_over_13.5": "1xBet"},
                                       {"total_over_13.5": merged["total_over_13.5"]["source"]})
        assert named == {"total_over_13.5": "1xBet"}

    def test_a_typed_price_at_or_below_the_market_still_wins(self):
        # The original rule, and it stays: the human saw the market and took a view.
        merged = odds_feed.merge_prices({"total_over_9.5": 1.80}, {"total_over_9.5": 1.95})
        row = merged["total_over_9.5"]
        assert row["price"] == 1.80 and row["source"] == "manual"
        assert row["feed_better"] is True and row["feed_price"] == 1.95
        assert "above_market" not in row

    def test_a_rung_the_feed_does_not_quote_is_left_exactly_as_typed(self):
        merged = odds_feed.merge_prices({"home_over_8.5": 9.00}, {"total_over_9.5": 1.95})
        assert merged["home_over_8.5"] == {"price": 9.00, "source": "manual"}


class TestATypedPriceAgesLikeAnyOther:
    def test_a_ten_day_old_typed_price_is_dropped_near_kick_off(self):
        # Three hours out, allowed_age_hours gives twelve; the price is 240 hours old.
        stale = {"fixture_id": "f", "odds": {"total_over_9.5": 4.50},
                 "updated_at": iso(-240)}
        assert server._merge_one(stale, {"kickoff": iso(3)}) == {}

    def test_but_a_price_typed_this_morning_stands(self):
        fresh = {"fixture_id": "f", "odds": {"total_over_9.5": 4.50},
                 "updated_at": iso(-7)}
        merged = server._merge_one(fresh, {"kickoff": iso(3)})
        assert merged["total_over_9.5"]["price"] == 4.50

    def test_an_aged_out_typed_price_falls_back_to_the_feed_not_to_nothing(self):
        stale = {"fixture_id": "f", "odds": {"total_over_9.5": 4.50},
                 "updated_at": iso(-240)}
        feed = {"kickoff": iso(3), "fetched_at": iso(-1),
                "odds": {"total_over_9.5": 3.30}}
        merged = server._merge_one(stale, feed)
        assert merged["total_over_9.5"]["price"] == 3.30
        assert merged["total_over_9.5"]["source"] == odds_feed.SOURCE

    def test_a_price_from_before_timestamps_existed_is_not_treated_as_stale(self):
        # THE REGRESSION THE FIRST ATTEMPT CAUSED. db.odds predates `updated_at`, so
        # reading a missing clock as "stale" deleted every legacy typed price and took the
        # value board to zero rows. A price that cannot be aged is left to the reader.
        legacy = {"fixture_id": "f", "odds": {"total_over_9.5": 1.80}}
        merged = server._merge_one(legacy, {"kickoff": iso(3)})
        assert merged["total_over_9.5"]["price"] == 1.80


# --------------------------------------------------------------------------------------
# THE FAKE'S OWN PROJECTION, tested — because it is the one piece of this file that can be
# wrong in BOTH directions and only one of them is noisy.
#
# Too strict and six real tests fail against correct code: that happened, when `$slice`
# arrived and was read as a truthy inclusion, so the price document came back holding
# nothing but `history` and every price on the board disappeared.
#
# Too generous and nothing fails at all — a projection that really does drop a field the
# model reads passes every test here and breaks only in production. `find` carries a
# comment saying exactly that happened once before.
# --------------------------------------------------------------------------------------

def test_slice_trims_the_array_and_keeps_the_rest_of_the_document():
    """$slice is NEITHER an inclusion NOR an exclusion. It is the whole document, with
    one array trimmed — which is what the value board depends on to keep the prices it
    came for while reading only two history snapshots."""
    doc = {"_id": 1, "fixture_id": "x", "odds": {"a": 2.0},
           "history": [{"at": "t0"}, {"at": "t1"}, {"at": "t2"}]}
    got = _project(doc, {"_id": 0, "history": {"$slice": -2}})
    assert got["odds"] == {"a": 2.0}, "the prices must survive a history slice"
    assert got["fixture_id"] == "x"
    assert "_id" not in got
    assert got["history"] == [{"at": "t1"}, {"at": "t2"}]


def test_slice_takes_the_newest_entries_not_the_oldest():
    """A positive slice would keep the OLDEST snapshots — frozen, while the live price
    drifts away from them — and every drift on the board would be measured against the
    wrong end of the array. Nothing downstream could detect that."""
    doc = {"history": [1, 2, 3, 4, 5]}
    assert _project(doc, {"history": {"$slice": -2}})["history"] == [4, 5]


def test_a_history_shorter_than_the_slice_comes_back_whole():
    """A fixture fetched once. The slice must not invent entries or drop the one there."""
    doc = {"odds": {"a": 2.0}, "history": [{"at": "t0"}]}
    assert _project(doc, {"_id": 0, "history": {"$slice": -2}})["history"] == [{"at": "t0"}]


def test_a_document_with_no_history_is_untouched_by_the_slice():
    """Every price document written before the history existed."""
    got = _project({"_id": 1, "odds": {"a": 2.0}}, {"_id": 0, "history": {"$slice": -2}})
    assert got == {"odds": {"a": 2.0}}


def test_the_two_older_shapes_still_behave():
    """The regression guard on the rewrite itself."""
    doc = {"_id": 1, "a": 1, "b": 2}
    assert _project(doc, {"_id": 0}) == {"a": 1, "b": 2}
    assert _project(doc, {"_id": 0, "a": 1}) == {"a": 1}
    assert _project(doc, None) == doc
