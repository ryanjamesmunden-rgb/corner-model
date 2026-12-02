# The Corner Model 2.0 — Self-Hosting / Handover Guide

This is everything needed to run the app on your own hosting after exporting the code.

## Stack
- **Frontend**: React (Create React App) + Tailwind + shadcn/ui. Talks to the backend via `REACT_APP_BACKEND_URL`.
- **Backend**: FastAPI (Python). All routes are prefixed with `/api`.
- **Database**: MongoDB.
- **Scheduler**: APScheduler cron inside the backend (data sync at 07:00 & 19:00 UTC, plus a self-heal sync on boot).

---

## 1. Environment variables

### `backend/.env`
| Key | Required | What it is |
|---|---|---|
| `MONGO_URL` | ✅ | MongoDB connection string (e.g. `mongodb://localhost:27017` or an Atlas SRV URL). |
| `DB_NAME` | ✅ | Database name (any name, e.g. `corner_model`). |
| `API_FOOTBALL_KEY` | ✅ | Your API-Football key (see §3). Without it, no real data syncs. |
| `API_FOOTBALL_SEASON` | ✅ | Season year the sync should target (e.g. `2026`). |
| `CORS_ORIGINS` | ✅ | Comma-separated list of allowed frontend origins, e.g. `https://your-site.com`. Use `*` only for quick testing. |
| `ANTHROPIC_API_KEY` | optional | Enables the "Why this angle?" explainer (see §4). Without it that one endpoint returns 503. |

> Deployment (Railway + Vercel), the scheduled jobs, and the `/api/health` check are documented in [DEPLOY.md](DEPLOY.md).

### `frontend/.env`
| Key | Required | What it is |
|---|---|---|
| `REACT_APP_BACKEND_URL` | ✅ | Public base URL of your backend, **without** a trailing `/api` (the app appends `/api`). E.g. `https://api.your-site.com`. |

> Note: On this platform an ingress routes `/api/*` to the backend and everything else to the frontend. On your own host you must reproduce that: either run frontend + backend behind one domain with `/api` proxied to the backend, or point `REACT_APP_BACKEND_URL` directly at the backend's public URL and set `CORS_ORIGINS` to the frontend origin.

---

## 2. Running it

```bash
# Backend
cd backend
pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 8001

# Frontend
cd frontend
yarn install
yarn start          # dev
# or: yarn build    # production build in frontend/build
```

On first boot with real data missing/stale, the backend auto-launches the API-Football sync. To force a full sync manually:
```bash
cd backend && python sync_real.py            # all leagues
cd backend && python sync_real.py eng-pl      # one league
```

---

## 3. External dependency #1 — API-Football (REQUIRED)

- The app's real corner/shots/goals data comes from **API-Football** (https://www.api-football.com/). You need your own key.
- Set `API_FOOTBALL_KEY` and `API_FOOTBALL_SEASON` in `backend/.env`.
- A **Pro plan** is recommended (the app syncs 27 leagues twice daily; the free tier's daily request cap is too low). The app already minimises calls with a permanent `fixture_stats` cache (finished games are fetched once) — so recurring syncs are cheap, but the initial full sync is heavy.
- League set is defined in `backend/sync_real.py` (`LEAGUE_META`) and `MANAGED_LEAGUE_IDS` in `backend/server.py`. Trim these if you want fewer leagues / fewer API calls.

## 4. External dependency #2 — Claude explainer (OPTIONAL)

The "Why this angle?" button on Quick Scan uses Claude, through the **official Anthropic
SDK** (`anthropic`, already in `requirements.txt`). Set `ANTHROPIC_API_KEY` to enable it —
get a key at https://console.anthropic.com/.

Without the key the endpoint returns 503 and nothing else is affected: Best Teams,
Streaks, Chase Board, Picks and the Daily 2 ledger all work without it.

Implementation notes (`explain_pick` in `backend/server.py`): one shared
`AsyncAnthropic` client, `claude-opus-5` at `effort: "low"` (the answer is two
sentences, so low effort keeps a per-pick endpoint cheap), server-side refusal
fallbacks enabled, responses cached in `db.explanations` by a server-derived stats
hash, and a 20/minute per-user throttle on uncached calls.

> The Emergent LLM key and the `emergentintegrations` library are gone — they only ever
> worked inside Emergent, and the library was never in `requirements.txt`, so this
> endpoint was failing on any independent host.

> Emergent auth has also been removed: the app is public, with no sign-in. See §6 if you
> want to reintroduce accounts.

---

## 5. Seed / utility scripts (in `backend/`)
- `sync_real.py` — pulls real teams/fixtures/stats from API-Football (the main data job).
- `seed_picks.py` / `seed_manual_picks.py` — seed the Picks board.
- `settle_picks.py` — auto-settles picks Win/Loss from real results.
- `backfill_fh.py` / `backfill_goals.py` / `backfill_rounds.py` — one-off DB backfills (no API calls).
- `backfill_shots.py` — fills shot-volume features (shots, shots on target, blocked shots, dangerous attacks) onto this season's cached fixtures, then projects them onto `teams.real_matches`. **Spends one statistics call per un-filled fixture**, so it is capped per league (`--limit N`) and resumable; `--project-only` re-runs the DB half with no API calls.
- `reseed_odds.py` / `seed_team_odds.py` — placeholder-odds generators (optional; not needed since the app now leads with averages/streaks).
- `tune_model.py` / `probe_leagues.py` — analysis helpers.
- `measure_features.py` — offline walk-forward test of whether the shot-volume features (blocked shots, shots on target) improve corner prediction against the live v2 model. DB-only, no API calls, changes nothing. Guards against the three ways this measurement lies to you: same-sample scoring, mean-neutral intent terms, and a shuffled-feature placebo.

## 6. Auth note (important for independent hosting)
This build authenticates via **Emergent-managed Google OAuth** (`EMERGENT_SESSION_URL` in `server.py`). That endpoint is Emergent-only. For your own site, replace `/api/auth/session` with your own OAuth/JWT flow and keep the existing session-cookie pattern (`session_token` httpOnly cookie, `user_sessions` collection). Everything downstream reads the user from `get_current_user`, so only that one function + the login page need changing.

## 7. Data model (MongoDB collections)
`leagues`, `teams` (with `real_matches`), `fixtures`, `odds`, `users`, `user_sessions`, `picks`, `bets`, `sync_runs`, `fixture_stats` (permanent finished-match cache), `explanations` (LLM cache), `meta` (sync lock).

## 8. Payments, the free trial, and the Telegram bot

Everything in this section is set on the BACKEND host (Render). None of it is compiled into
the frontend — the page reads it from `/api/config` at runtime, which is deliberate: a page
advertising an offer the checkout cannot grant is the failure this whole area is designed
against, and build-time values drift from the server that enforces them.

### 8.1 Stripe (required for subscriptions)

| Key | Required | What it is |
|---|---|---|
| `STRIPE_SECRET_KEY` | ✅ | Secret key, `sk_live_…`. From [dashboard.stripe.com/apikeys](https://dashboard.stripe.com/apikeys). |
| `STRIPE_PRICE_ID` | ✅ | The recurring PRICE, `price_…` — not the product, which is `prod_…`. From the product's page. |
| `STRIPE_WEBHOOK_SECRET` | ✅ | Signing secret, `whsec_…`, created with the endpoint below. |
| `JOIN_URL` | fallback | A bare Stripe Payment Link, used ONLY while the three above are unset. |

**Until all three are set, `/api/config` reports `stripe_ready: false`** and the join page
falls back to `JOIN_URL`. That link is configured in the Stripe dashboard, so it carries no
trial and cannot be tied to an account — which means the trial, the signup window and the
account-linked channel invite are all unreachable, because every one of them hangs off the
Checkout Session the Payment Link bypasses. The page is honest about this and stops
advertising the trial (see `lib/trialOffer`), but the fix is to set the keys.

**The webhook endpoint.** In Stripe → Developers → Webhooks, add
`https://<your-backend>/api/billing/webhook` and subscribe to exactly:

- `checkout.session.completed`
- `customer.subscription.created`
- `customer.subscription.updated`
- `customer.subscription.deleted`

The signature check is not optional and has no unsigned fallback — this endpoint grants and
revokes paid access and is open to the internet by necessity, so without `STRIPE_WEBHOOK_SECRET`
it refuses everything.

**A WRONG secret looks exactly like no webhook at all, and that cost two weeks.** Between 15
and 29 Sep 2026 every delivery was refused with `SignatureVerificationError`: Stripe was
calling constantly and `STRIPE_WEBHOOK_SECRET` no longer matched the signing secret on the
endpoint. Nothing failed loudly, because from the outside "Stripe has never called" and
"Stripe calls and is turned away at the door" are the same silence.

A secret drifts for ordinary reasons. Deleting and recreating the endpoint mints a new one.
Test and live mode have entirely separate secrets. A trailing space on the paste fails
identically.

**So check it rather than assume it.** Two ways, both read-only:

- The `signup_audit` harness prints every Stripe event received, with the rejection reason.
- `check_setup.yml` prints one line: whether the last delivery was accepted or refused, and
  what to do about it.

**There IS a backstop, and it is why this did not lock anybody out.** `_reconcile_billing`
runs every 15 minutes, asks Stripe directly for every subscription, and grants or revokes
membership from the answer. A missed or refused webhook therefore self-heals within a quarter
of an hour — access is late rather than absent.

That is a safety net and not a substitute. **Stripe disables endpoints that keep failing**,
and once it does the sweep is the only path left, with nothing behind it.

#### It happened: the endpoint was disabled on 1 October 2026

Nine consecutive days of failures from 15 September, and Stripe turned the endpoint off.
Nobody lost access — the 15-minute sweep carried it the whole time — but the fast path was
gone and would have stayed gone silently.

**To bring it back, in this order:**

1. **Stripe → Developers → Webhooks → the live endpoint → Signing secret.** Reveal it, copy
   the `whsec_…` value.
2. **Render → the service → Environment → `STRIPE_WEBHOOK_SECRET`.** Paste it, save, let the
   service redeploy. A mismatched secret is the original cause: every delivery is refused
   with a signature error, which is a 400, which Stripe counts as a failure.
3. **Back in Stripe, click Enable on the endpoint.** It stays disabled until you do — fixing
   the secret alone does not re-enable it.
4. **Confirm.** Run the `signup_audit` harness: it reads `db.billing_events` and reports
   failed rows first. A clean run with recent rows means deliveries are landing again.

**Two separate causes, and both are fixed:**

- The **secret drifting** is yours to fix, with the steps above.
- The **handler returning 500** was ours. Past the signature check it calls Stripe, writes to
  Mongo and talks to Telegram, and any of those raising returned a 500 — which Stripe retries
  for days and eventually disables the endpoint over. A verified event now always answers
  200: the error is recorded in `db.billing_events` and the sweep re-applies it. A retry
  would only have hit the same bug with the same payload.

### 8.2 The trial and the signup window

| Key | Default | What it is |
|---|---|---|
| `TRIAL_DAYS` | `7` | Free days on a first subscription. `0` turns the trial off. |
| `TRIAL_CAP` | `10` | Free trials a week, Monday to Monday, London. `0` turns the cap off. |
| `SIGNUP_DAY` | `0` (always open) | ISO weekday the door is open, so trials start as a weekly cohort. `0` turns the window off. |
| `SIGNUP_SCOPE` | `trial` | `trial` gates only checkouts that would start one; `all` gates everybody. |

**Leave all four unset.** Each defaults to the intended policy, and an explicit value only
creates something that can drift out of step later. They exist to be changed deliberately,
not to be set on day one.

**`TRIAL_CAP` rations the free week, not the product.** When the week's allowance is gone the
join page withdraws the trial copy and offers a waiting list instead — and both plans stay on
sale at full price the whole time. That is the difference between it and `SIGNUP_DAY`, which
shut the door entirely and had its default turned off for exactly that reason.

What counts against the allowance is a trial that **started**, stamped on the account as
`trial_started_at` by `apply_subscription` from Stripe's own `trial_start`. Checkouts that
were opened and abandoned do not count — if they did, ten people changing their minds would
hold the door shut against every real buyer behind them, and nothing on the site would say
why. The cost of that choice is that a burst can overshoot by a few, since the count cannot
include somebody who has not finished paying yet.

The weekly plan is unaffected: it never carried a trial, so there is nothing to withdraw and
it is available every day of the week.

The waiting list lives at `GET /api/waitlist/all?token=$TOOLS_TOKEN`, oldest first. **Nothing
emails the people on it** — there is no mail sender in this backend. Joining notifies the
owner on Telegram (`TELEGRAM_OWNER_CHAT_ID`), and admitting someone is a manual act. The join
page says so rather than implying an invite that cannot arrive.

**`SIGNUP_DAY` defaulted to `1` until 28 Sep 2026, and the reason it no longer does is worth
knowing before you set it back.** `SIGNUP_SCOPE=trial` reads as "anyone willing to pay full
price can join any day". It is not: `billing.trial_days_for` offers every account with no
prior subscription a trial, and there is no way to decline one — so a brand-new visitor was
always a trial signup and always waited. Six days in seven the door was shut to everybody who
had never subscribed, which is the entire audience the join page is written for. The people
`scope=trial` actually lets through are RETURNING ex-subscribers.

Set `SIGNUP_DAY=1` to bring the cohort back. The machinery is untouched and the case for it
is still sound — see the note at the top of `backend/signup.py` — but it is a decision about
the business, so make it knowing who it stops.

One trial per account, keyed on whether a Stripe customer has ever existed for it —
cancelling and resubscribing does not earn another. A different Google account does; that is
a known and accepted gap (see `billing.trial_days_for`).

### 8.3 Telegram

| Key | Required for | What it is |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | everything | From @BotFather. |
| `TELEGRAM_WEBHOOK_SECRET` | inbound | Any long random string. NOT the bot token — it is handed to Telegram to echo back. |
| `TELEGRAM_CHAT_ID` | the daily posts | Where drafts and the angle menu are sent. |
| `TELEGRAM_VIP_CHAT_ID` | channel invites | The paid channel, `-100…`. The bot must be an ADMIN of it with "invite users via link". |
| `TELEGRAM_SLIP_CHAT_ID` | optional | A separate channel for the morning board. Falls back to `TELEGRAM_CHAT_ID`. |

After setting these, register once:

```
POST https://<your-backend>/api/telegram/register?token=<TOOLS_TOKEN>
```

That one call does three things: points Telegram at the webhook, asks for `chat_member`
updates, and publishes the bot's menu. `chat_member` has to be requested by name and its
absence is silent — without it nothing records which Telegram account joined on which
invite, and a lapsed member cannot be removed because nobody knows which member they are.

### 8.4 Checking it

```
GET https://<your-backend>/api/config                      # public
GET https://<your-backend>/api/telegram/status?token=…     # tools token
```

`/api/config` should report `stripe_ready: true` and `trial_days: 7`.
`/api/telegram/status` should report `vip_channel.can_invite: true` and
`member_updates: true`. The channel check asks Telegram rather than guessing, and reports
"in the channel but not an admin" separately from "an admin without the invite permission",
because those fail identically and have different fixes.

---

### TL;DR of what you must supply on the new host
1. A **MongoDB** (Atlas free tier is fine to start).
2. Your **API-Football key** + season → `backend/.env`.
3. Set `REACT_APP_BACKEND_URL` (frontend) and `CORS_ORIGINS` (backend) to your domains.
4. Optional: your **Anthropic key** if you keep the Claude explainer (else drop it).
5. Replace the Emergent Google-auth session endpoint with your own auth.
