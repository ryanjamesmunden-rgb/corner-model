"""Moving an existing subscriber to premium: what they pay for is what they get."""
import asyncio
import os
import sys

import pytest
from fastapi import HTTPException

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_corner_model")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import billing  # noqa: E402
import server  # noqa: E402


@pytest.fixture(autouse=True)
def prices(monkeypatch):
    for name, value in (("", "price_month"), ("_WEEKLY", "price_week"), ("_QUARTERLY", ""),
                        ("_ANNUAL", ""), ("_PREMIUM", "price_prem"), ("_PREMIUM_ANNUAL", "")):
        monkeypatch.setattr(billing, f"STRIPE_PRICE_ID{name}", value)


def sub(price="price_month", status="active", **kw):
    meta = {"user_id": "u1", "plan": "monthly", **kw.pop("meta", {})}
    return {"id": "sub_1", "customer": "cus_1", "status": status, "metadata": meta,
            "items": {"data": [{"id": "si_1", "price": {"id": price}}]}, **kw}


class Stripe:
    """Records what would be sent. The shapes were checked against stripe-mock."""
    def __init__(self, configs=()):
        self.calls, configs = [], list(configs)
        log = self.calls

        def rec(name, out):
            def f(*a, **k):
                log.append((name, a, k))
                return out
            return staticmethod(f)

        class Configuration:
            list = rec("config.list", {"data": configs})
            create = rec("config.create", {"id": "bpc_new"})

        class Session:
            create = rec("session", {"url": "https://billing.stripe.com/x"})
        self.billing_portal = type("P", (), {"Configuration": Configuration, "Session": Session})
        self.Price = type("Pr", (), {"retrieve": rec("price", {"product": "prod_1"})})
        self.Subscription = type("Su", (), {"modify": rec("modify", {})})

    def named(self, name):
        return [k for n, _, k in self.calls if n == name]


class TestTheTierFollowsTheMoney:
    def test_an_upgraded_subscription_is_premium_though_its_metadata_says_monthly(self):
        assert billing.tier_of(sub("price_prem")) == "premium"

    def test_moving_back_down_is_standard_again(self):
        s = sub("price_month", meta={"plan": "premium", "premium_price": "price_prem"})
        assert billing.tier_of(s) == "standard"

    def test_backing_out_of_the_upgrade_page_grants_nothing(self):
        assert billing.tier_of(sub("price_month", meta={"premium_price": "price_prem"})) == "standard"

    def test_a_later_price_change_does_not_demote_those_already_paying(self, monkeypatch):
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID_PREMIUM", "price_newer")
        assert billing.tier_of(sub("price_prem", meta={"premium_price": "price_prem"})) == "premium"

    def test_without_a_price_the_metadata_still_decides(self):
        assert billing.tier_of({"metadata": {"plan": "premium"}}) == "premium"
        assert billing.tier_of({}) == "standard"


class TestTheUpgradePage:
    def test_it_asks_stripe_to_confirm_and_never_changes_the_price_itself(self, monkeypatch):
        s = Stripe()
        monkeypatch.setattr(billing, "_stripe", lambda: s)
        assert billing.create_upgrade_session(sub()) == "https://billing.stripe.com/x"
        flow = s.named("session")[0]["flow_data"]
        assert flow["type"] == "subscription_update_confirm"
        assert flow["subscription_update_confirm"]["items"] == [
            {"id": "si_1", "price": "price_prem", "quantity": 1}]
        assert s.named("modify") == [{"metadata": {"premium_price": "price_prem"}}]

    def test_the_difference_is_charged_now_and_a_trial_is_left_alone(self, monkeypatch):
        s = Stripe()
        monkeypatch.setattr(billing, "_stripe", lambda: s)
        billing.create_upgrade_session(sub())
        rule = s.named("config.create")[0]["features"]["subscription_update"]
        assert rule["proration_behavior"] == "always_invoice"
        assert rule["trial_update_behavior"] == "continue_trial"

    def test_the_portal_configuration_is_reused(self, monkeypatch):
        s = Stripe([{"id": "bpc_old", "metadata": {"premium_upgrade": "price_prem"}}])
        monkeypatch.setattr(billing, "_stripe", lambda: s)
        billing.create_upgrade_session(sub())
        assert not s.named("config.create")
        assert s.named("session")[0]["configuration"] == "bpc_old"

    @pytest.mark.parametrize("s,says", [
        (sub(status="past_due"), "card"), (sub(status="canceled"), "ended"),
        (sub(cancel_at_period_end=True), "Resume")])
    def test_a_subscription_that_cannot_move_is_told_what_to_do(self, monkeypatch, s, says):
        fake = Stripe()
        monkeypatch.setattr(billing, "_stripe", lambda: fake)
        with pytest.raises(billing.UpgradeRefused, match=says):
            billing.create_upgrade_session(s)
        assert not fake.calls

    def test_it_refuses_while_premium_is_not_on_sale(self, monkeypatch):
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID_PREMIUM", "")
        with pytest.raises(billing.UpgradeRefused, match="on sale"):
            billing.create_upgrade_session(sub())


class TestTheEndpoint:
    USER = {"user_id": "u1", "member": True, "member_source": "stripe",
            "stripe_subscription_id": "sub_1"}

    def test_a_comp_is_not_sent_somewhere_it_could_be_billed_twice(self):
        for source in ("code", "legacy"):
            with pytest.raises(HTTPException) as e:
                asyncio.run(server.billing_upgrade({**self.USER, "member_source": source}))
            assert e.value.status_code == 404

    def test_somebody_already_paying_for_it_is_caught_up_not_sold_it_again(self, monkeypatch):
        applied = []

        async def apply(_db, s, user_id=None):
            applied.append((s["id"], user_id))
        monkeypatch.setattr(billing, "fetch_subscription", lambda _id: sub("price_prem"))
        monkeypatch.setattr(billing, "apply_subscription", apply)
        monkeypatch.setattr(billing, "create_upgrade_session", lambda _s: pytest.fail("sold twice"))
        assert asyncio.run(server.billing_upgrade(self.USER)) == {"url": None, "already": True}
        assert applied == [("sub_1", "u1")]

    def test_a_refusal_reaches_the_member_as_written(self, monkeypatch):
        monkeypatch.setattr(billing, "fetch_subscription", lambda _id: sub(status="past_due"))
        with pytest.raises(HTTPException) as e:
            asyncio.run(server.billing_upgrade(self.USER))
        assert e.value.status_code == 409 and "card" in e.value.detail
