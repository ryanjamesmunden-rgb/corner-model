import { useState, useEffect, useRef } from "react";
import { Link, useNavigate } from "react-router-dom";
import { CornerDownRight, Check, ExternalLink, ArrowRight, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import Faq from "@/components/Faq";
import { supportPhrase } from "@/lib/support";
import { trialOffer, offerStillStands } from "@/lib/trialOffer";
import { closedNotice } from "@/lib/signupWindow";
import {
  summarise, totalLabel, periodNote, signedUnits, unitsTone,
} from "@/lib/resultsSummary";
import { CHANNEL_RESULTS as RESULTS } from "@/lib/channelResults";
import { useAuth } from "@/context/AuthContext";

// The subscription page the payment link points at.
//
// A bare checkout converts badly — people want to see what they are buying.
//
// THIS PAGE PUBLISHES NO RECORD, on purpose. It used to show the /api/ledger figures, but
// that ledger holds the model's own automated Daily 2 selections — not the picks actually
// sent to the channel, which is the product being sold. Advertising one as the other
// misrepresents the service in both directions, so the section is gone until real picks
// are being logged (POST /api/picks) and there is a record here that IS the product.
//
// The rule if it returns: numbers come from settled picks, never from copy. A figure
// anyone can type is not evidence, and it is the first thing a sceptical buyer tests.
//
// SETUP: set JOIN_URL in the BACKEND environment (Render) to the Stripe payment link.
//
// It used to be REACT_APP_JOIN_URL, compiled into this bundle at build time, and that was
// the wrong place for it. Create React App inlines build-time variables, so changing the
// link needs a rebuild — and Vercel's redeploy reuses the build cache by default, which
// can hand back the previously compiled bundle. The deploy goes green, the value never
// changes, and nothing reports why. That cost an evening.
//
// The backend value wins; the build-time one is kept only as a fallback so an older
// deployment does not lose its link.
const BUILD_JOIN_URL = process.env.REACT_APP_JOIN_URL || "";
const PRICE = "£20";
// WEEKLY IS PRICED HERE AND IN STRIPE, and the two have to be set together —
// this is only the label. The real amount is whatever STRIPE_PRICE_ID_WEEKLY
// points at, so a mismatch shows a visitor one number and charges another.
// Kept beside the monthly price so nobody changes one without seeing the other.
const WEEKLY_PRICE = "£7";
// Said out loud rather than left for the reader to multiply: four weeks is more
// than a month, and a page that hides that is selling the dearer option quietly.
const WEEKLY_PER_MONTH = "about £30";

// Which colour a unit figure wears. Keyed off unitsTone so the rows and the total
// cannot disagree about what counts as up.
const TONE = {
  up: "text-emerald-400",
  down: "text-red-400",
  flat: "text-foreground",
};

// RESULTS AS RECORDED IN THE CHANNEL.
//
// The list itself lives in lib/channelResults.js, because the review card publishes the
// same months and two copies of a results table would disagree the first month somebody
// updated one of them — about what this account publicly claims it has made. Everything
// that was written here about where the figures come from, and about labelling a month
// still running, is in that file beside them.

const INCLUDED = [
  "Every pick posted before kick-off, with the price taken",
  "The reasoning: projected corners, the streak or mismatch behind it, and the sample size",
  "Full access to the model site — streaks, mismatches, fixture projections, all leagues",
  "Every result settled and posted in the channel, win or lose",
];

export default function Join() {
  const [joinUrl, setJoinUrl] = useState(BUILD_JOIN_URL);
  const [configReached, setConfigReached] = useState(null);   // null = still asking
  const [stripeReady, setStripeReady] = useState(false);
  // WHICH PLANS HAVE A PRICE BEHIND THEM. Served by /api/config rather than
  // assumed, so a weekly button only exists where weekly checkout actually works
  // — see billing.available_plans. Defaults to monthly alone, which is what this
  // page offered before weekly existed.
  const [plans, setPlans] = useState(["monthly"]);
  // Which one the visitor picked. Monthly stays the default and the thing the
  // trial copy is written about.
  const [plan, setPlan] = useState("monthly");
  // How many free days checkout will actually grant. From the backend, so switching the
  // trial off there silences this page in the same moment rather than leaving it
  // advertising an offer Stripe no longer honours.
  const [trialDays, setTrialDays] = useState(0);
  // The weekly window, whole, from the backend — see lib/signupWindow.
  const [signupWin, setSignupWin] = useState(null);
  // Named in the guarantee below and in the FAQ, so "just ask" says who to ask.
  const [support, setSupport] = useState("");
  const [busy, setBusy] = useState(false);
  // Did they press Subscribe before signing in? Only then does signing in continue
  // straight to payment. Someone who signs in to look around must not be thrown at a
  // checkout page they never asked for.
  const [intent, setIntent] = useState(false);
  // WHAT THEY WERE PROMISED WHEN THEY PRESSED IT. A signed-out visitor is shown the trial
  // because nothing on the page can tell whether they have had one — see lib/trialOffer.
  // Signing in is where that becomes knowable, and this is what makes the answer matter.
  const [intentTrial, setIntentTrial] = useState(false);
  // Set when signing in revealed the offer they clicked does not apply to them.
  const [withdrawn, setWithdrawn] = useState(false);
  const navigate = useNavigate();
  const { user, member, renderButton, clientId } = useAuth();
  const signInSlot = useRef(null);
  // Derived rather than stored: it depends on the config, the account and membership,
  // and any of the three can arrive after the first render.
  // stripeReady matters: without it the page falls back to a bare Payment Link,
  // which cannot grant a trial however many days the backend reports.
  // THE WEEKLY PLAN CARRIES NO TRIAL, and the page has to say so before the button is
  // pressed rather than after. A seven-day trial on a weekly subscription is the whole
  // first billing period, so the backend refuses it in trial_days_for — and a page that
  // promised it anyway would be the bait-and-switch offerStillStands exists to catch,
  // only this time the page would be the thing that was wrong.
  //
  // DONE BY ZEROING THE DAYS rather than by a second branch inside trialOffer: that
  // function already renders the no-trial copy for 0 days, and it under-promises by
  // design, so this reuses the path that is already right instead of adding one.
  const offerDays = plan === "weekly" ? 0 : trialDays;
  const offer = trialOffer({ trialDays: offerDays, user, member, stripeReady });

  // CHANGING THE PLAN WITHDRAWS THE CLICK. `intentTrial` records what somebody was
  // promised when they pressed Subscribe, and switching plan afterwards changes that
  // promise — leaving it set would send a visitor who clicked "Start 7 days free" and then
  // chose weekly into the withdrawn-offer screen, blaming them for a change they made on
  // purpose. Resetting puts them back in front of a button whose copy is true.
  const choosePlan = (p) => {
    if (p === plan) return;
    setPlan(p);
    setIntent(false);
    setIntentTrial(false);
    setWithdrawn(false);
  };
  // Null unless THIS visitor is shut out — a member is never blocked from a
  // page they are already past, and under a trial-only scope somebody paying
  // full price gets through on any day.
  const closed = member ? null
    : closedNotice({ signup: signupWin, trialEligible: offer.eligible });

  useEffect(() => {
    // Runtime config wins over anything compiled into this bundle.
    api.config()
      .then((c) => {
        setConfigReached(true);
        if (c?.join_url) setJoinUrl(c.join_url);
        setStripeReady(!!c?.stripe_ready);
        if (Array.isArray(c?.plans) && c.plans.length) setPlans(c.plans);
        setTrialDays(Number(c?.trial_days) || 0);
        setSignupWin(c?.signup || null);
        setSupport(supportPhrase(c || {}));
      })
      .catch(() => setConfigReached(false));
  }, []);

  // Google's button draws into a node rather than returning one — same as SignIn.
  useEffect(() => { if (!user) renderButton(signInSlot.current); }, [user, renderButton, clientId, intent]);

  // THE DEAD STOP THIS REMOVES. Signing in re-rendered the page with a Subscribe button
  // where the sign-in prompt had been, and the visitor had to notice that and click
  // again. That pause, on the one screen where someone has already decided to pay, is
  // where people leave. Pressing Subscribe now carries through the sign-in and lands on
  // Stripe's payment page by itself.
  //
  // Still safe: Stripe's checkout is a page you fill in and confirm, so arriving there
  // charges nobody. And it only fires for someone who asked to subscribe.
  useEffect(() => {
    if (!intent || !user || member || !stripeReady || busy) return;
    // THE ONE THING THE AUTO-CONTINUE MUST NOT DO IS CARRY A PROMISE THAT HAS JUST EXPIRED.
    //
    // A signed-out visitor is offered the trial, because the page genuinely cannot know
    // whether they have had one. Signing in answers that — and for a returning
    // ex-subscriber the answer is no. Continuing straight to checkout then lands somebody
    // who pressed "Start 7 days free" on a page asking for £20 today, which is the single
    // worst thing this flow can do: it reads as a bait and switch rather than as a rule,
    // and the person it happens to is one who has paid before.
    //
    // trialOffer's own note claimed the copy corrects itself before checkout. It does not
    // when the click carries through the sign-in, which is exactly the case this catches.
    if (!offerStillStands({ clickedTrial: intentTrial, offer })) {
      setIntent(false);
      setWithdrawn(true);
      return;
    }
    setIntent(false);
    subscribe(plan);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intent, user, member, stripeReady]);

  const subscribe = async (plan = "monthly") => {
    if (busy) return;
    setBusy(true);
    try {
      const { url } = await api.billingCheckout(plan);
      window.location.href = url;
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't start checkout");
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="border-b border-border">
        <div className="max-w-3xl mx-auto px-5 py-4 flex items-center gap-2">
          <div className="h-8 w-8 rounded-md bg-primary flex items-center justify-center">
            <CornerDownRight className="h-4 w-4 text-black" strokeWidth={2.5} />
          </div>
          <span className="font-head font-semibold">The Corner Model</span>
          <Link to="/scanner"
            className="ml-auto text-xs text-muted-foreground hover:text-foreground flex items-center gap-1">
            Browse the model <ArrowRight className="h-3 w-3" />
          </Link>
        </div>
      </header>

      <main className="max-w-3xl mx-auto px-5 py-10 space-y-10">
        <section>
          <h1 className="font-head font-bold text-3xl sm:text-4xl leading-tight">
            Corner betting, priced by a model
          </h1>
          <p className="mt-3 text-muted-foreground leading-relaxed">
            A negative-binomial model projects corner counts for every fixture across 28 leagues,
            using each team's own home and away form rather than a season average. Picks go out on
            Telegram before kick-off with the price taken and the reasoning attached. Every one is
            settled and published, win or lose.
          </p>
        </section>

        <section data-testid="join-results">
          <div className="flex items-baseline gap-2 flex-wrap">
            <h2 className="font-head font-semibold text-lg">Results</h2>
            <span className="text-xs text-muted-foreground">flat 1 point per pick</span>
          </div>
          <div className="mt-3 border border-border rounded-lg divide-y divide-border">
            {RESULTS.map((r) => (
              <div key={r.period} className="flex items-baseline gap-3 px-4 py-2.5">
                <span className="text-sm text-muted-foreground">{r.period}</span>
                {periodNote(r) && (
                  <span className="text-xs text-muted-foreground/70">{periodNote(r)}</span>
                )}
                <span className={`ml-auto font-mono-data text-lg ${TONE[unitsTone(r.units)]}`}>
                  {signedUnits(r.units)}
                </span>
                <span className="text-xs text-muted-foreground w-8">pts</span>
              </div>
            ))}
            {/* The total reads its own sign, like every row above it. It used to print a
                literal "+" in a literal green, which was right only for as long as the
                running total stayed positive. */}
            <div className="flex items-baseline gap-3 px-4 py-2.5 bg-secondary/40">
              <span className="text-sm font-medium">{totalLabel(RESULTS)}</span>
              <span className={`ml-auto font-mono-data text-lg ${
                TONE[unitsTone(summarise(RESULTS).total)]}`}>
                {signedUnits(summarise(RESULTS).total)}
              </span>
              <span className="text-xs text-muted-foreground w-8">pts</span>
            </div>
          </div>
          {/* Where they come from, stated rather than implied. */}
          <p className="mt-2 text-xs text-muted-foreground/70 leading-relaxed">
            Settled results recorded in the channel, at flat 1-point stakes. Picks are posted
            before kick-off and settled publicly, win or lose, so members can check every one
            against what was sent. Your own return depends on your stakes and the prices you get.
          </p>
        </section>

        <section>
          <h2 className="font-head font-semibold text-lg mb-3">What you get</h2>
          <ul className="space-y-2">
            {INCLUDED.map((line) => (
              <li key={line} className="flex gap-2.5 text-sm text-muted-foreground">
                <Check className="h-4 w-4 text-emerald-400 shrink-0 mt-0.5" />
                <span>{line}</span>
              </li>
            ))}
          </ul>
        </section>

        <section className="bg-card border border-border rounded-lg p-5" data-testid="join-cta">
          {/* THE TRIAL LEADS, because it is the thing being offered and the price is the
              thing being asked. `offer` is false-y whenever there is nothing to promise —
              trial switched off, already a member, or an account that has subscribed
              before — so the page falls back to the plain price with no branching here. */}
          {offer.eligible ? (
            <div className="flex flex-wrap items-baseline gap-x-2" data-testid="join-trial">
              <span className="font-head font-bold text-3xl text-primary">{offer.headline}</span>
              <span className="text-muted-foreground">then {PRICE}/month</span>
              <span className="ml-auto text-xs text-muted-foreground">cancel any time</span>
            </div>
          ) : (
            <div className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-head font-bold text-3xl">{PRICE}</span>
              <span className="text-muted-foreground">per month</span>
              <span className="ml-auto text-xs text-muted-foreground">cancel any time</span>
            </div>
          )}
          {/* SAID HERE RATHER THAN LEFT TO STRIPE'S CHECKOUT. A trial that mentions the
              card only once someone is already on the payment page is how a service
              collects chargebacks and a reputation — the person who felt tricked is the
              one who tells everybody. */}
          {offer.eligible && !closed && (
            <p className="mt-2 text-sm text-muted-foreground" data-testid="join-trial-note">
              {offer.note}
            </p>
          )}
          {/* THE TERMS CHANGED BETWEEN THE CLICK AND THE CHECKOUT, so they get told rather
              than carried. Signing in is the first moment the page can know they have had
              their free week; before that it offers the trial to everybody, because
              refusing a genuinely new visitor on a guess is the more expensive mistake.
              What must NOT happen is the promise riding through the sign-in into a payment
              page — that reads as a bait and switch, to somebody who has paid before. */}
          {withdrawn && (
            <div className="mt-3 rounded-md border border-amber-500/30 bg-amber-500/10 p-3"
                 data-testid="join-trial-withdrawn">
              <p className="text-sm text-amber-200">
                You've had your free week on this account already — it's one per person.
              </p>
              <p className="mt-1 text-sm text-amber-200/80">
                Subscribing now starts at {PRICE}/month straight away, and you can still
                cancel any time.
              </p>
            </div>
          )}
          {/* A DOOR THAT SAYS WHEN IT OPENS, not one that is simply locked. Most of whether
              somebody comes back on the right day is whether this block gave them a reason
              and a date rather than a refusal — and the reason is served by the backend, so
              what it says here and what checkout says when it refuses cannot drift apart.

              It replaces the buttons entirely. Leaving a Subscribe button under a "closed"
              notice sends whoever presses it through sign-in to a 409, which is the worst
              order to learn this in. */}
          {closed ? (
            <div className="mt-4 rounded-md border border-border bg-secondary/40 p-4"
                 data-testid="join-closed">
              <p className="font-head font-semibold">{closed.headline}</p>
              {closed.reason && (
                <p className="mt-1 text-sm text-muted-foreground leading-relaxed">
                  {closed.reason}
                </p>
              )}
              <p className="mt-3 text-sm text-muted-foreground">
                The free channel runs all week —{" "}
                <a href={joinUrl} target="_blank" rel="noreferrer"
                   className="text-primary hover:underline">join that now</a>{" "}
                and you'll see the board before you decide.
              </p>
            </div>
          ) : (
          <>
          {/* SIGN IN FIRST, then pay — checkout has to carry the account id, which is what
              makes a cancel button possible later. But it is presented as ONE action:
              press Subscribe, sign in, arrive at payment. The account is a step in
              buying, not a hurdle in front of it.

              When Stripe is not configured the old payment link is used instead, and that
              link cannot be tied to an account — so demanding one first would be friction
              buying nothing. Signed-out visitors go straight to it. */}
          {/* THE PLAN PICKER, and it only exists when the backend says a second plan
              does — `plans` comes from /api/config, which reads billing.available_plans.
              One plan means no picker at all, which is the page exactly as it was.

              MONTHLY IS SELECTED AND LISTED FIRST on purpose. It is the cheaper way to
              buy a month, it is what the trial copy is written about, and a picker that
              defaulted to the dearer option would be doing something this page should not.
              The per-month cost of weekly is spelled out rather than left for the reader
              to multiply. */}
          {stripeReady && plans.length > 1 && (
            <div className="mt-4 grid grid-cols-2 gap-2" data-testid="join-plans">
              {plans.map((p) => (
                <button
                  key={p}
                  type="button"
                  onClick={() => choosePlan(p)}
                  data-testid={`join-plan-${p}`}
                  aria-pressed={plan === p}
                  className={`px-3 py-2.5 rounded-md border text-left transition-colors ${
                    plan === p ? "border-primary bg-primary/10"
                               : "border-border bg-secondary hover:bg-white/5"}`}>
                  <span className="block text-sm font-semibold">
                    {p === "weekly" ? `${WEEKLY_PRICE}/week` : `${PRICE}/month`}
                  </span>
                  <span className="block text-[11px] text-muted-foreground mt-0.5">
                    {p === "weekly" ? `${WEEKLY_PER_MONTH} a month · cancel any week`
                                    : "Best value · cancel any time"}
                  </span>
                </button>
              ))}
            </div>
          )}
          {!user && stripeReady ? (
            !intent ? (
              <button
                onClick={() => { setIntentTrial(offer.eligible); setIntent(true); }}
                data-testid="join-button"
                className="mt-4 w-full inline-flex items-center justify-center gap-2 px-4 py-3 rounded-md bg-primary text-black font-semibold hover:opacity-90 transition-opacity">
                {offer.eligible ? offer.cta : `Subscribe — ${PRICE}/month`}
              </button>
            ) : (
              <div className="mt-4" data-testid="join-signin">
                <p className="text-sm text-muted-foreground mb-3">
                  One step first — sign in, and you'll go straight to payment. It's how
                  you'll manage or cancel afterwards.
                </p>
                <div className="flex justify-center" ref={signInSlot} />
              </div>
            )
          ) : member ? (
            <button
              onClick={() => navigate("/account")}
              data-testid="join-already-member"
              className="mt-4 w-full inline-flex items-center justify-center gap-2 px-4 py-3 rounded-md bg-secondary border border-border font-semibold hover:bg-white/10 transition-colors">
              You're already a member — go to your account
            </button>
          ) : user && stripeReady ? (
            <button
              onClick={() => subscribe(plan)}
              disabled={busy}
              data-testid="join-button"
              className="mt-4 w-full inline-flex items-center justify-center gap-2 px-4 py-3 rounded-md bg-primary text-black font-semibold hover:opacity-90 transition-opacity disabled:opacity-50">
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
              Subscribe <ExternalLink className="h-4 w-4" />
            </button>
          ) : joinUrl ? (
            // Fallback to the old payment link while Stripe keys are not configured, so
            // the page can still take money during the switchover. Anyone arriving this
            // way has no linked subscription and redeems a code as before.
            <a href={joinUrl} target="_blank" rel="noopener noreferrer"
              data-testid="join-button-legacy"
              className="mt-4 w-full inline-flex items-center justify-center gap-2 px-4 py-3 rounded-md bg-primary text-black font-semibold hover:opacity-90 transition-opacity">
              Subscribe <ExternalLink className="h-4 w-4" />
            </a>
          ) : (
            // Deliberately not a disabled button: a greyed-out CTA reads as "sold out" to a
            // visitor and as "working" to whoever deployed it. This says which it is.
            <div className="mt-4 rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2.5 text-xs text-amber-300"
              data-testid="join-unconfigured">
              Subscriptions aren't open yet — no payment link is configured.
              <span className="block mt-1 text-amber-300/70">
                Set JOIN_URL in the backend environment (Render) to the Stripe payment link.
              </span>
              {/* What the page ACTUALLY received. Without this the only way to tell a
                  missing backend value from an unreachable backend was to guess. */}
              <span className="block mt-2 font-mono-data text-[10px] text-amber-300/60"
                data-testid="join-diagnostic">
                backend /api/config:{" "}
                {configReached === null ? "asking…"
                  : configReached ? "reached, join_url empty" : "UNREACHABLE"}
                {" · "}build-time value: {BUILD_JOIN_URL ? "present" : "absent"}
              </span>
            </div>
          )}
          {/* This has to track which checkout is actually live. The Stripe flow unlocks
              the site the moment the webhook lands; the old payment-link fallback is
              still manual. Saying "allow a few hours" under an instant checkout would
              have people waiting for access they already have — and emailing to ask. */}
          <p className="mt-3 text-xs text-muted-foreground">
            {stripeReady
              ? "Access unlocks as soon as payment goes through. Manage or cancel any time from your account."
              : "Checkout asks for your Telegram username — that's how you get added. Access is manual, so allow a few hours."}
          </p>
          </>
          )}
        </section>

        {/* The objections, answered on the page where they occur. A buyer who has to
            leave to find out whether they can cancel usually just leaves. */}
        <section data-testid="join-faq">
          <h2 className="font-head font-semibold text-lg mb-3">Questions</h2>
          {/* Zero when checkout cannot grant one — the FAQ is a second surface that would
              otherwise answer "yes, 7 days" over a payment link carrying none. */}
          <Faq price={PRICE} instant={stripeReady} support={support}
               trialDays={stripeReady ? trialDays : 0} />
        </section>

        <section className="border border-border rounded-lg p-5" data-testid="join-guarantee">
          <h2 className="font-head font-semibold text-lg">Money back on a losing month</h2>
          <p className="mt-2 text-sm text-muted-foreground leading-relaxed">
            Measured on the picks posted in the channel, flat 1 point per pick, at the odds shown
            when the pick went out. If that month's picks close below 0 points, that month's {PRICE} is
            refunded on request within 14 days of month end — {support
              ? `just ${support}.`
              : "just ask in the Telegram channel."}
          </p>
          <p className="mt-2 text-xs text-muted-foreground/70 leading-relaxed">
            Your own returns depend on your stakes, the prices you get and which picks you take, so
            they can differ from the published record and don't form part of this. The refund covers
            the subscription fee, never betting losses.
          </p>
        </section>

        <section className="text-xs text-muted-foreground/70 leading-relaxed space-y-2">
          <p>
            This is an information service. Nothing here is a guarantee of profit, and past results
            do not predict future ones. Only stake what you can afford to lose.
          </p>
          <p>
            18+. Help and advice at{" "}
            <a href="https://www.begambleaware.org" target="_blank" rel="noopener noreferrer"
              className="underline hover:text-foreground">BeGambleAware.org</a>{" "}
            or the National Gambling Helpline on 0808 8020 133.
          </p>
        </section>
      </main>
    </div>
  );
}
