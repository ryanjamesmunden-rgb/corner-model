"""The waiting list — what it may promise, and who it may show.

THE PROMISE IS THE RISK HERE, not the storage. This backend has no email: no SMTP, no
provider, nothing. A list whose copy said "we'll email you on Monday" would be advertising
a mechanism that does not exist, to people who then wait for it. The only outbound channel
is Telegram, to the operator, who admits people by hand — and these pin that the words on
the page and the code behind them say the same thing.

THE OTHER RISK IS THE QUEUE ITSELF: a position that moves when somebody else leaves, or a
second press that sends someone to the back of a list they were already near the front of.
"""
import inspect
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402


class TestItIsWrittenSoAPlaceCannotBeLost:
    def test_joining_twice_does_not_move_anybody(self):
        """`created_at` on $setOnInsert and nothing else. Written into $set it would be
        refreshed on every press, sending somebody who checked their position to the back
        of the queue for looking."""
        src = inspect.getsource(server.waitlist_join)
        assert "$setOnInsert" in src
        set_block = src.split("$set")[-1]
        assert "created_at" not in set_block, \
            "created_at must only ever be written on insert"
        assert "upsert=True" in src, "pressing twice has to be one entry, not two"

    def test_the_position_is_counted_not_stored(self):
        """A stored position is wrong the moment anybody ahead leaves the list."""
        src = inspect.getsource(server._waitlist_position)
        assert "count_documents" in src and "$lt" in src
        assert "created_at" in src, "the queue has to be ordered by when people joined"

    def test_the_operator_view_is_oldest_first(self):
        """'I add people as slots open, oldest first' is on the page. If this sorted the
        other way the page would be lying about how the queue is served."""
        src = inspect.getsource(server.waitlist_all)
        assert 'sort("created_at", 1)' in src


class TestWhoItRefuses:
    def test_a_member_cannot_join(self):
        """A waiting list for something you already have reads as a bug about who the
        site thinks you are."""
        assert "already a member" in inspect.getsource(server.waitlist_join)

    def test_nobody_queues_while_a_slot_is_free(self):
        """Somebody who joins a queue they could have walked past waits a week for
        something that was available, and blames the site when they find out."""
        src = inspect.getsource(server.waitlist_join)
        assert 'if not state["full"]' in src
        assert "409" in src or "HTTPException" in src

    def test_the_list_of_names_is_behind_the_token(self):
        """It is a list of real people's names and email addresses, and there is no admin
        account on this site — TOOLS_TOKEN is the only thing separating the operator from
        anybody who guessed the path."""
        assert "_check_tools_token(token)" in inspect.getsource(server.waitlist_all)

    def test_the_other_three_require_a_signed_in_account(self):
        for fn in (server.waitlist_me, server.waitlist_join, server.waitlist_leave):
            assert "require_user" in str(inspect.signature(fn)), fn.__name__


class TestItPromisesNothingItCannotDo:
    def test_no_email_is_promised_anywhere_in_the_endpoint(self):
        """There is no email sender in this backend. If one is ever added, this test
        should be deleted deliberately — not quietly broken by copy that got ahead of
        the code."""
        src = inspect.getsource(server.waitlist_join).lower()
        for banned in ("we'll email", "we will email", "emailed when", "send you an email"):
            assert banned not in src, banned

    def test_the_operator_is_actually_told(self):
        """An unwatched collection in Mongo is not a waiting list. The whole thing is
        only useful if somebody is told to act on it."""
        src = inspect.getsource(server.waitlist_join)
        assert "OWNER_CHAT_ID" in src and "telegram_bot.send" in src

    def test_a_telegram_outage_cannot_fail_a_join_that_worked(self):
        """The entry is already written by then. Raising here would show an error to
        somebody who is, in fact, on the list."""
        src = inspect.getsource(server.waitlist_join)
        notify = src[src.index("OWNER_CHAT_ID"):]
        assert "try:" in notify and "except Exception" in notify


class TestTheFrontendSaysTheSameThing:
    def test_the_page_promises_no_automatic_email_either(self):
        page = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))),
            "frontend", "src", "pages", "Join.jsx")).read()
        assert "no automatic email" in page.lower(), \
            "the page must say the list is served by hand"
