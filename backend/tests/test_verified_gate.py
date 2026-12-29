"""The EV board is paid product, so the SERVER has to be the thing that says no.

The page wraps itself in MembersOnly, and that is cosmetic — it hides rows the browser
has already been sent. These tests are about the only gate that actually withholds
anything, and about the two things the first version of it got wrong:

  1. It went on as `Depends(require_member)`, which cannot accept a token, so it 401'd
     the EV card and picks card workflows — both of which fetch this board from CI with
     no session and would have gone on producing empty cards that look like a quiet day.

  2. It went INSIDE the board builder, which /banker and the assistant both call
     directly. /banker is public on purpose and would have started refusing every
     signed-out visitor; the assistant passed a made-up user and would have 402'd every
     question about the board, for members too.

So the gate is a thin route wrapper around an ungated `_verified_board`, and what is
tested here is that the wrapper refuses, that the token gets through, and that the two
direct callers still reach the builder rather than the gate.
"""
import inspect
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


VERIFIED = "/api/verified"
BANKER = "/api/banker"


class TestTheGateRefuses:
    def _call(self, user, token=None):
        import asyncio
        return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
            server.verified_card(within_days=1, min_ev=5.0, token=token, user=user))

    def test_a_signed_out_visitor_gets_401(self):
        with pytest.raises(server.HTTPException) as e:
            self._call({"user_id": server.PUBLIC_USER_ID})
        assert e.value.status_code == 401

    def test_a_signed_in_non_member_gets_402(self):
        # 401 and 402 are different questions — an account, or money — and MembersOnly
        # on the page reads the difference to decide which to ask for. One 403 for both
        # sends the wrong half of the audience to the wrong screen.
        with pytest.raises(server.HTTPException) as e:
            self._call({"user_id": "u-1", "member": False})
        assert e.value.status_code == 402

    def test_the_gate_runs_before_any_work(self):
        # It refuses before the board is built, which is the difference between this and
        # the fifteen-minute gate on the free tools: that one hides what the browser has
        # already downloaded. Pinned by reading the source rather than by timing, because
        # a timing test here would be flaky and would not say why it mattered.
        src = inspect.getsource(server.verified_card)
        gate = src.index("_has_tools_token")
        build = src.index("_verified_board(")
        assert gate < build, "the membership check must precede the board build"


class TestTheToolsTokenGetsThrough:
    def test_the_route_accepts_a_token_parameter(self):
        # Without this the CI cards fetch an empty board and nothing anywhere says why.
        assert "token" in inspect.signature(server.verified_card).parameters

    def test_it_is_not_wired_to_a_dependency_that_cannot_take_one(self):
        names = {getattr(d.call, "__name__", "")
                 for d in _route(VERIFIED).dependant.dependencies}
        assert "require_member" not in names, \
            "require_member cannot see a token — that is what broke the card workflows"


class TestTheDirectCallersReachTheBuilder:
    def test_the_builder_takes_no_user_and_no_token(self):
        params = inspect.signature(server._verified_board).parameters
        assert "user" not in params and "token" not in params, \
            "a gate inside the builder is a gate two callers reach past"

    def test_banker_calls_the_builder_and_not_the_route(self):
        src = inspect.getsource(server.banker_of_the_day)
        assert "_verified_board(" in src
        assert "verified_card(" not in src.replace("_verified_board(", "")

    def test_the_assistant_board_calls_the_builder_and_not_the_route(self):
        src = inspect.getsource(server._assistant_checked_board)
        assert "_verified_board(" in src
        assert "verified_card(" not in src.replace("_verified_board(", "")

    def test_no_other_caller_has_appeared(self):
        # The whole safety of a route-level gate is that the set of callers reaching
        # past it is small and known. If this fails, a third one exists and needs the
        # same question asked of it: is this surface public on purpose?
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "server.py")).read()
        # `await _verified_board(`, not a bare mention: the docstrings above talk about
        # the function by name and counting those would make this test fail on an edit
        # to a comment, which is the quickest way to get a guard deleted.
        callers = src.count("await _verified_board(")
        assert callers == 3, (
            f"_verified_board has {callers} callers (the gated route, /banker, the "
            "assistant's cache). A new one bypasses the membership gate — is that "
            "surface public on purpose?")


class TestTheShopWindowStaysOpen:
    def test_banker_is_not_gated(self):
        names = {getattr(d.call, "__name__", "")
                 for d in _route(BANKER).dependant.dependencies}
        assert "require_member" not in names

    def test_banker_returns_a_pair_and_not_the_board(self):
        # The reason /banker may stay open. A reader gets one pick and the counts behind
        # it; the rows themselves never leave. Pinned because the day somebody adds
        # `"rows": card["rows"]` to that response, the paywall is gone and nothing else
        # in the suite would notice.
        assert "PUBLIC ON PURPOSE" in (server.banker_of_the_day.__doc__ or "")
        body = inspect.getsource(server.banker_of_the_day)
        assert "card.get(\"rows\")" in body, "banker reads rows to build the pair"
        assert "\"rows\":" not in body.split("return {", 1)[1], \
            "banker must not return the board's rows — that would bypass the member gate"
