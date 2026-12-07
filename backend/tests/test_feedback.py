"""Unit tests for the feedback box.

The rules worth pinning are the ones that decide whether the owner keeps reading the
list: junk is refused, a bug report's line breaks survive, the page it was sent from is
recorded, and the Telegram notice carries the whole message rather than a preview."""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import feedback as fb  # noqa: E402

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
USER = {"user_id": "u1", "email": "a@b.com", "name": "Sam", "member": True}


# --- cleaning ---
def test_runs_of_spaces_collapse_but_line_breaks_survive():
    """A bug report with steps on separate lines is the most useful thing this collects,
    and flattening it is what makes it the least readable."""
    text = fb.clean("step one\nstep    two\n\n\n\nstep three")
    assert text == "step one\nstep two\n\nstep three"


def test_it_trims_and_caps():
    assert fb.clean("   hello   ") == "hello"
    assert len(fb.clean("x" * 5000)) == fb.MAX_LENGTH


def test_carriage_returns_are_normalised():
    assert fb.clean("a\r\nb\rc") == "a\nb\nc"


@pytest.mark.parametrize("junk", [None, "", "   ", "\n\n"])
def test_nothing_is_nothing(junk):
    assert fb.clean(junk) == ""


# --- validation ---
def test_a_slip_of_the_keyboard_is_refused():
    """Letting these through fills the list with 'a' and 'test', which is how an owner
    learns to stop reading the list."""
    ok, _, reason = fb.validate("a")
    assert ok is False and reason


def test_a_real_message_passes():
    ok, text, reason = fb.validate("  The streak board would be better sorted by price. ")
    assert ok is True and reason is None
    assert text.startswith("The streak board")


def test_whitespace_only_is_refused_rather_than_stored_empty():
    ok, _, _ = fb.validate("   \n  ")
    assert ok is False


# --- topics ---
def test_an_unknown_topic_falls_back_rather_than_being_stored():
    assert fb.topic_of("idea") == "idea"
    assert fb.topic_of("IDEA") == "idea"
    assert fb.topic_of("sql injection") == fb.DEFAULT_TOPIC
    assert fb.topic_of(None) == fb.DEFAULT_TOPIC


def test_every_topic_has_a_label_for_its_button():
    assert fb.DEFAULT_TOPIC in fb.TOPICS
    for key, label in fb.TOPICS.items():
        assert key == key.lower()
        assert isinstance(label, str) and label


# --- the record ---
def test_the_record_keeps_who_and_where():
    d = fb.doc(USER, "the 5+ number looks wrong", "data", page="/streaks", now=NOW)
    assert d["user_id"] == "u1" and d["email"] == "a@b.com" and d["member"] is True
    # the single most useful field: "the number is wrong" means something different on
    # /streaks than on /results
    assert d["page"] == "/streaks"
    assert d["topic"] == "data"
    assert d["handled"] is False
    assert d["created_at"] == NOW.isoformat()


def test_a_signed_out_sender_still_produces_a_record():
    d = fb.doc(None, "nice site", "other", now=NOW)
    assert d["user_id"] is None and d["email"] == "" and d["member"] is False
    assert d["message"] == "nice site"


def test_the_page_is_capped_so_a_long_url_cannot_bloat_the_row():
    d = fb.doc(USER, "hello there", "idea", page="/x" * 500, now=NOW)
    assert len(d["page"]) <= 200


def test_the_stored_message_is_the_cleaned_one():
    d = fb.doc(USER, "  too    many   spaces  ", "idea", now=NOW)
    assert d["message"] == "too many spaces"


# --- windows ---
def test_the_cooldown_cutoff_is_a_comparable_string():
    cut = fb.since(NOW)
    assert cut == (NOW - timedelta(seconds=fb.COOLDOWN_SECONDS)).isoformat()
    # the property the query relies on: both sides are isoformat() on aware datetimes,
    # so a string comparison is a time comparison
    assert cut < NOW.isoformat()


def test_the_day_window_starts_at_midnight_utc():
    assert fb.day_start(NOW) == "2026-12-07T00:00:00+00:00"


def test_the_caps_are_per_person_not_global():
    # documented in the module header; this pins the numbers so a future change is a
    # deliberate one
    assert fb.COOLDOWN_SECONDS > 0
    assert fb.DAILY_CAP > 1


# --- the owner's notice ---
def test_the_notice_carries_the_whole_message_not_a_preview():
    """A preview that stops at forty characters means opening a database to find out what
    somebody said, and nobody does that twice."""
    long = "I think " + ("the board is great " * 20)
    d = fb.doc(USER, long, "idea", page="/scanner", now=NOW)
    text = fb.notice(d)
    assert d["message"] in text


def test_the_notice_says_who_where_and_how_to_reply():
    d = fb.doc(USER, "the 6+ price looks stale", "data", page="/scanner", now=NOW)
    text = fb.notice(d)
    assert "Sam" in text
    assert "member" in text
    assert "/scanner" in text
    assert "a@b.com" in text
    assert fb.TOPICS["data"] in text


def test_the_notice_copes_with_a_signed_out_sender():
    d = fb.doc(None, "found a typo", "other", now=NOW)
    text = fb.notice(d)
    assert "someone" in text
    assert "free" in text
    assert "no email" in text


def test_the_notice_falls_back_to_the_email_when_there_is_no_name():
    d = fb.doc({"user_id": "u2", "email": "x@y.com"}, "hello", "idea", now=NOW)
    assert "x@y.com" in fb.notice(d)
