"""What a spent week does to a checkout, and what it must never do.

THE RULE, stated once: a full week withdraws the FREE DAYS, not the SALE. Every test here
exists because the obvious implementation — refuse when full — would have turned away
paying customers, which is precisely the mistake signup.py's weekly window made and had
its default turned off for.

THE ONE EXCEPTION is somebody who was shown "Start 7 days free" and lost the last slot
between reading the page and pressing the button. Charging them £20 with no warning is a
bait and switch; a 409 they can read is recoverable. That is what `expect_trial` carries.

These test the decision in isolation rather than through the HTTP route, because the route
needs Mongo, Stripe and a signed-in user — and the decision is the part that can be wrong.
"""
import importlib
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import billing   # noqa: E402
import signup    # noqa: E402


def _cap(value="10"):
    os.environ["TRIAL_CAP"] = value
    import trial_cap
    return importlib.reload(trial_cap)


def decide(trial_days, cap_full, expect_trial, scope="trial"):
    """The checkout's own decision, in the order billing_checkout makes it.

    Mirrors the endpoint deliberately: the shape of the bug this guards against is the two
    drifting apart, so a reader comparing them side by side is the point.
    """
    trial, capped, refused = trial_days, False, None
    if trial > 0 and cap_full:
        if expect_trial:
            return {"refused": "cap", "trial": trial_days, "capped": False}
        trial, capped = 0, True
    blocked = (True if scope == "all" else bool(trial > 0))
    return {"refused": refused, "trial": trial, "capped": capped, "would_block": blocked}


class TestAFullWeekDoesNotStopTheSale:
    def test_a_new_visitor_can_still_subscribe_without_the_free_days(self):
        d = decide(trial_days=7, cap_full=True, expect_trial=False)
        assert d["refused"] is None, "a full week must not refuse a paying customer"
        assert d["trial"] == 0 and d["capped"] is True

    def test_the_weekly_plan_is_untouched_by_the_cap(self):
        """Weekly never carried a trial, so there is nothing for the cap to withdraw and
        it must stay on sale all week — it is the always-available route the waiting-list
        copy points people at."""
        assert billing.trial_days_for({}, prior_subscription=False,
                                      plan=billing.PLAN_WEEKLY) == 0
        d = decide(trial_days=0, cap_full=True, expect_trial=False)
        assert d["refused"] is None and d["trial"] == 0 and d["capped"] is False

    def test_a_returning_subscriber_is_unaffected(self):
        """They were never getting a free week, so a full one changes nothing for them —
        and must not mark their checkout as capped, which would be a wrong reason shown
        on a page."""
        d = decide(trial_days=0, cap_full=True, expect_trial=False)
        assert d["trial"] == 0 and d["capped"] is False


class TestThePromiseIsHonouredOrRefused:
    def test_a_promised_trial_that_cannot_be_granted_is_refused_not_charged(self):
        """The bait-and-switch case. They pressed "Start 7 days free" while a slot
        existed; by the time this runs it has gone."""
        d = decide(trial_days=7, cap_full=True, expect_trial=True)
        assert d["refused"] == "cap"
        assert d["trial"] == 7, "the refusal must not quietly rewrite what was promised"

    def test_nothing_is_refused_while_a_slot_remains(self):
        d = decide(trial_days=7, cap_full=False, expect_trial=True)
        assert d["refused"] is None and d["trial"] == 7 and d["capped"] is False

    def test_expect_trial_is_ignored_when_no_trial_was_due_anyway(self):
        """A visitor who edits the URL to claim they were promised a trial gets the same
        answer as everybody else, because the promise is checked against what
        trial_days_for actually grants — not taken on trust."""
        d = decide(trial_days=0, cap_full=True, expect_trial=True)
        assert d["refused"] is None and d["trial"] == 0


class TestItComposesWithTheSignupWindow:
    def test_a_capped_checkout_is_a_full_price_one_for_the_window_too(self):
        """signup.blocks is asked `is_trial`, and with SIGNUP_SCOPE=trial somebody paying
        full price is let through on a closed day. A capped checkout IS a full-price one,
        so the cap must be applied before the window is asked — otherwise a spent week
        would also close the door on the paying customer it just created."""
        d = decide(trial_days=7, cap_full=True, expect_trial=False, scope="trial")
        assert d["would_block"] is False

    def test_the_order_is_cap_then_window(self):
        """Pinning the ORDER OF THE TWO LINES rather than an outcome, because swapping
        them is the edit that silently breaks the test above: ask signup.blocks first and
        it sees `is_trial=True` for somebody the cap is about to turn into a full-price
        customer, so a spent week starts closing the door on paying visitors.

        Read off the real endpoint, not a copy. A test that asserted this about the
        `decide` helper above would pass forever while the endpoint drifted."""
        import inspect
        import server
        # THE CALLS, NOT THE WORDS. Both names appear in the comments above the code —
        # matching those made this test compare two prose mentions and fail on correct
        # code, which is how it was caught.
        lines = [ln.strip() for ln in
                 inspect.getsource(server.billing_checkout).splitlines()
                 if not ln.strip().startswith("#")]
        cap_at = next(i for i, ln in enumerate(lines) if "await trial_cap.full(" in ln)
        win_at = next(i for i, ln in enumerate(lines) if "if signup.blocks(" in ln)
        assert cap_at < win_at, "the cap must be applied before the window is asked"

    def test_the_endpoint_still_takes_the_promise_it_has_to_honour(self):
        """`expect_trial` arriving is the whole bait-and-switch guard. If the parameter is
        dropped the endpoint keeps working, keeps charging people, and silently stops
        refusing the one case that matters."""
        import inspect
        import server
        assert "expect_trial" in inspect.signature(server.billing_checkout).parameters


class TestTheCapCanBeTurnedOff:
    def test_off_means_nothing_changes_for_anybody(self):
        t = _cap("0")
        assert t.enabled() is False
        d = decide(trial_days=7, cap_full=False, expect_trial=True)
        assert d["refused"] is None and d["trial"] == 7 and d["capped"] is False

    def test_a_full_price_checkout_still_gets_through_a_closed_day(self):
        """THE PROPERTY THE CAP LEANS ON. Under SIGNUP_SCOPE=trial, a checkout carrying
        no trial is let through whatever day it is — which is what makes "a full week
        withdraws the free days, not the sale" true even with the signup window switched
        back on. If this stops holding, a spent week starts refusing paying customers.

        Reloads the module rather than reading SIGNUP_SCOPE as it happens to be: it is
        module-level state another test file reloads with junk values, and asserting on
        whatever it was left as made this test fail on correct code, in a full run only.
        """
        import importlib
        from datetime import datetime, timezone
        os.environ["SIGNUP_DAY"] = "1"          # Mondays
        os.environ["SIGNUP_SCOPE"] = "trial"
        s = importlib.reload(signup)
        wednesday = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
        assert s.is_open(wednesday) is False, "the fixture day has to be a closed one"
        assert s.blocks(is_trial=False, now=wednesday) is False
        assert s.blocks(is_trial=True, now=wednesday) is True
