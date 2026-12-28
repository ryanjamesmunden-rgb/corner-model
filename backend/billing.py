"""Stripe subscriptions, and the one rule that matters: never revoke the wrong person.

WHY THIS EXISTS. Membership used to be a shared code posted in the Telegram, redeemed
once per account. That worked, but it left Stripe and the site with no link between them:
the site could not tell you whether you were subscribed, could not let you cancel, and —
because `member: True` was set once and never cleared — could not tell that you HAD
cancelled. People who stopped paying kept full access, and people who wanted to stop
paying had nowhere on the site to do it. The second half of that is a consumer-rights
problem as much as a product one; the first is a straight revenue leak.

THE MODEL. A subscription is bought through a Checkout Session created by us, so it
carries `client_reference_id` — the site's own user id. Stripe's webhook tells us when it
starts, renews, lapses or is cancelled, and Stripe's Billing Portal handles the
cancellation itself, which is why there is no "cancel" code here at all: card details and
cancellations stay on Stripe's pages, where they are already compliant.

MEMBERSHIP HAS A SOURCE, and this is the safety rule the whole module is built around.
`member_source` is "stripe" for a paid subscription, "code" for a comp, and missing for
the accounts that predate all of this. A webhook may only ever clear membership for an
account whose source is "stripe" AND whose customer id matches the event. A comped
account and a legacy account can never be revoked by a Stripe event, however that event
is shaped — because the alternative is a bad webhook silently locking out people who
paid you, and they would have no way to tell you what happened.
"""
import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Optional

import trial_cap

logger = logging.getLogger(__name__)

STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "").strip()
STRIPE_PRICE_ID = os.environ.get("STRIPE_PRICE_ID", "").strip()
#: The weekly price, OPTIONAL. Unset means the site offers monthly only, which is what it
#: did before this existed and what it must keep doing rather than breaking checkout — a
#: missing weekly price is a plan nobody can choose, never a 503 on the plan that works.
STRIPE_PRICE_ID_WEEKLY = os.environ.get("STRIPE_PRICE_ID_WEEKLY", "").strip()
#: The bands added on top of weekly and monthly, each OPTIONAL for the same reason weekly
#: is: a band with no price behind it is a button that does not exist, never a broken
#: checkout. available_plans() is what the page builds from, so an unset variable here
#: removes the band from the site and changes nothing else.
STRIPE_PRICE_ID_QUARTERLY = os.environ.get("STRIPE_PRICE_ID_QUARTERLY", "").strip()
STRIPE_PRICE_ID_ANNUAL = os.environ.get("STRIPE_PRICE_ID_ANNUAL", "").strip()
STRIPE_PRICE_ID_PREMIUM = os.environ.get("STRIPE_PRICE_ID_PREMIUM", "").strip()
STRIPE_PRICE_ID_PREMIUM_ANNUAL = os.environ.get("STRIPE_PRICE_ID_PREMIUM_ANNUAL", "").strip()
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip()
# Where Stripe sends people back to. The frontend origin, not the API's.
SITE_URL = os.environ.get("SITE_URL", "").strip().rstrip("/")

# Statuses Stripe considers a live, paid subscription. `past_due` is deliberately IN:
# a failed renewal starts a retry window, and locking someone out on the first failed
# charge — while Stripe is still retrying and may well succeed — turns a payment blip
# into a support ticket. Stripe moves it to `canceled` or `unpaid` when it gives up,
# and those are the ones that end access.
ACTIVE_STATUSES = ("active", "trialing", "past_due")

# THE FREE TRIAL. `trialing` was already in ACTIVE_STATUSES above, so a trial has always
# granted access correctly — nothing downstream needed changing to add one. What was
# missing was anything that starts one.
#
# CARD UP FRONT, WHICH IS WHY THIS IS A TRIAL AND NOT A GIVEAWAY. Stripe collects the card
# at checkout, charges nothing for TRIAL_DAYS, then bills automatically unless the person
# cancels. A trial with no card is a mailing list: almost nobody comes back to enter one,
# and you cannot tell the people who decided to stay from the ones who simply forgot.
#
# Set TRIAL_DAYS=0 to turn it off without a deploy, or to any other length to change it.
# The default is the offer as advertised, so an unset variable is the right offer rather
# than a different one — a page and a checkout disagreeing about the length is the exact
# failure /api/config exists to prevent.
TRIAL_DAYS = max(0, int(os.environ.get("TRIAL_DAYS", "7") or 0))

MEMBER_SOURCE_STRIPE = "stripe"
MEMBER_SOURCE_CODE = "code"
MEMBER_SOURCE_LEGACY = "legacy"


#: The plans a visitor can start, and the environment variable each one's price lives in.
#:
#: MONTHLY IS THE DEFAULT AND THE FALLBACK, in that order. Every caller that names no plan
#: gets monthly, which is what the single-price version of this module did, so nothing that
#: predates weekly has to know weekly exists.
PLAN_MONTHLY, PLAN_WEEKLY = "monthly", "weekly"
PLAN_QUARTERLY, PLAN_ANNUAL = "quarterly", "annual"
PLAN_PREMIUM, PLAN_PREMIUM_ANNUAL = "premium", "premium_annual"

#: WHAT A SUBSCRIPTION BUYS, as opposed to how often it is billed. Membership was one
#: boolean and these two words are the whole of the change: standard is what every
#: existing subscriber has, premium is the band above it.
#:
#: STANDARD IS THE DEFAULT EVERYWHERE, deliberately. An account whose tier cannot be
#: determined — a legacy subscriber, a comp, a row written before this existed, a
#: subscription whose metadata went missing — reads as standard and keeps exactly what it
#: had. The alternative is an unknown tier locking a paying member out of screens they
#: have always been able to see, which is the same failure mode the revocation rule in
#: apply_subscription exists to prevent.
TIER_STANDARD, TIER_PREMIUM = "standard", "premium"

#: THE CATALOGUE. One row per band: which environment variable carries its Stripe price,
#: what it buys, and whether a trial applies.
#:
#: WHY A TABLE AND NOT MORE BRANCHES. price_for was `if plan == PLAN_WEEKLY: ... return
#: STRIPE_PRICE_ID`, available_plans was two ifs, plan_prices was a two-entry tuple and
#: trial_days_for named weekly directly. Four places each knowing the same two plans is
#: fine for two; at six it is four places to forget. A band is now one row here.
#:
#: ORDER IS DISPLAY ORDER, CHEAPEST PER MONTH FIRST within each tier, which is the rule
#: the two-plan version already followed and the one its test pins: "the page renders them
#: in order and the cheaper way to buy a month goes first". At the agreed prices that is
#: annual (£12.50/mo), quarterly (£16.67/mo), monthly (£20/mo), weekly (£34.60/mo) — so
#: listing weekly last is the same rule, not a new one, and an account with only monthly
#: and weekly configured still gets monthly first exactly as before.
#:
#: NO TRIAL ON A PREPAID BAND. TRIAL_DAYS is seven, and a seven-day trial on a weekly
#: subscription is the entire first billing period — the reason weekly was excluded from
#: the start. Quarterly and annual are not that, but a free week in front of a year's
#: commitment is a week of the thing they have already decided to buy; the trial exists to
#: convert the undecided, and someone buying a season ticket is not that person. Monthly
#: and premium monthly keep it.
PLANS = {
    PLAN_ANNUAL: {"env": "STRIPE_PRICE_ID_ANNUAL", "tier": TIER_STANDARD,
                  "label": "Season ticket", "trial": False},
    PLAN_QUARTERLY: {"env": "STRIPE_PRICE_ID_QUARTERLY", "tier": TIER_STANDARD,
                     "label": "Quarterly", "trial": False},
    PLAN_MONTHLY: {"env": "STRIPE_PRICE_ID", "tier": TIER_STANDARD,
                   "label": "Monthly", "trial": True},
    PLAN_WEEKLY: {"env": "STRIPE_PRICE_ID_WEEKLY", "tier": TIER_STANDARD,
                  "label": "Weekly", "trial": False},
    PLAN_PREMIUM_ANNUAL: {"env": "STRIPE_PRICE_ID_PREMIUM_ANNUAL", "tier": TIER_PREMIUM,
                          "label": "Premium season ticket", "trial": False},
    PLAN_PREMIUM: {"env": "STRIPE_PRICE_ID_PREMIUM", "tier": TIER_PREMIUM,
                   "label": "Premium monthly", "trial": True},
}


def _price_id(plan: str) -> str:
    """The configured price for a band, read from the module at call time.

    READ THROUGH globals() RATHER THAN CAPTURED IN THE TABLE, because the tests and the
    setup checker monkeypatch these module constants. A table holding the VALUES would be
    built at import and would not see a patch, which is how a test passes against a
    catalogue the running process does not have.
    """
    row = PLANS.get(plan) or {}
    return (globals().get(row.get("env")) or "").strip()


def tier_for(plan: Optional[str]) -> str:
    """Which tier a plan buys. Unknown plans are standard — see TIER_STANDARD."""
    return (PLANS.get(plan or "") or {}).get("tier") or TIER_STANDARD


def _item(sub: dict) -> dict:
    """The one line on a subscription, or {}. Ours only ever carry one."""
    items = ((sub.get("items") or {}).get("data") or [])
    return items[0] if items else {}


def tier_of(sub: dict) -> str:
    """Which tier a subscription buys: what is being PAID, then what was written down.

    THE METADATA IS WRITTEN AT CHECKOUT AND NEVER MOVES. That was enough while a plan
    could not change. An upgrade keeps the subscription and swaps its price, so the
    metadata still says "monthly" on somebody paying for premium, and reading it alone
    would take their money and leave the board locked.

    `premium_price` is stamped by create_upgrade_session. It is what keeps an upgraded
    member premium after the price on Render is replaced by a newer one: their price no
    longer matches any configured plan, and the metadata plan still says monthly.
    """
    price = (_item(sub).get("price") or {}).get("id")
    meta = sub.get("metadata") or {}
    if price:
        for plan in PLANS:
            if _price_id(plan) == price:
                return tier_for(plan)
        if meta.get("premium_price") == price:
            return TIER_PREMIUM
    return tier_for(meta.get("plan"))


def premium_plan() -> Optional[str]:
    """The premium plan an upgrade moves to: monthly if it is on sale, else annual."""
    on_sale = available_plans(TIER_PREMIUM)
    return PLAN_PREMIUM if PLAN_PREMIUM in on_sale else (on_sale[0] if on_sale else None)


def price_for(plan: Optional[str] = None) -> str:
    """The Stripe price id for a plan, or "" when that plan is not configured.

    AN UNKNOWN PLAN FALLS BACK TO MONTHLY RATHER THAN RAISING, because this is reached from
    a query parameter a browser supplies. A visitor who arrives with `?plan=anual` should
    see the subscription they came for, not a 400 — and `available_plans` is what the page
    uses to decide which buttons exist, so a bad value can only come from somebody editing
    the URL.
    """
    if plan in PLANS:
        return _price_id(plan)
    return STRIPE_PRICE_ID


def available_plans(tier: Optional[str] = None) -> list:
    """Which plans actually have a price behind them, in PLANS order.

    The join page builds its buttons from this, so a band that has not been set up in
    Stripe shows no button — rather than a button that 503s when pressed. That is what
    makes adding a band a Stripe job plus one environment variable rather than a deploy:
    until the variable exists the site carries on exactly as it did.

    `tier` narrows it to one tier's bands, which is how the page draws two columns.
    """
    return [p for p in PLANS
            if _price_id(p) and (tier is None or PLANS[p]["tier"] == tier)]


def available_tiers() -> list:
    """Tiers that have at least one band configured, standard first."""
    return [t for t in (TIER_STANDARD, TIER_PREMIUM) if available_plans(t)]


# THE PRICES, AS STRIPE HOLDS THEM, cached.
#
# WHY THIS EXISTS AT ALL. The join page carried the prices as constants in its own bundle,
# with a comment warning that "a mismatch shows a visitor one number and charges another".
# That is exactly what then happened: the weekly price was set up in Stripe at £7.99 and
# the page advertised £7. A number typed in two places is a number that will disagree, and
# the half that is wrong is always the half nobody redeploys.
#
# So the page is told what Stripe will actually charge. There is one source now, and it is
# the one that takes the money.
#
# CACHED BECAUSE /api/config IS EVERY PAGE LOAD. check() carries a note explaining why it
# is not wired into that endpoint — two live Stripe calls per visitor would put an outage
# at Stripe in the path of the whole site. The same reasoning applies here, so the answer
# is fetched at most once an hour and served from memory in between. A price changes when
# somebody edits it in the dashboard, which is not a thing that needs to be noticed inside
# a minute.
_PRICE_TTL = 3600.0
_price_cache: dict = {"at": 0.0, "plans": None}


def _price_summary(price_id: str) -> Optional[dict]:
    """One price, as the page needs it, or None if Stripe will not say."""
    if not price_id:
        return None
    price = _as_dict(_stripe().Price.retrieve(price_id))
    recurring = price.get("recurring") or {}
    amount = price.get("unit_amount")
    if amount is None:
        return None
    return {"amount": amount, "currency": (price.get("currency") or "gbp").lower(),
            "label": _money(amount, price.get("currency")),
            "interval": recurring.get("interval") or "",
            "interval_count": recurring.get("interval_count") or 1}


def plan_prices(force: bool = False) -> Optional[dict]:
    """{plan: {...}} for every configured band — what Stripe will charge, or None.

    FAILS SOFT, DELIBERATELY. None means "ask the page to use its own fallback copy"
    rather than an error, because a Stripe outage must not blank out the prices on a
    payment page. The stale cache is preferred over nothing: a price that was right an
    hour ago is a far better answer than no price at all.
    """
    import time
    now = time.time()
    if not force and _price_cache["plans"] is not None \
            and now - _price_cache["at"] < _PRICE_TTL:
        return _price_cache["plans"]
    if not configured():
        return None
    out = {}
    # EVERY CONFIGURED BAND, from the catalogue. One Stripe read per band, once an hour —
    # the cache note above is what keeps that off the per-visitor path.
    for plan in available_plans():
        try:
            summary = _price_summary(_price_id(plan))
        except Exception:                               # noqa: BLE001 - reported, not raised
            logger.exception("stripe: could not read the %s price", plan)
            continue
        if summary:
            out[plan] = summary
    if not out:
        # Nothing came back. Keep whatever was cached rather than replacing good prices
        # with an empty answer.
        return _price_cache["plans"]
    _price_cache.update({"at": now, "plans": out})
    return out


def _present() -> bool:
    """Both variables filled in. Says nothing about whether the values are any good.

    THE WEEKLY PRICE IS NOT PART OF THIS. Checkout is configured when the monthly plan can
    run; weekly is an addition to a working setup, and making it a condition here would
    mean that setting STRIPE_PRICE_ID_WEEKLY to a typo takes the whole join page down.
    """
    return bool(STRIPE_SECRET_KEY and STRIPE_PRICE_ID)


def configured() -> bool:
    """Whether checkout can run. Missing or malformed config is a 503, not a crash.

    THIS DECIDES WHAT THE JOIN PAGE OFFERS, via /api/config's `stripe_ready`, and that is
    why it is stricter than "the variable is non-empty". With a key of `sk_live_` and
    nothing after it, non-empty was true: the page advertised a free trial, sent people
    into a checkout that could not start, and gave them a red error over a payment form
    with no way forward. The fallback to the old payment link — which is right there, and
    works — was never reached, because the flag said everything was fine.
    So a key that cannot possibly work counts as not configured, and the page falls back on
    its own. When the real key is pasted in, it switches back on its own too.

    NO NETWORK CALL, DELIBERATELY. This runs on every page load, and a deterministic local
    test cannot flap: a blip at Stripe must never silently reshape the join page. It is a
    test of SHAPE, not of validity — a well-formed key that Stripe has since revoked passes
    here and fails at `check()`, which is the endpoint that asks Stripe and is run
    deliberately rather than by every visitor.
    """
    if not _present():
        return False
    shape = key_shape()
    return not (shape["truncated"] or shape["whitespace"])


# THE SHAPE OF A SECRET KEY, which is checkable without asking Stripe anything.
#
# FOUND LIVE, and it is worth being precise about the failure because the whole diagnostic
# had reported this setup as fine. The key in the environment was `sk_live_` and nothing
# else — a copy that took the visible prefix and left the secret behind, which is easy to
# do because the dashboard shows exactly that prefix next to a Reveal button. Every check
# that existed said "Stripe checkout: live", because every check that existed asked whether
# the variable was non-empty. It was non-empty. It was also eight characters long.
#
# A length test costs nothing, needs no network, and separates the two failures that want
# completely different fixes: "you have pasted the wrong thing" and "Stripe has rejected
# the right thing". Real keys are around a hundred characters; the floor is set far below
# that so it can only ever fire on something that is obviously not a key.
KEY_PREFIXES = ("sk_live_", "sk_test_", "rk_live_", "rk_test_")
MIN_KEY_LENGTH = 32

# AND THE SAME TEST FOR THE PRICE ID, because the same paste went wrong twice.
#
# The truncation check was written for the secret key and only for the secret key. So when
# STRIPE_PRICE_ID turned out to be `price_` — prefix kept, identifier lost, exactly the
# failure already diagnosed once — it sailed past every local check and had to be found by
# Stripe answering "No such price: 'price_'". A whole deploy cycle to learn a fact that was
# sitting in the variable all along.
#
# The lesson generalises: a check written against ONE instance of a mistake will not catch
# its twin in the next field along. Real price ids are around thirty characters.
MIN_PRICE_ID_LENGTH = 12


def key_shape() -> dict:
    """What the configured key LOOKS like. Never the key itself.

    Returns the prefix, the length and the two ways a paste goes wrong. Length is safe to
    report — every Stripe key of a given kind is much the same length, so it identifies
    nothing — and it is the single most useful number when a key does not work.
    """
    key = STRIPE_SECRET_KEY
    prefix = next((p for p in KEY_PREFIXES if key.startswith(p)), "")
    return {
        "set": bool(key),
        # A key with no recognised prefix is reported by its first few characters so the
        # answer to "is that even a Stripe key" is visible without printing the value.
        "prefix": prefix or (key[:8] + "…" if key else ""),
        "mode": "live" if "_live_" in prefix else ("test" if "_test_" in prefix else ""),
        "restricted": prefix.startswith("rk_"),
        "length": len(key),
        # The one this session actually hit.
        "truncated": bool(key) and len(key) < MIN_KEY_LENGTH,
        # A value that picked up a line break on the way into the dashboard. Leading and
        # trailing space is already stripped at import, so anything left is in the middle,
        # where stripping cannot help and the key is simply wrong.
        "whitespace": any(c.isspace() for c in key),
    }


def _as_dict(obj) -> dict:
    """A Stripe resource as a plain dict.

    FOUND LIVE, AND IT ACCUSED THE WRONG THING. `account.get("id")` raises on recent
    stripe-python — its resources are objects, not dicts — and the except around it reported
    "Stripe rejected the key". The key was fine. A newly rotated, correctly pasted key was
    reported as refused by Stripe, which is the worst possible direction for this particular
    check to be wrong in: it sends somebody back to roll a key that already works.

    The tests missed it because they stand in plain dicts for Stripe's objects, and dicts
    have .get. So there is now a test using an object that has to_dict and NOT get.
    """
    if isinstance(obj, dict):  # older stripe-python subclasses dict
        return obj
    # RECURSIVE FIRST. to_dict() converts the top level and leaves nested resources as
    # objects — so an Event converted with it hands back event["data"]["object"] as the
    # very thing that raises on .get, one level down from where anybody looked. That is
    # precisely how the webhook handler was still crashing: the outer layer was a dict.
    for name in ("to_dict_recursive", "to_dict"):
        fn = getattr(obj, name, None)
        if callable(fn):
            try:
                return fn()
            except Exception:
                continue
    return {}


def fetch_subscription(subscription_id: str) -> dict:
    """One subscription, as a plain dict. The only way server.py should read one."""
    return _as_dict(_stripe().Subscription.retrieve(subscription_id))


def _money(amount, currency: str) -> str:
    """`2000`, `gbp` → `£20.00`. For a human reading a checklist, not for arithmetic."""
    if amount is None:
        return ""
    symbol = {"gbp": "£", "usd": "$", "eur": "€"}.get((currency or "").lower())
    return (f"{symbol}{amount / 100:.2f}" if symbol
            else f"{amount / 100:.2f} {(currency or '').upper()}")


def check() -> dict:
    """Ask Stripe whether this configuration actually works. For the diagnostic only.

    NOT ON /api/config. This makes two live API calls, and /api/config is fetched by every
    visitor on every page load; wiring a Stripe round trip into that would put an outage at
    Stripe in the path of the whole site to answer a question that changes when somebody
    edits an environment variable. It is gated behind the tools token instead, where it is
    run deliberately.
    """
    out = {
        "key": key_shape(),
        "price_id_set": bool(STRIPE_PRICE_ID),
        "webhook_secret_set": bool(STRIPE_WEBHOOK_SECRET),
        "site_url": SITE_URL,
        # SET BEFORE ANY EARLY RETURN, and this needed fixing the day it was written. The
        # SITE_URL test lived below the key checks, so while the key was broken the field
        # was never populated and the checklist could not print the row at all — meaning
        # the exact sequential discovery it was added to prevent: fix the key, redeploy,
        # find out about SITE_URL, redeploy again.
        "site_url_ok": SITE_URL.startswith(("http://", "https://")),
        "trial_days": TRIAL_DAYS,
        "ok": False,
    }
    # `_present`, not `configured`, because configured() now also rejects a malformed key —
    # and "not set" is the wrong thing to tell somebody whose key IS set and is eight
    # characters long. The shape checks below say that properly.
    if not _present():
        missing = [n for n, v in (("STRIPE_SECRET_KEY", STRIPE_SECRET_KEY),
                                  ("STRIPE_PRICE_ID", STRIPE_PRICE_ID)) if not v]
        out["error"] = f"not set: {', '.join(missing)}"
        return out
    # SAID BEFORE ANY NETWORK CALL, because a key that is eight characters long will come
    # back from Stripe as "Invalid API Key" — which reads as "wrong key, get another one"
    # and sends somebody to roll a perfectly good key instead of pasting all of it.
    if out["key"]["truncated"]:
        out["error"] = (f"the key is only {out['key']['length']} characters — it has been "
                        "cut off in the paste. Reveal the full key in Stripe and copy all "
                        "of it.")
        return out
    if out["key"]["whitespace"]:
        out["error"] = "the key has a space or line break inside it — re-copy it in one piece"
        return out
    # The price id, tested the same way and for the same reason. Unlike the key this one is
    # not secret and is always visible in the dashboard, so it can be named in full here.
    out["price_id_truncated"] = len(STRIPE_PRICE_ID) < MIN_PRICE_ID_LENGTH
    if out["price_id_truncated"]:
        out["error"] = (f"STRIPE_PRICE_ID is '{STRIPE_PRICE_ID}' — that is the prefix "
                        "without the id. Copy the whole thing from Stripe → Product "
                        "catalogue → your product → the price; it looks like "
                        "price_1ABCdef2GHIjkl3MNOpqr4ST")
        return out
    # WHERE STRIPE SENDS PEOPLE BACK TO, which has no default and is not optional.
    #
    # create_checkout_session builds `success_url` as f"{SITE_URL}/account?checkout=success".
    # With SITE_URL unset that is "/account?checkout=success" — a relative path, which Stripe
    # rejects outright. Checkout then fails for a reason that has nothing to do with the key
    # or the price, which is precisely the kind of thing that only gets discovered by the
    # next person to try and pay.
    #
    # CHECKED HERE RATHER THAN AFTER THE KEY IS FIXED, because finding one blocker at a time
    # is how a ten-minute job takes three days.
    if not out["site_url_ok"]:
        out["error"] = ("SITE_URL is " + (f"'{SITE_URL}'" if SITE_URL else "not set")
                        + " — it must be the full site address, like "
                        "https://thecornermodel.com. Stripe refuses a checkout whose return "
                        "address is not an absolute URL.")
        return out
    try:
        stripe = _stripe()
    except Exception as e:  # the library is optional; the rest of the site runs without it
        out["error"] = f"the stripe library is not installed on this backend: {e}"
        return out

    try:
        # The cheapest call that proves the key works, and it names the account — which
        # answers the question after "is it valid": is it the RIGHT Stripe account.
        account = _as_dict(stripe.Account.retrieve())
        out["account"] = {
            "id": account.get("id"),
            "name": ((account.get("settings") or {}).get("dashboard") or {}).get("display_name")
                    or account.get("business_profile", {}).get("name") or "",
        }
    except Exception as e:
        out["key_valid"] = False
        out["error"] = f"Stripe rejected the key: {e}"
        return out
    out["key_valid"] = True

    try:
        price = _as_dict(stripe.Price.retrieve(STRIPE_PRICE_ID))
    except Exception as e:
        out["price_valid"] = False
        out["error"] = f"Stripe does not have that price: {e}"
        return out
    out["price_valid"] = True
    recurring = price.get("recurring") or {}
    out["price"] = {
        "amount": _money(price.get("unit_amount"), price.get("currency")),
        "interval": recurring.get("interval") or "one-off",
        "active": bool(price.get("active", True)),
        "livemode": bool(price.get("livemode")),
    }
    # A LIVE KEY WITH A TEST PRICE, which Stripe refuses at checkout with a message about
    # the price not existing — sending you to look at the price, which is fine, rather than
    # at the pair of them. Caught here because both halves are visible in one place.
    if out["key"]["mode"] and out["price"]["livemode"] != (out["key"]["mode"] == "live"):
        out["error"] = (f"the key is in {out['key']['mode']} mode but the price is a "
                        f"{'live' if out['price']['livemode'] else 'test'} price — they "
                        "must match")
        return out

    # THE WEEKLY PRICE, CHECKED THE SAME WAY, because without it the only way to find out
    # whether STRIPE_PRICE_ID_WEEKLY is right is to put a real card into checkout. It is
    # set by hand from a dashboard that shows test and live ids in the same format, so the
    # two mistakes worth catching are a test id against a live key and an id pasted from
    # the wrong product.
    #
    # IT NEVER SETS `error`, AND THAT IS THE POINT. A broken weekly price must not make
    # this endpoint report the whole billing setup as broken — monthly still works, and
    # `configured()` deliberately ignores weekly for the same reason. Its own verdict goes
    # in its own key, where a reader looking for it finds it and a reader checking whether
    # checkout works at all is not misled.
    if STRIPE_PRICE_ID_WEEKLY:
        weekly = {"id_set": True}
        try:
            wp = _as_dict(stripe.Price.retrieve(STRIPE_PRICE_ID_WEEKLY))
        except Exception as e:
            weekly.update(valid=False, error=f"Stripe does not have that price: {e}")
        else:
            wr = wp.get("recurring") or {}
            weekly.update(
                valid=True,
                amount=_money(wp.get("unit_amount"), wp.get("currency")),
                interval=wr.get("interval") or "one-off",
                active=bool(wp.get("active", True)),
                livemode=bool(wp.get("livemode")),
            )
            if out["key"]["mode"] and weekly["livemode"] != (out["key"]["mode"] == "live"):
                weekly["error"] = (
                    f"the key is in {out['key']['mode']} mode but the weekly price is a "
                    f"{'live' if weekly['livemode'] else 'test'} price — they must match")
            elif weekly["interval"] != "week":
                # A MONTHLY ID PASTED INTO THE WEEKLY SLOT charges £20 a month to somebody
                # who pressed a button saying £7 a week, and nothing else here would
                # notice: the id is real, the price is active, the modes agree.
                weekly["error"] = (f"this price bills every {weekly['interval']}, not "
                                   "weekly — it looks like the monthly id")
            elif not weekly["active"]:
                weekly["error"] = "this price is archived in Stripe and cannot be sold"
        out["weekly"] = weekly
    else:
        out["weekly"] = {"id_set": False,
                         "note": "STRIPE_PRICE_ID_WEEKLY is not set — monthly only"}
    if not out["price"]["active"]:
        out["error"] = "that price is archived in Stripe — checkout cannot use it"
        return out
    # A ONE-OFF PRICE ON A SUBSCRIPTION, which fails at checkout rather than charging once.
    if not recurring.get("interval"):
        out["error"] = "that price is not recurring — a subscription needs a recurring price"
        return out
    out["ok"] = True
    return out


def list_subscriptions(limit: int = 2000) -> list:
    """Every subscription on the account, newest first, as plain dicts.

    THE OTHER DIRECTION. Reconciliation cannot start from our own users, because the
    accounts that need it most are exactly the ones no webhook ever reached: they have no
    stripe_customer_id, no subscription id, nothing pointing at Stripe. Stripe is the side
    that knows, so the sweep starts there and matches back — every subscription created
    through create_checkout_session carries `metadata.user_id`, which is the thread.

    `limit` IS A RUNAWAY GUARD, NOT A PAGE SIZE, and it was written as 100 first — which
    stopped the loop at exactly one page and would have left every subscriber past the
    hundredth unreconciled, with nothing anywhere to say so. It is set far above any
    plausible subscriber count, so reaching it means something is wrong rather than that
    the list is long.
    """
    stripe = _stripe()
    out, starting_after = [], None
    while len(out) < limit:
        page = _as_dict(stripe.Subscription.list(
            limit=min(100, limit - len(out)), status="all",
            **({"starting_after": starting_after} if starting_after else {})))
        data = [_as_dict(s) for s in (page.get("data") or [])]
        out.extend(data)
        if not page.get("has_more") or not data:
            break
        starting_after = data[-1].get("id")
    return out


def checkout_error_message(exc: Exception) -> str:
    """What a VISITOR is told when checkout will not start.

    Stripe's own message went straight into a toast on the join page, so the failure the
    owner saw was `Invalid API Key provided: sk_live_`. For him that was the whole
    diagnosis. For everybody else it is a stranger's backend internals in front of a
    payment they were trying to make, and it reads like the site has been compromised.

    So the detail goes to the log and to `check()`, which says it better anyway, and the
    person gets the two facts that concern them: it is not their fault, and they have not
    been charged.
    """
    logger.error("stripe: checkout refused — %s", exc)
    return ("Subscriptions are temporarily unavailable — nothing has been charged. "
            "Please try again in a few minutes.")


def trial_days_for(user: dict, prior_subscription: Optional[bool] = None,
                   plan: Optional[str] = None) -> int:
    """How many free days THIS account gets. Zero once they have subscribed before.

    THE WEEKLY PLAN GETS NO TRIAL, and the arithmetic is the whole reason: a seven-day
    trial on a weekly subscription is the entire first billing period. Somebody takes the
    week, reads the card, and leaves before a charge is ever attempted — so the plan would
    cost money to sell and collect none, which is not a trial, it is a giveaway with a
    payment form attached. On a monthly subscription the same seven days is a quarter of
    one period and the offer works as intended.

    REFUSED HERE RATHER THAN BY NOT OFFERING IT. The join page already decides what to
    PROMISE from this same function, so the promise and the charge cannot disagree — which
    is the failure offerStillStands exists to catch, and the one way this change could
    have made the page worse.

    ONE TRIAL PER CUSTOMER, and the thing that changed is what proves it.

    It used to key on `stripe_customer_id`, which worked only while that field meant "has
    subscribed before" — it was written by the webhook, after a subscription existed. The
    customer is now created at checkout, BEFORE anyone subscribes, so that field now means
    "has opened checkout at least once" and keying a trial on it would deny a free week to
    everybody who started a checkout and thought better of it.

    So the question is asked of Stripe — `prior_subscription`, from has_prior_subscription
    — because Stripe is the side that knows, and its answer cannot be wrong because an
    event went missing. The stored fallback is for the callers that cannot make an API
    call, and errs towards refusing: `had_subscription` is written by apply_subscription
    on every webhook AND every reconcile sweep, and a legacy `stripe_customer_id` on an
    account that predates all of this still means what it used to.
    """
    if not TRIAL_DAYS:
        return 0
    # FROM THE CATALOGUE, not a plan named here. This read `if plan == PLAN_WEEKLY` and
    # the reason was that a seven-day trial on a weekly subscription is the whole first
    # billing period. The same is true of every prepaid band, so the rule lives on the
    # band — see the note on PLANS.
    if not (PLANS.get(plan or PLAN_MONTHLY) or {}).get("trial", True):
        return 0
    if prior_subscription is None:
        prior_subscription = bool((user or {}).get("had_subscription")
                                  or (user or {}).get("stripe_customer_id"))
    return 0 if prior_subscription else TRIAL_DAYS


def has_prior_subscription(customer_id: Optional[str]) -> bool:
    """Has this Stripe customer ever had a subscription, in any state?

    THE AUTHORITATIVE ANSWER to "is this account owed a free week", asked of the only
    party that cannot be out of date about it. A cancelled subscription counts: the whole
    point is that subscribe-cancel-subscribe must not yield a second trial.

    FAILS CLOSED-ISH. A customer with no id has plainly never subscribed, so that is False
    without a call. If Stripe cannot be reached the exception propagates to the caller,
    which falls back to the stored flag rather than guessing in either direction — a blip
    at Stripe must not hand out free weeks, nor deny one to a genuinely new visitor.
    """
    if not customer_id:
        return False
    page = _as_dict(_stripe().Subscription.list(
        customer=customer_id, status="all", limit=1))
    return bool(page.get("data"))


def active_subscriptions(customer_id: Optional[str], exclude_id: Optional[str] = None) -> list:
    """This customer's still-active subscriptions, other than `exclude_id`.

    EXISTS BECAUSE ONE ACCOUNT CAN HOLD TWO. Nothing stops a member subscribing twice —
    a second checkout on the same account is an ordinary Stripe subscription — and this
    module stores a single `stripe_subscription_id`, so it cannot represent the pair. The
    damage is on cancellation: the dead subscription's event arrives, and without this
    check the account is revoked while the live one is still being charged.

    `status="all"` then filtered by `is_active`, rather than asking Stripe for
    `status="active"`: ACTIVE_STATUSES also counts `trialing` and `past_due`, and a
    sibling in either of those is still a subscription keeping somebody in. Asking Stripe
    for the narrow list would revoke a member whose other card payment is retrying.
    """
    if not customer_id:
        return []
    page = _as_dict(_stripe().Subscription.list(customer=customer_id, status="all", limit=100))
    out = []
    for raw in (page.get("data") or []):
        s = _as_dict(raw)
        if s.get("id") != exclude_id and is_active(s.get("status")):
            out.append(s)
    return out


async def _surviving_subscription(customer_id: Optional[str], exclude_id: Optional[str]):
    """(subscription, checked). `checked` is False when Stripe could not be asked at all.

    THE TWO ARE NOT THE SAME ANSWER and the caller must not collapse them. "Asked, and
    there is no other subscription" is a revocation. "Could not ask" is not — see the
    revocation rule in apply_subscription: granting is safe in a way revoking is not, so
    an outage must not lock out a paying member. The reconcile sweep retries every fifteen
    minutes, which is what makes erring this way self-correcting rather than permanent.
    """
    # NOT CONFIGURED IS A REAL ANSWER, not a failed check. With no Stripe there is no
    # second subscription to find, so "none" is true rather than unknown — and treating it
    # as unknown would mean no Stripe member could ever be revoked in a deployment that had
    # billing turned off, which is the opposite of what that state means.
    if not customer_id or not configured():
        return None, True
    try:
        others = await asyncio.to_thread(active_subscriptions, customer_id, exclude_id)
    except Exception:                                   # noqa: BLE001 - reported, not raised
        logger.exception("stripe: could not check for other subscriptions on customer %s "
                         "— leaving access alone", customer_id)
        return None, False
    return (others[0] if others else None), True


def create_customer(user: dict) -> str:
    """Create the Stripe customer for an account that has none, and return its id.

    CREATED BY US, BEFORE CHECKOUT, and that is the fix. Stripe used to mint the customer
    itself from `customer_email` when the session was paid, and we learned its id only
    from the webhook — so an account whose webhook never arrived had no customer id, and
    the next checkout made a SECOND Stripe customer with the same email and a fresh free
    trial attached. Three accounts sat in exactly that state this morning.

    Doing it here means the id exists before the person ever reaches Stripe's page, so it
    can be written down first and the one-trial rule stops depending on a delivery.
    """
    cust = _as_dict(_stripe().Customer.create(
        email=(user or {}).get("email") or None,
        name=(user or {}).get("name") or None,
        # So a customer found in the Stripe dashboard can be traced back to an account
        # here without going through a subscription.
        metadata={"user_id": user["user_id"]},
    ))
    return cust["id"]


async def backfill_had_subscription(db) -> int:
    """Stamp `had_subscription` on everyone who already has a Stripe customer.

    RUNS AT BOOT, ONCE, AND CLOSES A WINDOW THAT WOULD OTHERWISE OPEN AT DEPLOY. Trial
    eligibility on the join page moves from `has_billing` to `had_subscription`, and until
    a reconcile sweep has written that flag, every existing ex-subscriber would be offered
    a free week the backend would then refuse — the page promising what checkout will not
    grant, which is the one failure trialOffer.js exists to prevent.

    Before this change `stripe_customer_id` could only have been written by the webhook,
    i.e. only for an account that really did subscribe, so it is a safe source here. It is
    NOT a safe source afterwards, which is why this is a one-time backfill and not the
    rule.
    """
    res = await db.users.update_many(
        {"stripe_customer_id": {"$exists": True, "$ne": None},
         "had_subscription": {"$exists": False}},
        {"$set": {"had_subscription": True}})
    if res.modified_count:
        logger.info("billing: marked %d existing customer(s) as having subscribed before",
                    res.modified_count)
    return res.modified_count


def _stripe():
    """Imported lazily so the app still boots with Stripe uninstalled or unconfigured.

    Everything else on the site is public and must keep working; a billing dependency
    that can take the whole API down on import is a bad trade for a paid extra."""
    import stripe
    stripe.api_key = STRIPE_SECRET_KEY
    return stripe


def is_active(status: Optional[str]) -> bool:
    return status in ACTIVE_STATUSES


def create_checkout_session(user: dict, customer_id: str, trial_days: int = 0,
                            plan: Optional[str] = None) -> str:
    """A Checkout Session tied to THIS account, and the reason sign-in comes first.

    `client_reference_id` carries our user id through Stripe and back on the webhook,
    which is what the old Payment Link could never do: it took the money and told us
    nothing about who had paid.

    THE CUSTOMER AND THE TRIAL ARE BOTH DECIDED BY THE CALLER, and passed in rather than
    worked out here. The caller is the one that can write the customer id down before the
    person is redirected, and the one that has to give the signup window the same answer
    about whether this is a trial — two decisions that must not be made twice and risk
    disagreeing. `customer_email` is gone with them: it was how Stripe minted a second
    customer for an account whose webhook never landed.
    """
    # THE PLAN IS RESOLVED TO A PRICE HERE, and an unconfigured one falls back to monthly
    # rather than sending Stripe an empty `price` — which answers "No such price: ''", a
    # 502 the visitor reads as the site being broken. See price_for.
    price_id = price_for(plan) or STRIPE_PRICE_ID
    session = _stripe().checkout.Session.create(
        mode="subscription",
        line_items=[{"price": price_id, "quantity": 1}],
        client_reference_id=user["user_id"],
        customer=customer_id,
        success_url=f"{SITE_URL}/account?checkout=success",
        cancel_url=f"{SITE_URL}/join?checkout=cancelled",
        allow_promotion_codes=True,
        # So a cancellation made in the portal reaches us even if the customer never
        # returns to the site.
        subscription_data={
            # THE PLAN IS WRITTEN DOWN WITH THE SUBSCRIPTION. Stripe knows the price, but
            # "which plan did this person take" becomes a lookup through the price
            # catalogue months later when somebody asks why a renewal is weekly. Recording
            # the word costs nothing and answers it from the subscription itself.
            "metadata": {"user_id": user["user_id"],
                         "plan": plan or PLAN_MONTHLY},
            # Omitted entirely rather than sent as 0, because Stripe rejects
            # trial_period_days=0.
            **({"trial_period_days": trial_days} if trial_days else {}),
        },
        metadata={"user_id": user["user_id"]},
    )
    # Through the boundary like everything else. `session.url` happens to work on a Stripe
    # object, which is exactly why it survived the sweep that fixed the webhook — attribute
    # access looks fine until the library changes what it returns, and this one value is
    # the redirect that the entire signup depends on.
    return _as_dict(session)["url"]


#: The buttons the tip page offers, in whole pounds.
TIP_AMOUNTS = (3, 5, 10, 20, 50, 100)

#: The range a CUSTOM tip may fall in, whole pounds. The amount is built into the line item
#: with price_data, so any figure works without a price in the Stripe dashboard. £2 is the
#: floor because Stripe's fee (about 1.5% + 20p on a UK card) takes too much of a £1 tip;
#: £500 is a ceiling against a typo (500 meant as 5.00) rather than a limit on generosity.
TIP_MIN = 2
TIP_MAX = 500


def valid_tip(amount) -> bool:
    """A whole number of pounds inside TIP_MIN..TIP_MAX. Booleans are not amounts."""
    return (isinstance(amount, int) and not isinstance(amount, bool)
            and TIP_MIN <= amount <= TIP_MAX)

#: Where the tip page lives, for Stripe's return links when SITE_URL is not set.
TIP_SITE_FALLBACK = "https://www.thecornermodel.com"


def create_tip_session(amount: int, user_id: Optional[str] = None) -> str:
    """A one-off Checkout Session for a tip. Returns the Stripe-hosted URL.

    A TIP NEVER TOUCHES MEMBERSHIP. It is mode="payment" with no subscription, and it
    carries no `client_reference_id`, so the webhook's checkout.session.completed branch
    finds neither a user nor a subscription and changes nothing. The signed-in account,
    if there is one, rides in metadata only, where nothing reads it but a person looking
    at the payment in Stripe.

    `price_data` builds the line item on the spot, so no product or price has to exist
    in the dashboard first.
    """
    if not valid_tip(amount):
        raise ValueError(f"tip must be a whole number of pounds from {TIP_MIN} to {TIP_MAX}")
    site = SITE_URL or TIP_SITE_FALLBACK
    meta = {"kind": "tip", **({"user_id": user_id} if user_id else {})}
    session = _stripe().checkout.Session.create(
        mode="payment",
        # The button on Stripe's page reads "Donate" rather than "Pay".
        submit_type="donate",
        line_items=[{
            "price_data": {
                "currency": "gbp",
                "unit_amount": amount * 100,
                "product_data": {"name": "Tip - The Corner Model"},
            },
            "quantity": 1,
        }],
        success_url=f"{site}/tip?thanks=1",
        cancel_url=f"{site}/tip",
        metadata=meta,
        payment_intent_data={"description": "Tip - The Corner Model", "metadata": meta},
    )
    return _as_dict(session)["url"]


def create_portal_session(customer_id: str) -> str:
    """Stripe's own billing portal: cancel, change card, download invoices.

    Cancellation is not implemented here on purpose. Stripe's portal is hosted, already
    handles the confirmation flow and the proration rules, and keeps card details off
    this codebase entirely. Writing our own cancel button would mean owning all of that
    to end up somewhere worse.
    """
    return _stripe().billing_portal.Session.create(
        customer=customer_id,
        return_url=f"{SITE_URL}/account",
    ).url


def _upgrade_portal_config(price_id: str) -> str:
    """The portal configuration that allows a move to this price, found or made.

    ITS OWN CONFIGURATION, not the account's default, so that nobody has to turn plan
    switching on in the dashboard and "Update card or view invoices" keeps offering
    exactly what it did. Looked up by metadata before creating, because one per upgrade
    click would pile up in Stripe for ever.

    CHARGED NOW, LESS WHAT IS UNUSED (`always_invoice`). The alternative puts the
    difference on the next bill, which unlocks the board today for money that arrives in a
    month or never does. A free trial carries on as a trial: they were promised those days.
    """
    stripe = _stripe()
    page = _as_dict(stripe.billing_portal.Configuration.list(active=True, limit=100))
    for raw in page.get("data") or []:
        c = _as_dict(raw)
        if (c.get("metadata") or {}).get("premium_upgrade") == price_id:
            return c["id"]
    product = _as_dict(stripe.Price.retrieve(price_id)).get("product")
    if not isinstance(product, str):
        product = _as_dict(product).get("id")
    return _as_dict(stripe.billing_portal.Configuration.create(
        metadata={"premium_upgrade": price_id},
        default_return_url=f"{SITE_URL}/account",
        features={
            "invoice_history": {"enabled": True},
            "payment_method_update": {"enabled": True},
            "subscription_update": {
                "enabled": True, "default_allowed_updates": ["price"],
                "products": [{"product": product, "prices": [price_id]}],
                "proration_behavior": "always_invoice",
                "trial_update_behavior": "continue_trial"}},
    ))["id"]


class UpgradeRefused(Exception):
    """Said to the member as written, so it has to be a sentence they can act on."""


def create_upgrade_session(sub: dict) -> str:
    """A Stripe page asking this subscriber to confirm the move to premium.

    STRIPE ASKS, NOT US. The page shows the exact amount due today after what is unused on
    the current plan, and nothing changes until they confirm it there. Changing the price
    from here on a button press would charge a card for a sum nobody had been shown.
    """
    price_id = _price_id(premium_plan() or "")
    if not price_id:
        raise UpgradeRefused("Premium isn't on sale yet.")
    if sub.get("status") == "past_due":
        raise UpgradeRefused("Your last payment didn't go through. Update your card first, "
                             "then upgrade.")
    if not is_active(sub.get("status")):
        raise UpgradeRefused("This subscription has ended. Start a new one from the join page.")
    if sub.get("cancel_at_period_end"):
        raise UpgradeRefused("Your subscription is set to end. Resume it on your account page "
                             "first, then upgrade.")
    item = _item(sub).get("id")
    if not item:
        raise RuntimeError("subscription has no items")
    config = _upgrade_portal_config(price_id)
    # Harmless if they back out: tier_of only honours it when it matches the price paid.
    _stripe().Subscription.modify(sub["id"], metadata={"premium_price": price_id})
    return _as_dict(_stripe().billing_portal.Session.create(
        customer=sub["customer"], configuration=config, return_url=f"{SITE_URL}/account",
        flow_data={
            "type": "subscription_update_confirm",
            "subscription_update_confirm": {
                "subscription": sub["id"],
                "items": [{"id": item, "price": price_id, "quantity": 1}]},
            "after_completion": {
                "type": "redirect",
                "redirect": {"return_url": f"{SITE_URL}/account?upgrade=success"}}},
    ))["url"]


def set_cancel_at_period_end(subscription_id: str, cancelling: bool) -> dict:
    """Schedule a cancellation, or call one off. Returns the updated subscription.

    AT PERIOD END, NEVER IMMEDIATELY. Someone cancelling on day 2 of a month they have
    paid for should keep the other 28 days — ending it there and then would be taking
    money for nothing and would turn every cancellation into a refund conversation.
    Stripe stops billing at the end of the period and access follows.

    Reversible on purpose: `cancelling=False` puts the subscription back. A cancellation
    that cannot be undone without contacting you is the same trap as a cancellation that
    cannot be done without contacting you, only pointed the other way.
    """
    # Returned as a dict, because the caller hands it straight to apply_subscription and
    # reads .get("cancel_at_period_end") off it — both of which raise on a Stripe object.
    # Cancelling from the account page was broken by the same bug as the webhook.
    return _as_dict(_stripe().Subscription.modify(subscription_id,
                                                  cancel_at_period_end=cancelling))


def verify_event(payload: bytes, signature: Optional[str]) -> dict:
    """Parse a webhook, or raise.

    The signature check is not optional and there is no unsigned fallback. This endpoint
    grants and revokes paid access and is open to the internet by necessity — Stripe
    cannot authenticate to us. Without verification, anyone who finds the URL can post
    themselves a subscription, or post one that cancels somebody else's.
    """
    if not STRIPE_WEBHOOK_SECRET:
        raise RuntimeError("STRIPE_WEBHOOK_SECRET is not set — refusing to trust a webhook")
    stripe = _stripe()
    # A PLAIN DICT, ALL THE WAY DOWN. construct_event returns a stripe.Event, and on
    # stripe-python 8+ its nested objects raise TypeError on .get — so the handler's very
    # first read, obj.get("client_reference_id"), was a 500. Every webhook Stripe sent was
    # failing, Stripe was retrying them, and the first person to start a trial sat on a
    # "setting up your membership…" spinner over an account that never became one.
    #
    # Converted HERE, at the one place events enter, rather than defensively at each read:
    # a handler written against dicts is then correct by construction.
    return _as_dict(stripe.Webhook.construct_event(payload, signature, STRIPE_WEBHOOK_SECRET))


def _sub_fields(sub: dict) -> dict:
    status = sub.get("status")
    period_end = sub.get("current_period_end")
    return {
        "stripe_subscription_id": sub.get("id"),
        "subscription_status": status,
        "subscription_ends_at": (
            datetime.fromtimestamp(period_end, tz=timezone.utc).isoformat() if period_end else None
        ),
        # Set when someone cancels but has paid to the end of the period — they keep
        # access until then, and the account page says so rather than implying they were
        # cut off early.
        "cancel_at_period_end": bool(sub.get("cancel_at_period_end")),
    }


async def grandfather_existing_members(db) -> dict:
    """Stamp everyone who already had access, once, so a later change cannot take it.

    Before this, membership was a flag with no provenance. That was survivable while
    nothing could clear the flag; it stops being survivable the moment a webhook can.
    Someone who paid last year and has no Stripe subscription must not be revoked by an
    event, and "has no member_source" is too fragile a thing to rest that on — one later
    code path setting the field for an unrelated reason would quietly remove the
    protection from every one of them.

    So they are marked explicitly, and `grandfathered` is checked directly by
    apply_subscription rather than being inferred from what a document lacks.

    Runs on boot and is idempotent: the query matches only members not yet stamped, so
    the second and every subsequent boot is a no-op. On boot rather than in a script
    because a migration you have to remember to run is a migration that gets forgotten,
    and the cost of forgetting this one is locking out paying customers.
    """
    res = await db.users.update_many(
        {"member": True, "member_source": {"$exists": False}},
        {"$set": {"member_source": MEMBER_SOURCE_LEGACY, "grandfathered": True,
                  "grandfathered_at": datetime.now(timezone.utc).isoformat()}},
    )
    # ALWAYS LOGGED, including when it changed nothing.
    #
    # This line is what an operator reads to decide whether it is safe to point Stripe's
    # webhook at this deploy. Logging only when modified_count > 0 made "no line in the
    # log" mean either "ran fine, nothing to do" or "never ran at all" — and those want
    # opposite responses, one of them being "do not enable the webhook yet". A check
    # whose negative result is ambiguous is not a check.
    protected = await db.users.count_documents({"member": True, "grandfathered": True})
    members = await db.users.count_documents({"member": True})
    logger.info("billing: grandfathering complete — %d newly marked, %d of %d member(s) "
                "now protected from Stripe revocation", res.modified_count, protected, members)
    return {"grandfathered": res.modified_count, "protected": protected, "members": members}


async def apply_subscription(db, sub: dict, user_id: Optional[str] = None) -> dict:
    """Bring one account's membership into line with one Stripe subscription.

    Finds the account by the subscription's metadata, then its customer id — never by
    email, for the reason given in create_checkout_session.

    THE REVOCATION RULE. Membership is only ever taken away from an account whose
    `member_source` is "stripe" AND which is not grandfathered. A comp, a legacy account,
    and anyone who had access before billing existed are left alone even when a Stripe
    event says otherwise, because a wrongly-matched event must not be able to lock out
    someone who paid. Granting is safe in a way revoking is not, so the two are not
    symmetrical here and should not be made so.

    Grandfathering outranks the source deliberately. Someone who had access before, then
    later subscribes, keeps what they already had if they cancel — they are not made
    worse off by having paid you.
    """
    customer_id = sub.get("customer")
    uid = user_id or (sub.get("metadata") or {}).get("user_id")
    query = {"user_id": uid} if uid else {"stripe_customer_id": customer_id}
    account = await db.users.find_one(query, {"_id": 0})
    if not account and customer_id:
        account = await db.users.find_one({"stripe_customer_id": customer_id}, {"_id": 0})
    if not account:
        logger.warning("stripe: no account for subscription %s (customer %s)",
                       sub.get("id"), customer_id)
        return {"matched": False}

    # `had_subscription` IS SET WHATEVER THE STATUS, INCLUDING A CANCELLED ONE. It is what
    # trial eligibility now reads, and the case it exists for is subscribe, cancel,
    # subscribe again — so a lapsed subscription has to leave the mark that stops a second
    # free week. Never unset, for the same reason.
    fields = {**_sub_fields(sub), "stripe_customer_id": customer_id,
              "had_subscription": True}

    # WHEN THIS ACCOUNT'S FREE WEEK BEGAN, written once and never rewritten. It is what
    # trial_cap counts, so it is the difference between "ten trials this week" being a
    # fact and being an estimate.
    #
    # STRIPE'S OWN `trial_start`, NOT NOW, and the reconcile sweep is why. That sweep runs
    # every twenty minutes and re-applies every subscription it finds, so it can be the
    # first thing to see a trial that began days ago — on an instance that was asleep when
    # the webhook arrived, which this backend normally is. Stamping the moment we noticed
    # would file last Tuesday's trial under this week and eat a slot from it.
    #
    # Never overwritten, for the same reason `had_subscription` is not: the first trial is
    # the one that counts, and a later event about the same account must not move it into
    # a week it did not happen in.
    if trial_cap.started_trial(sub) and not account.get(trial_cap.STARTED_FIELD):
        began = sub.get("trial_start")
        fields[trial_cap.STARTED_FIELD] = (
            datetime.fromtimestamp(began, tz=timezone.utc).isoformat() if began
            else datetime.now(timezone.utc).isoformat())

    active = is_active(sub.get("status"))

    if active:
        fields["member"] = True
        # The source becomes "stripe" because that is now true, but `grandfathered` is
        # never unset — see the revocation rule above.
        fields["member_source"] = MEMBER_SOURCE_STRIPE
        # WHICH TIER THIS SUBSCRIPTION BUYS, read from the plan recorded on the
        # subscription when it was created. create_checkout_session writes that word into
        # subscription metadata precisely so this does not become a lookup through the
        # price catalogue months later.
        #
        # A SUBSCRIPTION WITH NO PLAN READS AS STANDARD, which is every subscription that
        # predates the premium band, and is why existing subscribers need no migration:
        # their metadata says "monthly" or nothing, both of which are standard, and their
        # price is untouched.
        fields["tier"] = tier_of(sub)
        if not account.get("member_since"):
            fields["member_since"] = datetime.now(timezone.utc).isoformat()
    elif account.get("grandfathered"):
        # Had access before any of this existed. Nothing Stripe says can take it away —
        # including a cancellation of a subscription they took out later.
        logger.info("stripe: subscription %s ended but %s is grandfathered — access kept",
                    sub.get("id"), account["user_id"])
    elif account.get("member_source") == MEMBER_SOURCE_STRIPE:
        # Their access came from a Stripe subscription and THIS one has ended — but this
        # account may hold more than one. A member who subscribed twice, or who cancelled
        # and immediately resubscribed, has a live subscription and a dead one, and
        # revoking on the dead one's event cuts off someone who is still being charged.
        survivor, checked = await _surviving_subscription(customer_id, sub.get("id"))
        if survivor:
            # The account describes the subscription KEEPING THEM IN, not the one that
            # ended. Leaving the dead one's id and "canceled" status on the record would
            # show a cancelled subscription on the account page of an active member, and
            # would hand the next cancellation the wrong id to exclude.
            fields.update(_sub_fields(survivor))
            fields["member"] = True
            # The tier of the subscription KEEPING THEM IN, not the one that ended. A
            # premium member who also held a lapsed standard subscription must not be
            # demoted by the standard one's event, and vice versa.
            fields["tier"] = tier_of(survivor)
            logger.info("stripe: subscription %s ended but %s still holds active %s "
                        "— access kept", sub.get("id"), account["user_id"], survivor.get("id"))
        elif not checked:
            # Stripe could not be asked. Not a revocation — see _surviving_subscription.
            # The subscription fields still record that THIS one ended, which is true; the
            # quarter-hourly reconcile settles the membership question on its next pass.
            logger.warning("stripe: subscription %s ended for %s but the other-subscription "
                           "check failed — access left as it was, pending reconcile",
                           sub.get("id"), account["user_id"])
        else:
            fields["member"] = False
            fields["member_ended_at"] = datetime.now(timezone.utc).isoformat()
            # Back to standard as the membership ends, so a premium flag cannot outlive
            # the subscription that bought it — a later comp grants membership, and it
            # must not silently grant the premium band with it.
            fields["tier"] = TIER_STANDARD
    else:
        # A comp that also happens to have a lapsed subscription. Record the subscription
        # state, change nothing about their access.
        logger.info("stripe: subscription %s lapsed but %s is a %s member — access kept",
                    sub.get("id"), account["user_id"], account.get("member_source") or "legacy")

    await db.users.update_one({"user_id": account["user_id"]}, {"$set": fields})
    return {"matched": True, "user_id": account["user_id"],
            "member": fields.get("member", account.get("member")), "status": sub.get("status")}
