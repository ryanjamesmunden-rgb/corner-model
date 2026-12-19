"""What a league page says is coming up.

The league page's own helper, which is NOT the team page's: a team page already knows
whose page it is and so names one opponent, while a league page has no such side and has
to carry both. The window handling is the same in both and is pinned here as well, because
the two were written apart and a fix to one does not reach the other.

server.py cannot be imported in this container — pymongo pulls in cryptography, which
panics — so the helper comes from a source slice, as test_team_page does.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
HORIZON = NOW + timedelta(days=14)


def _load():
    with open(os.path.join(HERE, "server.py")) as fh:
        src = fh.read()
    ns = {"datetime": datetime, "timezone": timezone, "timedelta": timedelta}
    start = src.index("def _upcoming_in_league(")
    body = src[start:src.index("@api_router.", start)]
    exec(compile(body, "sliced:league_page", "exec"), ns)
    return ns["_upcoming_in_league"]


upcoming = _load()


def fx(fid, date, home_name="Brann", away_name="Aalesund",
       home_id="brann", away_id="aalesund", **kw):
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
    assert [f["fixture_id"] for f in upcoming(rows, NOW, HORIZON)] == ["soon"]


def test_sorted_soonest_first():
    rows = [
        fx("c", "2026-12-26T18:00:00+00:00"),
        fx("a", "2026-12-18T18:00:00+00:00"),
        fx("b", "2026-12-22T18:00:00+00:00"),
    ]
    assert [f["fixture_id"] for f in upcoming(rows, NOW, HORIZON)] == ["a", "b", "c"]


def test_an_unparseable_date_is_dropped_not_placed_first():
    # Same failure as on the team page: a row with no usable kick-off defaulted to now
    # sits at the top of a list headed "next up" and reads as the most imminent game.
    rows = [fx("junk", "not a date"), fx("ok", "2026-12-20T18:00:00+00:00"),
            fx("empty", None)]
    assert [f["fixture_id"] for f in upcoming(rows, NOW, HORIZON)] == ["ok"]


def test_naive_dates_are_read_as_utc():
    rows = [fx("naive", "2026-12-20T18:00:00")]
    assert [f["fixture_id"] for f in upcoming(rows, NOW, HORIZON)] == ["naive"]


def test_z_suffix_parses():
    assert len(upcoming([fx("zed", "2026-12-20T18:00:00Z")], NOW, HORIZON)) == 1


def test_both_sides_are_named_and_neither_is_dropped():
    # THE DIFFERENCE FROM THE TEAM PAGE. There is no "us" here, so a row that carried only
    # one side would render a league fixture as half a match.
    got = upcoming([fx("m", "2026-12-18T18:00:00+00:00")], NOW, HORIZON)[0]
    assert got["home_name"] == "Brann"
    assert got["away_name"] == "Aalesund"
    assert got["home_team_id"] == "brann"
    assert got["away_team_id"] == "aalesund"


def test_missing_team_ids_are_none_not_an_error():
    # Older fixture documents predate team ids; the page renders the name as plain text
    # rather than refusing the row.
    row = fx("x", "2026-12-18T18:00:00+00:00")
    row.pop("away_team_id")
    got = upcoming([row], NOW, HORIZON)[0]
    assert got["away_team_id"] is None
    assert got["away_name"] == "Aalesund"


def test_missing_names_are_empty_strings_not_none():
    # The page joins these into "A v B"; None would print the word "None" as a team.
    row = fx("x", "2026-12-18T18:00:00+00:00")
    row["home_name"] = None
    row.pop("away_name")
    got = upcoming([row], NOW, HORIZON)[0]
    assert got["home_name"] == ""
    assert got["away_name"] == ""


def test_round_is_carried_through():
    rows = [fx("r", "2026-12-18T18:00:00+00:00", round="Regular Season - 18")]
    assert upcoming(rows, NOW, HORIZON)[0]["round"] == "Regular Season - 18"


def test_a_fixture_exactly_on_each_edge_is_kept():
    rows = [fx("start", NOW.isoformat()), fx("end", HORIZON.isoformat())]
    assert len(upcoming(rows, NOW, HORIZON)) == 2


def test_no_rows_is_an_empty_list_not_a_failure():
    # A competition between seasons, or one added to the metadata but not yet synced.
    assert upcoming([], NOW, HORIZON) == []
    assert upcoming(None, NOW, HORIZON) == []
