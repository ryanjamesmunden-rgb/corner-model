"""The EV board is paid product, so the SERVER has to be the thing that says no.

The page wraps itself in MembersOnly, and that is cosmetic — it hides rows the browser
has already been sent. These tests are about the only gate that actually withholds
anything: the dependency on the route.
"""
import os
import sys

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import server  # noqa: E402


def _route(path):
    for r in server.app.routes:
        if getattr(r, "path", None) == path:
            return r
    raise AssertionError(f"no route for {path}; routes change, this test does not guess")


def _dependency_names(route):
    return {getattr(d.call, "__name__", "") for d in route.dependant.dependencies}


# The two prefixes the app has used. Asserted rather than assumed so a prefix change
# fails loudly here instead of silently matching nothing and passing.
VERIFIED = "/api/verified"


def test_the_ev_board_is_behind_the_member_gate():
    # It took get_current_user and never looked at the result, so it answered anybody.
    # Since 26 December the +EV channel is part of the membership and the board it is
    # drawn from has to match.
    assert "require_member" in _dependency_names(_route(VERIFIED))


def test_the_ev_board_is_not_merely_signed_in_only():
    # require_user would let every free account in, which is the gate the free tools
    # have. This board is the paid one; the distinction is the whole change.
    names = _dependency_names(_route(VERIFIED))
    assert "require_user" not in names
    assert "get_current_user" not in names


@pytest.mark.parametrize("path", ["/api/banker"])
def test_the_shop_window_stays_public(path):
    # /banker calls verified_card directly, so the dependency above does not run for it.
    # That is deliberate: it returns ONE pair with both records printed, not the board.
    # If this ever starts failing because somebody added require_member, check whether
    # the window is still meant to be a window.
    assert "require_member" not in _dependency_names(_route(path))


def test_banker_still_returns_a_pair_not_the_board():
    # The reason /banker may stay open. A reader gets one pick and the counts behind it;
    # the rows themselves never leave. Pinned as a test because the day somebody adds
    # `"rows": card["rows"]` to that response, the paywall above is gone and nothing
    # else in the suite would notice.
    src = server.banker_of_the_day.__doc__ or ""
    assert "PUBLIC ON PURPOSE" in src
    import inspect
    body = inspect.getsource(server.banker_of_the_day)
    # The response dict is built by hand; it must not splat the card into it.
    assert "card.get(\"rows\")" in body, "banker reads rows to build the pair"
    assert "\"rows\":" not in body.split("return {", 1)[1], \
        "banker must not return the board's rows — that would bypass the member gate"
