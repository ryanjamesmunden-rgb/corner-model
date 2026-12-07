"""Who can read the calendar feed.

THE URL IS A PASSWORD FOR THE PAID BOARD. /api/value-board is `require_member` — its own
docstring calls it "the finished product, on games that have not kicked off", and the one
board that returns nothing at all to a non-member. A calendar client cannot carry a
session, so the feed URL carries a secret instead, which makes that URL equivalent to a
credential for the product.

Everything here pins a property that a later tidy-up could remove without any test
failing and without anything looking wrong:

  · membership re-checked on every FETCH, not just when the URL was minted — otherwise a
    member who cancels in March keeps a private working copy of the board forever
  · the token never reaching a log line
  · the board itself being called rather than reimplemented, so "+EV" cannot come to mean
    two different things
"""
import inspect
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import icsfeed   # noqa: E402
import server    # noqa: E402

FEED = inspect.getsource(server.calendar_value_ics)


class TestTheFeedIsNotPublic:
    def test_a_missing_token_is_refused(self):
        assert "status_code=401" in FEED
        assert "if not token" in FEED

    def test_membership_is_checked_on_every_fetch(self):
        """THE DIFFERENCE BETWEEN A FEED AND A LEAK. Checking only at mint time would
        leave a cancelled member subscribed to the paid board indefinitely."""
        assert 'account.get("member")' in FEED
        assert "status_code=402" in FEED

    def test_the_membership_check_happens_before_the_board_is_built(self):
        """Building the board first and refusing afterwards would still be correct, and
        would still spend a full board scan on every unauthorised poll."""
        member_at = FEED.index('account.get("member")')
        board_at = FEED.index("await value_board(")
        assert member_at < board_at

    def test_it_does_not_depend_on_require_member(self):
        """Deliberate, and worth stating so nobody 'fixes' it: the caller is Google, which
        cannot sign in. The token identifies and the membership check authorises."""
        params = inspect.signature(server.calendar_value_ics).parameters
        assert "user" not in params
        assert "token" in params

    def test_minting_and_resetting_a_link_do_require_a_member(self):
        """Those hand out the credential, so they are the ordinary signed-in path."""
        for fn in (server.calendar_feed_url, server.calendar_feed_reset):
            assert "require_member" in str(inspect.signature(fn)), fn.__name__


class TestTheTokenStaysOutOfTheLogs:
    def test_the_endpoint_logs_a_fingerprint_not_the_token(self):
        """A feed URL in an access log is the paid product in an access log, and logs get
        pasted into support threads."""
        assert "icsfeed.token_fingerprint(token)" in FEED
        assert "logger.info(\"calendar: unknown feed token %s\"" in FEED

    def test_an_unknown_token_is_not_distinguished_from_a_revoked_one(self):
        """Saying which would turn the endpoint into an oracle for guessing tokens."""
        assert FEED.count("status_code=401") == 2


class TestItServesTheRealBoard:
    def test_it_calls_value_board_rather_than_rebuilding_it(self):
        """Two code paths deciding what counts as +EV is two definitions of the product,
        and the one nobody looks at is the one that goes wrong."""
        assert "await value_board(" in FEED
        assert "db.odds.find" not in FEED

    def test_a_non_list_answer_cannot_reach_the_builder(self):
        """value_board returns a dict on its `explain` path and on some empty states.
        Feeding that to icsfeed.build would iterate its keys."""
        assert "isinstance(rows, list)" in FEED

    def test_it_is_served_as_a_calendar_and_not_cached(self):
        assert "text/calendar" in FEED
        assert "no-cache" in FEED

    def test_the_same_builder_serves_the_one_off_download(self):
        """Google re-reads a subscribed feed on its own slow schedule, so the immediate
        case needs a file — but not a second definition of the file."""
        assert "download" in inspect.signature(server.calendar_value_ics).parameters
        assert "Content-Disposition" in FEED


class TestResettingALink:
    def test_the_token_is_a_stored_field_so_it_can_be_changed(self):
        """A token derived from the account id could not be revoked without changing the
        account, which is the only remedy when a feed URL is shared by accident."""
        src = inspect.getsource(server._calendar_token_for)
        assert "reset" in src and "icsfeed.feed_token()" in src
        assert "$set" in src

    def test_an_existing_token_is_reused_rather_than_churned(self):
        """Minting a new one per request would break every calendar already subscribed."""
        src = inspect.getsource(server._calendar_token_for)
        assert "if existing and not reset" in src

    def test_a_token_is_only_created_when_asked_for(self):
        """A secret that exists is a secret that can leak, and most members never use
        this."""
        assert "calendar_token" not in inspect.getsource(server.redeem_code)


class TestTheUrlHandedOut:
    def test_it_points_at_the_ics_endpoint_and_carries_the_token(self):
        url = server._calendar_url("abc123")
        assert url.endswith("/api/calendar/value.ics?token=abc123")
        assert url.startswith("https://")

    def test_it_is_the_public_address_not_this_processes_hostname(self):
        src = inspect.getsource(server._calendar_url)
        assert "BACKEND_PUBLIC_URL" in src


def test_the_field_name_is_shared_rather_than_typed_twice():
    """Three places read it; a typo in any one is a feed that silently never matches."""
    assert server.CALENDAR_TOKEN_FIELD == "calendar_token"
    # The lookup, the mint and the reset must all go through the constant rather than
    # spelling the field out — the three disagreeing is a feed that silently never
    # matches an account, with nothing to see in any log.
    assert "CALENDAR_TOKEN_FIELD" in FEED
    assert "CALENDAR_TOKEN_FIELD" in inspect.getsource(server._calendar_token_for)
    assert '"calendar_token"' not in FEED
