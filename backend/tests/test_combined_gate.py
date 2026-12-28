"""The combined board is paid, and the server is what says so."""
import asyncio
import inspect
import os
import sys

import pytest
from fastapi import HTTPException

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import billing  # noqa: E402
import server  # noqa: E402

GUEST = {"user_id": server.PUBLIC_USER_ID, "member": True, "email": "guest@x.com"}
SIGNED_IN = {"user_id": "u1", "email": "a@x.com"}
STANDARD = {"user_id": "u2", "email": "b@x.com", "member": True}
PREMIUM = {"user_id": "u3", "email": "c@x.com", "member": True, "tier": "premium"}


def gate(monkeypatch, user, on_sale, comps=""):
    async def who(_request):
        return user
    monkeypatch.setattr(server, "get_current_user", who)
    monkeypatch.setattr(server, "PREMIUM_COMP_EMAILS", comps)
    monkeypatch.setattr(billing, "STRIPE_PRICE_ID_PREMIUM", "price_p123" if on_sale else "")
    monkeypatch.setattr(billing, "STRIPE_PRICE_ID_PREMIUM_ANNUAL", "")
    try:
        asyncio.run(server.require_premium(None))
        return 200
    except HTTPException as e:
        return e.status_code


@pytest.mark.parametrize("user,before,after", [
    (GUEST, 401, 401), (SIGNED_IN, 402, 402), (STANDARD, 200, 402), (PREMIUM, 200, 200)])
def test_who_gets_in_before_and_after_premium_goes_on_sale(monkeypatch, user, before, after):
    assert gate(monkeypatch, user, on_sale=False) == before
    assert gate(monkeypatch, user, on_sale=True) == after


def test_the_owner_does_not_have_to_buy_it(monkeypatch):
    assert gate(monkeypatch, SIGNED_IN, True, comps="z@x.com, A@x.com") == 200


def test_an_empty_list_lets_nobody_in(monkeypatch):
    assert gate(monkeypatch, {"user_id": "u4", "email": ""}, True, comps=" , ") == 402


def test_the_shared_guest_is_never_a_comp(monkeypatch):
    assert gate(monkeypatch, GUEST, True, comps="guest@x.com") == 401


def test_the_board_uses_the_gate():
    dep = inspect.signature(server.combined_board).parameters["user"].default
    assert dep.dependency is server.require_premium
