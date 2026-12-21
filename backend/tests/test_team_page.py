"""What a team page says is coming up.

The page's whole point is "what else has this side got on", so the fixture window is the
part worth pinning. Three ways it can go wrong and each one looks plausible on screen:
a kick-off that will not parse placed at the top of the list, a stored date with no
timezone shifted by the container's offset, and an opponent resolved from the wrong end
of the fixture so every away game names the side itself.

server.py cannot be imported in this container — pymongo pulls in cryptography, which
panics — so the helper comes from a source slice, as test_my_teams does.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
HORIZON = NOW + timedelta(days=45)


def _load():
    with open(os.path.join(HERE, "server.py")) as fh:
        src = fh.read()
    ns = {"datetime": datetime, "timezone": timezone, "timedelta": timedelta}
    start = src.index("def _upcoming_for_team(")
    body = src[start:src.index("@api_router.", start)]
    exec(compile(body, "sliced:team_page", "exec"), ns)
    return ns["_upcoming_for_team"]


upcoming = _load()


def fx(fid, date, home_id="us", away_id="them",
       home_name="Brann", away_name="Aalesund", **kw):
    row = {"fixture_id": fid, "date": date, "home_team_id": home_id,
           "away_team_id": away_id, "home_name": home_name, "away_name": away_name}
    row.update(kw)
    return row


def test_keeps_only_fixtures_inside_the_window():
    rows = [
        fx("past", "2026-12-01T18:00:00+00:00"),
        fx("soon", "2026-12-20T18:00:00+00:00"),
        fx("far", "2027-03-01T18:00:00+00:00"),
    ]
    assert [f["fixture_id"] for f in upcoming(rows, "us", NOW, HORIZON)] == ["soon"]


def test_sorted_soonest_first():
    rows = [
        fx("c", "2026-12-28T18:00:00+00:00"),
        fx("a", "2026-12-18T18:00:00+00:00"),
        fx("b", "2026-12-22T18:00:00+00:00"),
    ]
    assert [f["fixture_id"] for f in upcoming(rows, "us", NOW, HORIZON)] == ["a", "b", "c"]


def test_an_unparseable_date_is_dropped_not_placed_first():
    # The failure that matters: a row with no usable kick-off defaulted to now sits at the
    # top of "next up" and reads as the most imminent game on the page.
    rows = [fx("junk", "not a date"), fx("ok", "2026-12-20T18:00:00+00:00"),
            fx("empty", None)]
    assert [f["fixture_id"] for f in upcoming(rows, "us", NOW, HORIZON)] == ["ok"]


def test_naive_dates_are_read_as_utc():
    # sync writes them without an offset. Read as local they move by the container's
    # offset, which silently drops games at either edge of the window.
    rows = [fx("naive", "2026-12-20T18:00:00")]
    got = upcoming(rows, "us", NOW, HORIZON)
    assert [f["fixture_id"] for f in got] == ["naive"]


def test_z_suffix_parses():
    rows = [fx("zed", "2026-12-20T18:00:00Z")]
    assert len(upcoming(rows, "us", NOW, HORIZON)) == 1


def test_opponent_comes_from_the_other_end():
    rows = [
        fx("h", "2026-12-18T18:00:00+00:00", home_id="us", away_id="them",
           home_name="Brann", away_name="Aalesund"),
        fx("a", "2026-12-19T18:00:00+00:00", home_id="them", away_id="us",
           home_name="Aalesund", away_name="Brann"),
    ]
    got = {f["fixture_id"]: f for f in upcoming(rows, "us", NOW, HORIZON)}
    assert got["h"]["is_home"] is True
    assert got["h"]["opponent"] == "Aalesund"
    assert got["h"]["opponent_id"] == "them"
    assert got["a"]["is_home"] is False
    assert got["a"]["opponent"] == "Aalesund"
    assert got["a"]["opponent_id"] == "them"


def test_missing_opponent_id_is_none_not_an_error():
    # Older fixture documents predate team ids; the page renders the name without a link
    # rather than refusing the row.
    rows = [fx("x", "2026-12-18T18:00:00+00:00")]
    rows[0].pop("away_team_id")
    got = upcoming(rows, "us", NOW, HORIZON)
    assert got[0]["opponent_id"] is None
    assert got[0]["opponent"] == "Aalesund"


def test_a_fixture_exactly_on_each_edge_is_kept():
    rows = [fx("start", NOW.isoformat()), fx("end", HORIZON.isoformat())]
    assert len(upcoming(rows, "us", NOW, HORIZON)) == 2


def test_no_rows_is_an_empty_list_not_a_failure():
    # A side between seasons, or one whose league stopped syncing, is a real answer.
    assert upcoming([], "us", NOW, HORIZON) == []
    assert upcoming(None, "us", NOW, HORIZON) == []
