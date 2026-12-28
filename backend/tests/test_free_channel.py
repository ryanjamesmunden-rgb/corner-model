"""The free channel: every EV+ bet at 1.60 or more, staked by the edge, settled in public.

Driven through the real endpoints with a fake db and a fake Telegram, so the send, the
record it writes and the results post that reads it back are tested as one loop.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")

import server  # noqa: E402
import telegram_bot  # noqa: E402


def run(coro):
    # Not asyncio.run: it clears the thread's event loop on exit, which breaks later
    # tests in the same worker that call asyncio.get_event_loop().
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class Cursor:
    def __init__(self, docs):
        self.docs = docs

    async def to_list(self, n):
        return list(self.docs)[:n]


def _match(doc, q):
    for k, v in (q or {}).items():
        if isinstance(v, dict) and "$in" in v:
            if doc.get(k) not in v["$in"]:
                return False
        elif doc.get(k) != v:
            return False
    return True


class Coll:
    def __init__(self, docs=None):
        self.docs = {d.get("_id", i): d for i, d in enumerate(docs or [])}

    def find(self, q=None, proj=None):
        return Cursor([{k: v for k, v in d.items() if k != "_id" or not proj}
                       for d in self.docs.values() if _match(d, q)])

    async def update_one(self, q, upd, upsert=False):
        _id = q["_id"]
        d = self.docs.get(_id)
        if d is None:
            d = {"_id": _id, **upd.get("$setOnInsert", {})}
            self.docs[_id] = d
        d.update(upd.get("$set", {}))


class DB:
    def __init__(self, teams):
        self.bot_value_sent = Coll()
        self.free_picks = Coll()
        self.teams = Coll(teams)


def rung(group, line, odds, ev):
    return {"group": group, "key": f"{group}_over_{line}", "line": line,
            "book_odds": odds, "fair_odds": round(odds / (1 + ev / 100), 2),
            "prob": 60.0, "ev": ev}


LADDER = [rung("home", 3.5, 1.45, 8.0),    # under 1.60: never sent
          rung("home", 4.5, 1.70, 7.0),    # THE free line
          rung("home", 5.5, 2.40, 12.0),   # longer, bigger EV: not a second bet
          rung("home", 7.5, 10.0, 30.0)]

BOARD = [{"status": "ok", "fixture_id": "fx1", "home_name": "Reading",
          "away_name": "Hull", "home_team_id": "rea", "away_team_id": "hul",
          "league_id": "eng-l1", "league_name": "League One",
          "date": "2026-11-11T19:45:00+00:00", "odds_source": "api",
          "best": LADDER[3], "alternatives": LADDER[:3], "ladder": LADDER}]


@pytest.fixture
def env(monkeypatch):
    teams = [{"_id": "rea", "team_id": "rea", "real_matches": [
        {"opponent": "Hull", "date": "2026-11-11", "corners_for": 6, "corners_against": 3}]}]
    fake = DB(teams)
    sent = []

    async def board(**kw):
        return BOARD

    async def send(chat, text):
        sent.append((chat, text))
        return True

    monkeypatch.setattr(server, "db", fake)
    monkeypatch.setattr(server, "value_board", board)
    monkeypatch.setattr(server, "_check_tools_token", lambda token: None)
    monkeypatch.setattr(telegram_bot, "send", send)
    monkeypatch.setattr(telegram_bot, "FREE_CHAT_ID", "-100free")
    real_day = server.value_pick_day
    monkeypatch.setattr(server, "value_pick_day",
                        lambda when=None: real_day(when) if when else "2026-11-11")
    return fake, sent


def test_free_send_posts_the_lowest_line_at_1_60_with_a_stake(env):
    fake, sent = env
    out = run(server.telegram_value(token="t", to="free"))
    assert out["sent"] and sent[0][0] == "-100free"
    text = sent[0][1]
    assert "Reading 5+ @ 1.70" in text and "💸 suggested stake 1.25u" in text
    assert "1u = 1% of your betting bank" in text
    assert "4+" not in text and "6+" not in text and "8+" not in text
    assert list(fake.free_picks.docs) == ["fx1:home_over_4.5"]
    assert list(fake.bot_value_sent.docs) == ["free:fx1:home_over_4.5"]


def test_the_free_channel_does_not_repeat_itself(env):
    fake, sent = env
    run(server.telegram_value(token="t", to="free"))
    out = run(server.telegram_value(token="t", to="free"))
    assert len(sent) == 1 and out["new"] == 0


def test_a_send_to_the_owner_does_not_silence_the_free_channel(env, monkeypatch):
    fake, sent = env
    monkeypatch.setattr(telegram_bot, "OWNER_CHAT_ID", "-1owner")
    run(server.telegram_value(token="t", to="owner"))
    run(server.telegram_value(token="t", to="free"))
    assert [c for c, _ in sent] == ["-1owner", "-100free"]


def test_results_settle_from_corners_and_post_the_running_total(env):
    fake, sent = env
    run(server.telegram_value(token="t", to="free"))
    out = run(server.telegram_free_results(token="t", day="2026-11-11"))
    assert out["sent"] and out["bets"] == 1
    text = sent[-1][1]
    assert "✅ Reading 5+ team @ 1.70: +0.88u" in text
    assert "1W-0L" in text
    assert out["all_time"]["units"] == pytest.approx(0.875, abs=0.01)
    assert out["all_time"]["roi"] == pytest.approx(70.0, abs=0.5)


def test_a_day_with_no_bets_posts_nothing(env):
    fake, sent = env
    out = run(server.telegram_free_results(token="t", day="2026-11-01"))
    assert out["sent"] is False and sent == []


def test_an_unknown_destination_is_refused(env):
    with pytest.raises(server.HTTPException):
        run(server.telegram_value(token="t", to="everyone"))


def test_the_channel_can_be_set_without_typing_the_at():
    ref = telegram_bot._chat_ref
    assert ref("TCMevPLUS") == "@TCMevPLUS"
    assert ref("@TCMevPLUS") == "@TCMevPLUS"
    assert ref("https://t.me/TCMevPLUS") == "@TCMevPLUS"
    assert ref("t.me/TCMevPLUS/") == "@TCMevPLUS"
    assert ref(" -1001234567890 ") == "-1001234567890"
    assert ref("987654321") == "987654321"
    assert ref("") == ""


# --- three a day, one line a game, no match totals ---------------------------------------

def game(n, ladder, date="2026-11-11T19:45:00+00:00"):
    return {**BOARD[0], "fixture_id": n, "home_name": f"H{n}", "away_name": f"A{n}",
            "date": date, "best": ladder[0], "alternatives": [], "ladder": ladder}


def boards(monkeypatch, rows):
    async def board(**kw):
        return rows
    monkeypatch.setattr(server, "value_board", board)


def test_a_busy_day_posts_the_best_three_games(env, monkeypatch):
    fake, sent = env
    boards(monkeypatch, [game(f"g{e}", [rung("home", 4.5, 2.0, float(e))])
                         for e in (6, 20, 10, 30, 15)])
    out = run(server.telegram_value(token="t", to="free"))
    assert out["in_message"] == 3 and out["clearing_floor"] == 5
    assert {d["fixture_id"] for d in fake.free_picks.docs.values()} == {"g30", "g20", "g15"}


def test_three_a_day_is_not_three_a_run(env, monkeypatch):
    fake, sent = env
    boards(monkeypatch, [game(f"a{i}", [rung("home", 4.5, 2.0, 10.0)]) for i in range(2)])
    run(server.telegram_value(token="t", to="free"))
    # Both have kicked off and left the board; they still hold two of the three slots.
    boards(monkeypatch, [game(f"b{i}", [rung("home", 4.5, 2.0, 40.0)]) for i in range(4)])
    out = run(server.telegram_value(token="t", to="free"))
    assert out["slots_taken"] == 2 and out["in_message"] == 1
    out = run(server.telegram_value(token="t", to="free"))
    assert out["new"] == 0 and len(sent) == 2 and len(fake.free_picks.docs) == 3


def test_a_game_gets_one_line_even_when_the_price_moves(env, monkeypatch):
    fake, sent = env
    boards(monkeypatch, [game("g", [rung("home", 4.5, 1.7, 10.0), rung("away", 3.5, 1.7, 8.0)])])
    run(server.telegram_value(token="t", to="free"))
    assert list(fake.free_picks.docs) == ["g:home_over_4.5"]
    boards(monkeypatch, [game("g", [rung("home", 4.5, 1.5, 1.0), rung("home", 5.5, 2.2, 25.0),
                                    rung("away", 3.5, 1.9, 30.0)])])
    assert run(server.telegram_value(token="t", to="free"))["new"] == 0
    # The same bet at a better price is news, and takes no new slot.
    boards(monkeypatch, [game("g", [rung("home", 4.5, 1.9, 20.0)])])
    assert run(server.telegram_value(token="t", to="free"))["in_message"] == 1
    assert len(fake.free_picks.docs) == 1


def test_match_totals_and_other_days_are_left_out(env, monkeypatch):
    fake, sent = env
    boards(monkeypatch, [game("t", [rung("total", 9.5, 2.0, 25.0)]),
                         game("later", [rung("home", 4.5, 2.0, 25.0)],
                              date="2026-11-12T19:45:00+00:00")])
    out = run(server.telegram_value(token="t", to="free"))
    assert out["new"] == 0 and sent == []


def test_the_owner_still_sees_the_whole_board(env, monkeypatch):
    fake, sent = env
    monkeypatch.setattr(telegram_bot, "OWNER_CHAT_ID", "-1owner")
    boards(monkeypatch, [game(f"g{i}", [rung("home", 4.5, 2.0, 10.0)]) for i in range(5)])
    assert run(server.telegram_value(token="t", to="owner"))["in_message"] == 5


def test_a_price_on_the_wrong_line_cannot_lead_the_day():
    import bot_cards
    a = {"group": "home", "key": "k", "book_odds": 3.0, "fixture_id": "f", "ev": 140.0}
    assert bot_cards.daily_picks([a]) == []
    assert len(bot_cards.daily_picks([{**a, "ev": 40.0}])) == 1
