"""The row-level export of every board's frozen claims (/tools/board-history)."""
import asyncio
import os
import sys

import pytest
from fastapi import HTTPException

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402


class _Cursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, *a, **k):
        return self

    async def to_list(self, n):
        return list(self.docs)


class _Coll:
    def __init__(self, docs):
        self.docs = docs

    def find(self, *a, **k):
        return _Cursor(self.docs)


def _entry(team, opp, kickoff, line, odds):
    return {"team_id": team, "name": team, "opponent": opp, "kickoff": kickoff,
            "fixture_id": f"{team}-{opp}", "subject": "team", "direction": "over",
            "line": line, "book_odds": odds}


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(server, "TOOLS_TOKEN", "tok")
    snaps = {c: [] for _, _, c, _ in server.RESULT_BOARDS}
    snaps["mismatch_snapshots"] = [
        {"tag": "2026-12-01", "entries": [_entry("a", "x", "2026-12-02T15:00:00", 5, 1.8),
                                          _entry("b", "y", "2026-12-02T15:00:00", 6, None),
                                          _entry("c", "z", "2026-12-20T15:00:00", 5, 2.0)]}]

    class _DB:
        def __getitem__(self, name):
            return _Coll(snaps[name])

    monkeypatch.setattr(server, "db", _DB())

    async def teams_for(entries):
        return {"a": {}, "b": {}, "c": {}}

    def grade(entries, teams):
        res = {"a": "win", "b": "win", "c": "loss"}
        return [{**e, "result": res[e["team_id"]], "value": 7} for e in entries]

    monkeypatch.setattr(server, "_teams_for", teams_for)
    monkeypatch.setattr(server, "_grade_entries", grade)


def _run(**kw):
    kw.setdefault("token", "tok")
    return asyncio.get_event_loop().run_until_complete(server.board_history(**kw))


def test_needs_the_tools_token(fake):
    with pytest.raises(HTTPException) as e:
        _run(token="wrong")
    assert e.value.status_code == 403


def test_an_unknown_board_is_refused(fake):
    with pytest.raises(HTTPException) as e:
        _run(board="nope")
    assert e.value.status_code == 400


def test_profit_is_left_empty_for_an_unpriced_win(fake):
    out = _run(board="mismatch")
    by = {r["team_id"]: r for r in out["results"]}
    assert by["a"]["profit"] == 0.8
    assert by["b"]["profit"] is None
    assert by["c"]["profit"] == -1.0
    assert all(r["board"] == "mismatch" for r in out["results"])


def test_dates_filter_on_kickoff(fake):
    out = _run(board="mismatch", start="2026-12-10")
    assert [r["team_id"] for r in out["results"]] == ["c"]


def test_csv_has_a_header_and_a_row_per_claim(fake):
    resp = _run(board="mismatch", format="csv")
    lines = resp.body.decode().strip().splitlines()
    assert lines[0].startswith("board,kickoff")
    assert len(lines) == 4
