"""The +EV board as a calendar feed.

PARSED, NOT PATTERN-MATCHED. A hand-rolled ICS file fails silently — a client that
dislikes the folding, the escaping or the line endings shows an empty calendar and reports
nothing anywhere, to anybody. String assertions over the output would pass happily on a
file no calendar on earth can read, so these put it through a real implementation and read
the events back out. That is the only check that answers the question being asked.

The failures worth pinning are the quiet ones:

  · a line folded mid-character, which only ever happens to clubs with accents
  · a comma in a club name silently starting a new value
  · an event for a game that has already kicked off, which is a bet somebody might take
  · the UID moving when a game is re-priced, leaving yesterday's angle behind as a second
    entry on the same kick-off
"""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import icalendar                                        # noqa: E402
import icsfeed                                          # noqa: E402

SITE = "https://thecornermodel.com"


def row(**over):
    base = {
        "fixture_id": "f1",
        "date": "2026-12-06T15:00:00+00:00",
        "priced_at": "2026-12-02T10:00:00+00:00",
        "home_name": "Sheffield Wednesday", "away_name": "Oxford United",
        "league_name": "Championship",
        "best": {"key": "home_over_4.5", "book_odds": 1.73, "fair_odds": 1.59,
                 "ev": 8.8, "book": "bet365"},
        "alternatives": [],
    }
    base.update(over)
    return base


def parse(rows):
    return icalendar.Calendar.from_ical(icsfeed.build(rows, site_url=SITE))


def events(rows):
    return list(parse(rows).walk("VEVENT"))


class TestItIsAReadableCalendar:
    def test_a_real_parser_accepts_it(self):
        cal = parse([row()])
        assert str(cal.get("prodid")) == icsfeed.PRODID
        assert str(cal.get("version")) == "2.0"

    def test_the_file_uses_crlf_throughout(self):
        """RFC 5545 requires it, and a feed with bare newlines is accepted by some
        clients and silently rejected by others."""
        out = icsfeed.build([row()], site_url=SITE)
        assert "\n" not in out.replace("\r\n", ""), "a bare newline got in"
        assert out.endswith("\r\n")

    def test_no_content_line_exceeds_75_octets(self):
        long_name = "Wolverhampton Wanderers Reserves and Academy Development XI"
        out = icsfeed.build([row(home_name=long_name)], site_url=SITE)
        over = [ln for ln in out.split("\r\n") if len(ln.encode("utf-8")) > 75]
        assert not over, over

    def test_folding_never_splits_a_character(self):
        """OCTETS, NOT CHARACTERS. A line split mid-character produces a file the client
        rejects with no useful error, and it would only ever happen to the clubs with
        accents in their names — so it would ship."""
        name = "Borussia Mönchengladbach Fußball-Club Köln Zürich Malmö"
        out = icsfeed.build([row(home_name=name, away_name="Åtvidabergs FF")], site_url=SITE)
        out.encode("utf-8").decode("utf-8")              # would raise on a bad split
        [e] = events([row(home_name=name, away_name="Åtvidabergs FF")])
        assert name in str(e["DESCRIPTION"])


class TestEscaping:
    def test_commas_and_semicolons_survive_the_round_trip(self):
        """Unescaped, a comma in a club name starts a new value and the description
        after it disappears."""
        [e] = events([row(home_name="Côte d'Or, FC", away_name="A;B")])
        assert "Côte d'Or, FC v A;B" in str(e["DESCRIPTION"])

    def test_a_backslash_is_escaped_before_anything_else(self):
        """Escaping commas first would turn a literal backslash into a broken escape."""
        [e] = events([row(home_name="Back\\slash United")])
        assert "Back\\slash United" in str(e["DESCRIPTION"])


class TestWhichRowsBecomeEvents:
    def test_a_priced_upcoming_row_does(self):
        assert len(events([row()])) == 1

    def test_a_row_carrying_a_status_does_not(self):
        """kicked_off, no_fixture and outside_window all arrive this way. An event for a
        game that has started is worse than no event — it is a bet somebody might take."""
        for status in ("kicked_off", "no_fixture", "outside_window"):
            assert events([row(status=status)]) == [], status

    def test_a_row_with_no_book_price_does_not(self):
        """The model's own opinion is not a bet. Without a price there is nothing to take
        and nothing to put in the title."""
        assert events([row(best={"key": "home_over_4.5", "fair_odds": 1.59, "ev": 8.8})]) == []
        assert events([row(best={"key": "home_over_4.5", "book_odds": None})]) == []

    def test_a_row_with_an_unreadable_kickoff_does_not(self):
        """An event at the wrong time is acted on. Silence is the safe failure."""
        assert events([row(date=None)]) == []
        assert events([row(date="not a date")]) == []

    def test_the_good_rows_survive_a_bad_one_beside_them(self):
        assert len(events([row(fixture_id="a"), row(fixture_id="b", status="kicked_off"),
                           row(fixture_id="c")])) == 2


class TestTheEventItself:
    def test_the_title_leads_with_the_bet_and_the_price(self):
        """A calendar row is read in a list two words wide, so it has to survive being
        cut off — the bet and the price come before the edge."""
        [e] = events([row()])
        assert str(e["SUMMARY"]) == "Sheffield Wednesday 5+ corners @ 1.73 (+9%)"

    def test_an_over_line_is_written_as_the_rung_above_it(self):
        """4.5 or more is how a bookmaker writes it; 5+ is how everybody says it."""
        assert icsfeed.market_phrase("home_over_4.5", "Wed", "Oxford") == "Wed 5+ corners"
        assert icsfeed.market_phrase("away_over_5.5", "Wed", "Oxford") == "Oxford 6+ corners"
        assert icsfeed.market_phrase("total_over_9.5", "Wed", "Oxford") == "Match 10+ corners"

    def test_an_unrecognised_market_key_yields_no_phrase_rather_than_a_guess(self):
        for key in ("", None, "nonsense", "home_over_", "corners_over_4.5"):
            assert icsfeed.market_phrase(key, "A", "B") == "", key

    def test_the_block_covers_the_whole_game(self):
        [e] = events([row()])
        start, end = e.decoded("DTSTART"), e.decoded("DTEND")
        assert start == datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
        assert (end - start).total_seconds() / 60 == icsfeed.MATCH_MINUTES

    def test_times_are_utc_and_no_vtimezone_is_shipped(self):
        """A hand-written VTIMEZONE that disagrees with the client's own database is the
        classic way to put a game an hour out for half the year."""
        out = icsfeed.build([row()], site_url=SITE)
        assert "BEGIN:VTIMEZONE" not in out
        assert "DTSTART:20261206T150000Z" in out

    def test_it_does_not_mark_the_afternoon_busy(self):
        """Three Saturday kick-offs marked BUSY would block out somebody's afternoon and
        make the feed a nuisance to keep subscribed."""
        [e] = events([row()])
        assert str(e["TRANSP"]) == "TRANSPARENT"

    def test_the_other_angles_on_the_game_are_kept(self):
        """They are the reason this is one event per game rather than one per angle —
        dropping them would lose them entirely."""
        [e] = events([row(alternatives=[
            {"key": "total_over_9.5", "book_odds": 1.90, "ev": 4.2},
            {"key": "away_over_4.5", "book_odds": 2.05, "ev": 6.0}])])
        desc = str(e["DESCRIPTION"])
        assert "Match 10+ corners at 1.9" in desc
        assert "Oxford United 5+ corners at 2.05" in desc

    def test_an_alternative_with_no_price_is_left_out(self):
        [e] = events([row(alternatives=[{"key": "total_over_9.5", "ev": 4.2}])])
        assert "Also priced" not in str(e["DESCRIPTION"])

    def test_every_entry_carries_the_gambling_notice(self):
        """A calendar is read months later, out of the context of the site and its
        footer."""
        [e] = events([row()])
        assert "begambleaware.org" in str(e["DESCRIPTION"])
        assert "18+" in str(e["DESCRIPTION"])


class TestUpdatesReplaceRatherThanDuplicate:
    def test_the_uid_is_the_fixture_not_the_angle(self):
        """Re-pricing a game must update its event in place. Keying the UID on the market
        would leave yesterday's angle behind as a second entry on the same kick-off."""
        a = events([row()])[0]["UID"]
        b = events([row(best={"key": "total_over_9.5", "book_odds": 1.9, "ev": 3.0})])[0]["UID"]
        assert str(a) == str(b) == "ev-f1@thecornermodel.com"

    def test_two_fixtures_never_share_a_uid(self):
        got = {str(e["UID"]) for e in events([row(fixture_id="a"), row(fixture_id="b")])}
        assert len(got) == 2

    def test_the_sequence_rises_when_the_row_is_re_priced(self):
        earlier = events([row(priced_at="2026-12-02T10:00:00+00:00")])[0]
        later = events([row(priced_at="2026-12-02T11:00:00+00:00")])[0]
        assert int(later["SEQUENCE"]) > int(earlier["SEQUENCE"])

    def test_an_unstamped_row_does_not_claim_a_revision(self):
        """Rows entered before priced_at existed come back as 0 rather than as 'changed',
        which would mark every event modified on every poll."""
        assert int(events([row(priced_at=None)])[0]["SEQUENCE"]) == 0


class TestTheFeedSecret:
    def test_a_token_is_long_and_never_repeats(self):
        """It is the only thing between a URL and the paid board."""
        tokens = {icsfeed.feed_token() for _ in range(50)}
        assert len(tokens) == 50
        assert all(len(t) >= 40 for t in tokens)

    def test_the_fingerprint_does_not_contain_the_token(self):
        """A feed URL in a log is the paid product in a log, and logs get pasted into
        support threads."""
        token = icsfeed.feed_token()
        print_safe = icsfeed.token_fingerprint(token)
        assert token not in print_safe
        assert len(print_safe) == 12
        assert icsfeed.token_fingerprint(token) == print_safe       # stable


class TestAnEmptyBoard:
    def test_it_is_still_a_valid_calendar(self):
        """A quiet day must leave a subscriber with an empty calendar, not a broken feed
        their client stops refreshing."""
        cal = parse([])
        assert cal.walk("VEVENT") == []
        assert str(cal.get("prodid")) == icsfeed.PRODID

    def test_none_is_treated_as_empty(self):
        assert icsfeed.build(None).startswith("BEGIN:VCALENDAR")
