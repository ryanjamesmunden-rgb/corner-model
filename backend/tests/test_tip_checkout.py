"""The tip jar: a one-off Checkout Session that must never touch membership."""
import os
import sys

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import billing  # noqa: E402


class FakeSessions:
    def __init__(self):
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        return {"url": "https://checkout.stripe.com/c/pay/cs_test_tip"}


class FakeStripe:
    def __init__(self):
        self.checkout = type("C", (), {})()
        self.checkout.Session = FakeSessions()


@pytest.fixture
def fake(monkeypatch):
    s = FakeStripe()
    monkeypatch.setattr(billing, "_stripe", lambda: s)
    monkeypatch.setattr(billing, "SITE_URL", "https://www.thecornermodel.com")
    return s.checkout.Session


def test_a_tip_is_a_one_off_payment_in_pounds(fake):
    url = billing.create_tip_session(5)
    assert url.startswith("https://checkout.stripe.com/")
    kw = fake.calls[0]
    assert kw["mode"] == "payment"
    assert kw["submit_type"] == "donate"
    item = kw["line_items"][0]["price_data"]
    assert item["currency"] == "gbp" and item["unit_amount"] == 500


def test_a_tip_carries_nothing_the_webhook_would_act_on(fake):
    # checkout.session.completed only changes membership through client_reference_id
    # and a subscription. A tip must have neither.
    billing.create_tip_session(10, user_id="user_123")
    kw = fake.calls[0]
    assert "client_reference_id" not in kw
    assert "subscription_data" not in kw and "customer" not in kw
    assert kw["metadata"] == {"kind": "tip", "user_id": "user_123"}


def test_it_comes_back_to_the_tip_page(fake):
    billing.create_tip_session(3)
    kw = fake.calls[0]
    assert kw["success_url"] == "https://www.thecornermodel.com/tip?thanks=1"
    assert kw["cancel_url"] == "https://www.thecornermodel.com/tip"


def test_without_site_url_it_still_returns_to_the_live_site(fake, monkeypatch):
    monkeypatch.setattr(billing, "SITE_URL", "")
    billing.create_tip_session(3)
    assert fake.calls[0]["success_url"].startswith(billing.TIP_SITE_FALLBACK)


@pytest.mark.parametrize("amount", [0, 1, 501, 5000, -5, True])
def test_an_amount_off_the_list_is_refused_before_stripe_is_asked(fake, amount):
    with pytest.raises(ValueError):
        billing.create_tip_session(amount)
    assert fake.calls == []


# --- the endpoint ----------------------------------------------------------------------

import asyncio  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import server  # noqa: E402


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("amount", [1, 501])
def test_the_endpoint_refuses_an_amount_out_of_range(monkeypatch, amount):
    monkeypatch.setattr(billing, "configured", lambda: True)
    with pytest.raises(HTTPException) as e:
        run(server.tip_checkout(amount=amount, user={"user_id": "u1"}))
    assert e.value.status_code == 400


def test_the_endpoint_says_so_when_stripe_is_not_set_up(monkeypatch):
    monkeypatch.setattr(billing, "configured", lambda: False)
    with pytest.raises(HTTPException) as e:
        run(server.tip_checkout(amount=5, user={"user_id": "u1"}))
    assert e.value.status_code == 503


def test_a_guest_tips_without_an_account_on_the_payment(monkeypatch):
    seen = {}
    monkeypatch.setattr(billing, "configured", lambda: True)
    monkeypatch.setattr(billing, "create_tip_session",
                        lambda amount, uid=None: seen.update(amount=amount, uid=uid) or "https://x")
    out = run(server.tip_checkout(amount=5, user={"user_id": server.PUBLIC_USER_ID}))
    assert out == {"url": "https://x", "amount": 5}
    assert seen == {"amount": 5, "uid": None}


@pytest.mark.parametrize("amount,pence", [(50, 5000), (100, 10000)])
def test_the_larger_tips_are_charged_in_full(fake, amount, pence):
    billing.create_tip_session(amount)
    assert fake.calls[0]["line_items"][0]["price_data"]["unit_amount"] == pence


@pytest.mark.parametrize("amount", [2, 7, 35, 500])
def test_a_custom_whole_pound_amount_is_charged_as_typed(fake, amount):
    billing.create_tip_session(amount)
    assert fake.calls[0]["line_items"][0]["price_data"]["unit_amount"] == amount * 100
