"""The day's priced bets: what may be frozen, and what the card is allowed to claim.

THIS RE-ARMS A LEDGER THAT WAS DELIBERATELY SWITCHED OFF. The Daily 2 block in server.py
ends with the condition for ever turning one back on: "do not re-arm it without giving
each pick a price first — an unpriced ledger is worse than no ledger, because it looks
like evidence." So the first thing these pin is that a pick CANNOT be frozen without a
price, and that the price has to be one a person typed rather than one the seed scripts
generated as `fair_odds * rng.uniform(0.90, 1.15)` — an EV computed against that is the
model finding value in its own jitter, which on a published card is indistinguishable
from a real edge.

The second thing they pin is that every frozen pick can actually SETTLE. A bet published
on a card and then stuck pending forever is worse than one that loses: the record quietly
stops being a record. So the market mapping is tested against settlement.resolve_market
itself rather than against a copy of what it is believed to accept.
"""
import asyncio
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bot_cards  # noqa: E402
import daily_card  # noqa: E402
import server  # noqa: E402
import settlement  # noqa: E402
from fastapi import HTTPException  # noqa: E402


def run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


NOW = datetime.now(timezone.utc)


def iso(hours):
    return (NOW + timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


# --- a database small enough to read ------------------------------------------------

class FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    def sort(self, *a, **k):
        return self

    async def to_list(self, n):
        return self._docs[:n]


class FakePicks:
    def __init__(self):
        self.docs = []

    def find(self, q=None, proj=None):
        return FakeCursor([d for d in self.docs if self._match(d, q)])

    async def find_one(self, q=None, proj=None):
        return next((d for d in self.docs if self._match(d, q)), None)

    async def insert_one(self, doc):
        self.docs.append(doc)

    @staticmethod
    def _match(doc, q):
        for k, v in (q or {}).items():
            got = doc.get(k)
            if isinstance(v, dict):
                # Only the operators share_bets actually uses — a range over the day key.
                if "$gte" in v and (got is None or got < v["$gte"]):
                    return False
                if "$lte" in v and (got is None or got > v["$lte"]):
                    return False
                if "$ne" in v and got == v["$ne"]:
                    return False
            elif got != v:
                return False
        return True


class FakeOdds:
    def __init__(self, n=1):
        self.n = n

    async def count_documents(self, q):
        return self.n


class FakeDB:
    def __init__(self, odds=1):
        self.picks = FakePicks()
        self.odds = FakeOdds(odds)


def row(fid="f1", ev=8.0, source="manual", hours=4, key="total_over_9.5",
        book=1.95, home="Home", away="Away"):
    """One value-board row, in the shape value_board actually returns."""
    return {
        "fixture_id": fid, "status": "ok", "odds_source": source,
        "home_name": home, "away_name": away, "date": iso(hours),
        "league_id": "eng-pl", "league_name": "Premier League",
        "best": {"key": key, "group": key.split("_")[0], "label": "Total Over 9.5",
                 "line": 9.5, "book_odds": book, "fair_odds": 1.63,
                 "prob": 61.5, "ev": ev, "tier": "small"},
    }


@pytest.fixture
def db(monkeypatch):
    fake = FakeDB()
    monkeypatch.setattr(server, "db", fake)
    return fake


def install(monkeypatch, rows):
    async def board(**kw):
        return rows

    monkeypatch.setattr(server, "value_board", board)


def today_of(hours):
    return server.value_pick_day(NOW + timedelta(hours=hours))


# --- the market mapping, checked against the settler itself --------------------------

class TestEveryFrozenBetCanSettle:
    def test_a_team_over_is_stored_as_the_X_plus_line_settlement_expects(self):
        m = server.value_pick_market("home_over_5.5", "Arsenal", "Leeds")
        assert m["market"] == "team_corners" and m["team"] == "Arsenal"
        # resolve_market grades team_corners as an over at line - 0.5, so a 5.5 market
        # has to be written down as 6 or every one of these settles a line too low.
        assert m["line"] == 6
        assert settlement.resolve_market(m, 6, 3) == (6.0, 5.5, "over")

    def test_and_it_grades_the_way_the_price_was_taken(self):
        m = server.value_pick_market("away_over_4.5", "Arsenal", "Leeds")
        assert m["team"] == "Leeds" and m["venue"] == "away"
        # 5 away corners clears 4.5; 4 does not.
        assert settlement.grade_pick(m, 5, 0)[0] == settlement.WON
        assert settlement.grade_pick(m, 4, 0)[0] == settlement.LOST

    def test_a_match_total_keeps_its_line_and_can_push(self):
        m = server.value_pick_market("total_over_9", "Home", "Away")
        assert m["market"] == "asian_total" and m["line"] == 9
        # Graded on the two sides summed, and a whole line lands exactly: a void, not a
        # loss. Storing this as a team line would have graded one side's corners.
        assert settlement.grade_pick(m, 5, 4)[0] == settlement.VOID
        assert settlement.grade_pick(m, 6, 4)[0] == settlement.WON

    def test_a_market_settlement_cannot_grade_is_refused_rather_than_guessed(self):
        # `both_over_N` is the remaining one: parse_market_key does not recognise it and
        # nothing grades "both sides reached N", so freezing one would publish a bet that
        # can never be settled.
        #
        # THIS USED TO NAME home_under_4, and that is no longer the right example rather
        # than the rule having softened. resolve_market's team_corners branch forced
        # "over" and would have graded a team under as its own opposite; it honours the
        # claim's direction now, so the under is gradeable and the refusal would be
        # withholding a bet that settles perfectly well.
        assert server.value_pick_market("both_over_4", "Home", "Away") is None
        assert server.value_pick_market("nonsense", "Home", "Away") is None
        assert server.value_pick_market("", "Home", "Away") is None

    def test_a_team_under_is_frozen_and_settles_as_an_under(self):
        # A HALF LINE, because that is what build_markets emits — `home_over_5.5`,
        # `total_over_9.5`. A whole number here would make the grader push on an exact
        # result, which is a real behaviour but not the one this market has.
        m = server.value_pick_market("home_under_4.5", "Home", "Away")
        assert m["market"] == "team_corners" and m["direction"] == "under"
        # Written down as 5, graded as `< 4.5` — four or fewer, which is what "under 5
        # corners" means to whoever backed it. The opposite of the over at the same line.
        assert m["line"] == 5.0
        assert settlement.grade_pick(m, 3, 7)[0] == settlement.WON
        assert settlement.grade_pick(m, 4, 7)[0] == settlement.WON
        assert settlement.grade_pick(m, 5, 7)[0] == settlement.LOST

    def test_an_over_and_the_under_beside_it_settle_opposite_ways(self):
        # The property worth having: on the same game the pair covers every result
        # exactly once, so a record that says 70% for one says 30% for the other.
        over = server.value_pick_market("home_over_4.5", "Home", "Away")
        under = server.value_pick_market("home_under_4.5", "Home", "Away")
        for corners in (0, 3, 4, 5, 9):
            a = settlement.grade_pick(over, corners, 6)[0]
            b = settlement.grade_pick(under, corners, 6)[0]
            assert {a, b} == {settlement.WON, settlement.LOST}, corners

    def test_a_total_under_is_frozen_and_can_still_push(self):
        m = server.value_pick_market("total_under_9", "Home", "Away")
        assert m["market"] == "asian_total" and m["direction"] == "under"
        assert m["line"] == 9
        assert settlement.grade_pick(m, 5, 4)[0] == settlement.VOID   # exactly 9
        assert settlement.grade_pick(m, 4, 4)[0] == settlement.WON
        assert settlement.grade_pick(m, 6, 4)[0] == settlement.LOST


# --- what may be frozen --------------------------------------------------------------

class TestOnlyARealPricedEdgeIsFrozen:
    def test_a_priced_positive_ev_bet_is_frozen_with_its_price(self, db, monkeypatch):
        install(monkeypatch, [row(ev=8.0, book=1.95)])
        out = run(server._snapshot_value_picks(today_of(4), min_ev=0.0))
        assert out["inserted"] == 1
        p = db.picks.docs[0]
        assert p["odds"] == 1.95 and p["ev"] == 8.0
        assert p["signal"] == "value" and p["selected_by"] == server.VALUE_PICK_RULE
        assert p["status"] == settlement.PENDING

    def test_a_seeded_price_is_refused_however_good_its_edge_looks(self, db, monkeypatch):
        """THE ONE THAT WOULD PUBLISH A FICTION. A demo price is derived from the model's
        own fair odds, so the EV against it is noise that looks exactly like an edge."""
        install(monkeypatch, [row(ev=40.0, source="demo"), row(fid="f2", ev=35.0, source=None)])
        assert run(server._snapshot_value_picks(today_of(4)))["inserted"] == 0

    def test_a_bet_below_the_floor_is_not_frozen(self, db, monkeypatch):
        install(monkeypatch, [row(ev=1.0)])
        assert run(server._snapshot_value_picks(today_of(4), min_ev=5.0))["inserted"] == 0

    def test_a_game_that_has_kicked_off_is_not_frozen(self, db, monkeypatch):
        """A price on a game in progress is not a bet, and freezing one after the fact is
        how a ledger starts selecting its own winners."""
        install(monkeypatch, [row(hours=-2)])
        assert run(server._snapshot_value_picks(today_of(-2)))["inserted"] == 0

    def test_another_day_belongs_to_another_card(self, db, monkeypatch):
        install(monkeypatch, [row(hours=4)])
        assert run(server._snapshot_value_picks(today_of(4 + 48)))["inserted"] == 0

    def test_a_row_the_board_could_not_turn_into_a_bet_is_skipped(self, db, monkeypatch):
        install(monkeypatch, [{**row(), "status": "kicked_off"},
                              {**row(fid="f2"), "best": None}])
        assert run(server._snapshot_value_picks(today_of(4)))["inserted"] == 0

    def test_the_biggest_edge_goes_first_and_the_card_is_capped(self, db, monkeypatch):
        install(monkeypatch, [row(fid=f"f{i}", ev=float(i)) for i in range(10)])
        out = run(server._snapshot_value_picks(today_of(4), count=3))
        assert out["inserted"] == 3
        assert [p["ev"] for p in db.picks.docs] == [9.0, 8.0, 7.0]


class TestFreezingIsIdempotent:
    def test_running_it_twice_does_not_double_the_card(self, db, monkeypatch):
        install(monkeypatch, [row()])
        run(server._snapshot_value_picks(today_of(4)))
        assert run(server._snapshot_value_picks(today_of(4)))["inserted"] == 0
        assert len(db.picks.docs) == 1

    def test_and_a_price_that_has_moved_since_does_not_rewrite_the_record(self, db, monkeypatch):
        """The record is of the bet that was published, not of where the market ended up."""
        install(monkeypatch, [row(book=1.95, ev=8.0)])
        run(server._snapshot_value_picks(today_of(4)))
        install(monkeypatch, [row(book=1.60, ev=-2.0)])
        run(server._snapshot_value_picks(today_of(4)))
        assert db.picks.docs[0]["odds"] == 1.95

    def test_two_lines_on_one_fixture_are_two_bets_only_if_the_key_differs(self, db, monkeypatch):
        install(monkeypatch, [row(key="total_over_9.5"), row(key="home_over_5.5")])
        # Same fixture id, different market: value_board hands back one best per fixture,
        # so this only happens across runs — and when it does, they are different bets.
        assert run(server._snapshot_value_picks(today_of(4)))["inserted"] == 2


# --- the endpoint --------------------------------------------------------------------

def share(db, monkeypatch, **kw):
    monkeypatch.setattr(server, "TOOLS_TOKEN", "t0ken")
    monkeypatch.setattr(server, "_run_settlement", lambda: _noop())
    kw.setdefault("token", "t0ken")
    kw.setdefault("day", today_of(4))
    return run(server.share_bets(**kw))


async def _noop():
    return {"status": "ok"}


class TestTheCardsPayload:
    def test_it_needs_the_tools_token(self, db, monkeypatch):
        install(monkeypatch, [row()])
        monkeypatch.setattr(server, "TOOLS_TOKEN", "t0ken")
        with pytest.raises(HTTPException) as e:
            run(server.share_bets(token="wrong"))
        assert e.value.status_code == 403

    def test_it_freezes_and_returns_in_one_call(self, db, monkeypatch):
        install(monkeypatch, [row()])
        out = share(db, monkeypatch)
        assert out["frozen"] == 1 and len(out["cards"][0]["rows"]) == 1
        # Nothing can reach the card without reaching the ledger first.
        assert len(db.picks.docs) == 1

    def test_a_preview_reads_without_creating_a_record(self, db, monkeypatch):
        install(monkeypatch, [row()])
        out = share(db, monkeypatch, freeze=False)
        assert out["cards"] == [] and db.picks.docs == []

    def test_an_empty_day_says_which_kind_of_empty_it_is(self, db, monkeypatch):
        install(monkeypatch, [])
        assert "no priced bet cleared" in share(db, monkeypatch)["note"]
        db.odds.n = 0
        assert "no prices stored at all" in share(db, monkeypatch)["note"]

    def test_and_names_the_hurdle_each_price_fell_at(self, db, monkeypatch):
        """THE ONE THE FIRST REAL RUN NEEDED. "Nothing cleared the floor" was true and
        useless: a price typed for tomorrow, a seeded price and a game already kicked off
        are three different things to go and do something about."""
        install(monkeypatch, [
            row(fid="f1", source="demo"),                       # price not typed in
            row(fid="f2", hours=-1),                            # kicked off
            row(fid="f3", hours=72),                            # another day
            row(fid="f4", ev=-3.0),                             # below the floor
            # `both_over_4` rather than `home_under_4`: the under settles now, so it is
            # no longer an example of a market that cannot be graded.
            #
            # AND IT FALLS AT AN EARLIER HURDLE THAN THE UNDER DID. posting_rungs drops a
            # group outside POSTABLE_GROUPS before the settlement mapping is ever
            # consulted, so this reports "no safe line clears the floor" rather than
            # "market cannot be settled". Both are true of it; the posting rule simply
            # gets there first. The two guards now agree on exactly one set of markets,
            # which is the point of the change — "postable" and "gradeable" used to name
            # different sets and that gap is what put an ungradeable claim in a message.
            row(fid="f5", key="both_over_4"),                   # cannot be settled
            {**row(fid="f6"), "status": "no_fixture", "best": None},
        ])
        out = share(db, monkeypatch, min_ev=0.0)
        assert out["cards"] == []
        assert out["drops"] == {"price not typed in": 1, "kicked off": 1, "another day": 1,
                                "below the floor": 1,
                                "no safe line clears the floor": 1,
                                # The board's own slug, in words: this line is read by a
                                # person deciding what to do next, and "no_fixture" is the
                                # least alarming thing on the list wearing the scariest name.
                                "on a game already played": 1}
        for phrase in ("price not typed in", "kicked off", "another day",
                       "below the floor", "no safe line clears the floor"):
            assert phrase in out["note"]

    def test_a_preview_still_gets_the_diagnosis_without_writing_anything(self, db, monkeypatch):
        """The preview is the run somebody dispatches BY HAND to find out why nothing is
        going out, so it is the one that most needs this — and it must still create no
        record while answering."""
        install(monkeypatch, [row(source="demo")])
        out = share(db, monkeypatch, freeze=False)
        assert out["drops"] == {"price not typed in": 1}
        assert "price not typed in" in out["note"]
        assert db.picks.docs == []

    def test_a_quiet_today_falls_forward_to_the_days_that_do_have_bets(self, db, monkeypatch):
        """Rather than silence. Each day gets its OWN card: they settle on different
        evenings, and one card mixing two days could not carry a day's result."""
        install(monkeypatch, [row(fid="f1", hours=30), row(fid="f2", hours=54)])
        out = share(db, monkeypatch, days=4)
        assert [c["day"] for c in out["cards"]] == [today_of(30), today_of(54)]
        assert out["frozen"] == 2

    def test_but_a_day_with_bets_on_it_is_never_buried_under_tomorrows(self, db, monkeypatch):
        """Today's card is the one worth posting — its prices can still be taken."""
        install(monkeypatch, [row(fid="f1", hours=4), row(fid="f2", hours=30)])
        out = share(db, monkeypatch, days=4)
        assert [c["day"] for c in out["cards"]] == [today_of(4)]

    def test_and_tomorrow_is_frozen_when_it_is_shown(self, db, monkeypatch):
        # A bet shown for tomorrow is a published bet, recorded at the price that was
        # there when it was shown. The alternative is a card nobody is accountable for.
        install(monkeypatch, [row(fid="f1", hours=30, book=1.91)])
        share(db, monkeypatch, days=3)
        assert db.picks.docs[0]["date"] == today_of(30)
        assert db.picks.docs[0]["odds"] == 1.91

    def test_an_evening_run_redraws_today_even_though_it_has_kicked_off(self, db, monkeypatch):
        """THE ONE THAT WOULD HIDE THE DAY'S RESULTS. By evening today's games no longer
        qualify — they have kicked off — so a look-ahead that only asked the shortlist
        would skip today and post tomorrow's card instead of the results."""
        install(monkeypatch, [row(fid="f1", hours=4)])
        share(db, monkeypatch)                       # morning: today is frozen
        db.picks.docs[0]["status"] = settlement.WON
        install(monkeypatch, [row(fid="f2", hours=30)])   # evening: only tomorrow qualifies
        out = share(db, monkeypatch, days=3)
        assert [c["day"] for c in out["cards"]] == [today_of(4)]
        assert out["cards"][0]["summary"]["won"] == 1

    def test_a_settled_card_carries_the_units_it_actually_won(self, db, monkeypatch):
        install(monkeypatch, [row(book=1.95)])
        share(db, monkeypatch)
        db.picks.docs[0]["status"] = settlement.WON
        out = share(db, monkeypatch)
        card = out["cards"][0]
        assert card["rows"][0]["profit"] == 0.95
        assert card["summary"]["won"] == 1 and card["summary"]["profit"] == 0.95

    def test_and_a_void_returns_the_stake_rather_than_counting_as_a_win(self, db, monkeypatch):
        install(monkeypatch, [row(key="total_over_9")])
        share(db, monkeypatch)
        db.picks.docs[0]["status"] = settlement.VOID
        card = share(db, monkeypatch)["cards"][0]
        assert card["summary"]["void"] == 1
        assert card["summary"]["won"] == 0 and card["summary"]["profit"] == 0.0


class TestABetYouBackedYourselfReachesTheCard:
    """THE ONE THAT SENT A CARD WITH A BET MISSING FROM IT.

    The card read `signal: "value"` alone — the model's own selection — so a bet taken at
    a price the model never saw, because it was never typed in or because the model rated
    it short, did not exist as far as the card was concerned. POST /api/picks exists
    precisely so "the site's record is the record you SELL", and the card is the place
    that record is published.
    """

    def test_a_hand_logged_pick_appears_beside_the_models_own(self, db, monkeypatch):
        install(monkeypatch, [row(fid="f1")])
        share(db, monkeypatch)                      # the model's pick is frozen
        db.picks.docs.append({
            "pick_id": "p1", "auto": False, "signal": "manual", "selected_by": "manual",
            "date": today_of(4), "home": "Eldense", "away": "Albacete", "team": "Eldense",
            "line": 5, "odds": 1.83, "status": settlement.PENDING,
            "kickoff": iso(6), "league_id": "esp-2", "league_name": "Segunda",
        })
        out = share(db, monkeypatch)
        teams = [r.get("team") for r in out["cards"][0]["rows"]]
        assert "Eldense" in teams
        assert out["cards"][0]["summary"]["picks"] == 2

    def test_and_it_counts_in_the_day_s_units_once_it_settles(self, db, monkeypatch):
        install(monkeypatch, [])
        db.picks.docs.append({
            "pick_id": "p1", "auto": False, "signal": "manual", "date": today_of(4),
            "home": "Eldense", "away": "Albacete", "team": "Eldense", "line": 5,
            "odds": 1.83, "status": settlement.WON, "kickoff": iso(6),
        })
        out = share(db, monkeypatch)
        assert out["cards"][0]["summary"]["won"] == 1
        assert out["cards"][0]["summary"]["profit"] == 0.83

    def test_a_pick_with_no_price_is_still_not_a_bet_this_card_reports(self, db, monkeypatch):
        # cardFrom drops rows without odds. The backend hands it over either way; the
        # decision about what may be published belongs in one place, not two.
        install(monkeypatch, [])
        db.picks.docs.append({
            "pick_id": "p1", "auto": False, "signal": "manual", "date": today_of(4),
            "home": "Eldense", "away": "Albacete", "team": "Eldense", "line": 5,
            "odds": None, "status": settlement.PENDING, "kickoff": iso(6),
        })
        out = share(db, monkeypatch)
        assert len(out["cards"][0]["rows"]) == 1
        assert out["cards"][0]["rows"][0]["odds"] is None


class TestNothingIsPostedThatCannotBeGraded:
    """Everything posting_rungs emits must be freezable, and say which bet it is.

    THE BUG THIS PINS. Widening the ladder (#374) added `home_under` / `away_under` /
    `total_under` and `both` to build_markets. posting_rungs grouped by whatever `group`
    it was handed, so those competed for a side's slot — and because unders beat overs on
    EV whenever the model's lambda sits under the book's, they usually won.

    Two things then went wrong at once. value_angles names anything that is not
    home/away/total "Match total" and renders every rung as "N+", so `total_under_7` was
    published as "Match total 7+" — the opposite bet. And value_pick_market refuses every
    non-over key, so the claim could never be frozen: it went out, and was then missing
    from the results board for ever.

    Seven of the ten angles in the free-channel preview on 2026-12-07 were unders written
    as overs. These tests are the pair of locks: the posting rule drops the group, and the
    mapping that the ledger actually uses is what decides which groups those are.
    """

    @staticmethod
    def _rung(group, line, odds, ev):
        return {"key": f"{group}_{'under' if group.endswith('_under') else 'over'}_{line}",
                "group": group, "line": line, "book_odds": odds, "ev": ev,
                "fair_odds": 1.40, "prob": 70.0}

    def test_an_under_never_reaches_a_post_however_big_its_edge(self):
        # The real Iraklis ladder: every over negative, every under hugely positive.
        rungs = [self._rung("home", 2.5, 1.27, -45.2),
                 self._rung("home", 3.5, 1.73, -58.1),
                 self._rung("home_under", 2.5, 3.21, 82.5),
                 self._rung("total_under", 6.5, 2.80, 79.7),
                 self._rung("both", 3.5, 2.50, 40.0)]
        picks = bot_cards.posting_rungs(rungs, min_ev=5.0)
        assert [p["group"] for p in picks] == [], (
            "an ungradeable group cleared the posting rule: "
            f"{[p['group'] for p in picks]}")

    def test_an_under_does_not_take_the_slot_its_own_over_would_have_used(self):
        # Dropping the group AFTER the per-side pick would let the under win the slot and
        # then be discarded, posting nothing where a sound over was available.
        rungs = [self._rung("total", 8.5, 1.84, 12.0),
                 self._rung("total_under", 6.5, 2.80, 79.7)]
        picks = bot_cards.posting_rungs(rungs, min_ev=5.0)
        assert [(p["group"], p["line"]) for p in picks] == [("total", 8.5)]

    def test_every_group_that_can_be_posted_can_also_be_frozen(self):
        # The invariant, stated against the two functions themselves rather than a list
        # copied from either: if the ledger cannot write it down, it cannot be posted.
        for group in bot_cards.POSTABLE_GROUPS:
            direction = "under" if group.endswith("_under") else "over"
            key = f"{group}_{direction}_4.5"
            mapped = server.value_pick_market(key, "Home FC", "Away FC")
            assert mapped is not None, f"{group} is postable but cannot be frozen"
            # And it has to survive the grader, not just the mapping.
            graded, err = settlement.grade_pick(mapped, 6, 3)
            assert err is None, f"{group} maps to something settlement rejects: {err}"
            assert graded in (settlement.WON, settlement.LOST, settlement.VOID)

    def test_a_posted_total_is_named_as_a_total_and_a_team_as_the_team(self):
        rows = bot_cards.value_rows([{
            "status": "ok", "fixture_id": "f1", "home_name": "Crawley Town",
            "away_name": "Newport County", "date": "2026-12-12T15:00:00+00:00",
            "odds_source": "api",
            "ladder": [self._rung("home", 4.5, 1.90, 20.0),
                       self._rung("total", 9.5, 1.95, 15.0),
                       self._rung("total_under", 7.5, 3.75, 63.1)],
        }], min_ev=5.0)
        subjects = {r["subject"] for r in rows if r.get("ev") is not None}
        assert subjects == {"Crawley Town", "Match total"}
        # The under's line must appear nowhere: 8+ was what it used to be published as.
        assert all(r["line"] != 8 for r in rows)


class TestACardRungSettlesAsTheCardPrintedIt:
    """The card prints "N+" and the ledger stores a handle. These have to mean the same
    bet, and they are produced by different modules — daily_card.plus_line for the post,
    server.value_pick_market for the row — so nothing but a test crossing both would catch
    one of them being half a corner out. A card rung that settles a line low turns losers
    into winners on a published record.
    """

    def _logged(self, market_key, home="Göztepe", away="Trabzonspor"):
        """What the endpoint stores for a rung, and what the card prints for it."""
        line = float(market_key.rsplit("_", 1)[-1])
        printed = daily_card.plus_line({"line": line})
        return server.value_pick_market(market_key, home, away), printed

    def test_a_team_rung_lands_at_the_number_on_the_card(self):
        m, printed = self._logged("home_over_4.5")
        assert printed == 5                       # the post reads "5+ Göztepe"
        assert settlement.grade_pick(m, 5, 0)[0] == settlement.WON
        assert settlement.grade_pick(m, 4, 0)[0] == settlement.LOST

    def test_a_match_total_lands_at_the_number_on_the_card(self):
        m, printed = self._logged("total_over_9.5")
        assert printed == 10                      # the post reads "10+ Match total"
        # The two sides summed, and the line is a half so it cannot push.
        assert settlement.grade_pick(m, 6, 4)[0] == settlement.WON
        assert settlement.grade_pick(m, 5, 4)[0] == settlement.LOST

    def test_every_group_the_card_posts_grades_at_its_printed_number(self):
        for key in ("home_over_3.5", "home_over_6.5", "away_over_4.5",
                    "total_over_8.5", "total_over_11.5"):
            m, printed = self._logged(key)
            assert m is not None, key
            # Split the printed total between the sides so a team rung and a total rung
            # are each given exactly `printed` of what they are graded on.
            at = settlement.grade_pick(m, printed, 0)[0]
            below = settlement.grade_pick(m, printed - 1, 0)[0]
            assert (at, below) == (settlement.WON, settlement.LOST), key

    def test_the_cards_price_band_is_read_from_daily_card_not_restated(self):
        # The endpoint refuses a rung outside the card's own band, so if the ceiling moves
        # the ledger follows it. Stated here because a hard-coded 2.50 in server.py would
        # silently keep logging rungs the card had stopped printing.
        assert daily_card.MIN_ODDS == 1.60
        assert daily_card.MAX_ODDS == 2.50
