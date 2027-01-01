import { useState, useEffect, useRef } from "react";
import { Link, useNavigate } from "react-router-dom";
import { CornerDownRight, Check, ExternalLink, ArrowRight, Loader2, Clock } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import Faq from "@/components/Faq";
import { supportPhrase } from "@/lib/support";
import { trialOffer, offerStillStands } from "@/lib/trialOffer";
import { closedNotice } from "@/lib/signupWindow";
import { trialAvailable, scarcityNote, capNotice } from "@/lib/trialCap";
import { priceLabel, periodLabel, planNote, hasTrial, perPeriod, planTitle } from "@/lib/planPrice";
import {
  summarise, totalLabel, periodNote, signedUnits, unitsTone,
} from "@/lib/resultsSummary";
import { CHANNEL_RESULTS as RESULTS, VIP_MONTH } from "@/lib/channelResults";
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
// THE MONTHLY PRICE, STILL A CONSTANT, AND ONLY FOR THE PROSE AROUND THE BUTTONS —
// the refund promise, the FAQ, the "then £20/month" after a trial headline. The
// PRICES ON THE PLAN CARDS come from Stripe now, via /api/config's plan_prices.
//
// WHY THE SPLIT. This used to carry a weekly price too, under a comment warning that
// "a mismatch shows a visitor one number and charges another" — and then it did
// exactly that: Stripe was set up at £7.99 and this page advertised £7. A number
// typed in two places disagrees eventually, and the half that is wrong is the half
// nobody redeploys. So the numbers that take money are served, and what is left here
// is the sentence copy that would read oddly as a bare figure.
const PRICE = "£20";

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
  // THE WEEK'S TRIAL ALLOWANCE, whole, from the backend — see lib/trialCap. The page has
  // to know BEFORE the click, because a spent week changes what the monthly button is
  // allowed to promise.
  const [capState, setCapState] = useState(null);
  // WHAT STRIPE WILL CHARGE, keyed by plan. Null until the config arrives, and null for
  // good if Stripe cannot be read — lib/planPrice falls back to its own copy rather than
  // rendering a blank where a price belongs.
  const [planPrices, setPlanPrices] = useState(null);
  // Whether this account is on the waiting list, and where. Only fetched for a signed-in
  // non-member looking at a spent week — there is nothing to ask about otherwise.
  const [waitlist, setWaitlist] = useState(null);
  const [waitBusy, setWaitBusy] = useState(false);
  // How many free days checkout will actually grant. From the backend, so switching the
  // trial off there silences this page in the same moment rather than leaving it
  // advertising an offer Stripe no longer honours.
  const [trialDays, setTrialDays] = useState(0);
  // The weekly window, whole, from the backend — see lib/signupWindow.
  const [signupWin, setSignupWin] = useState(null);
  // Named in the guarantee below and in the FAQ, so "just ask" says who to ask.
  const [support, setSupport] = useState("");
  const [busy, setBusy] = useState(false);
  // WHICH PLAN THEY PRESSED before signing in — null when they pressed nothing. Only then
  // does signing in continue straight to payment. Someone who signs in to look around must
  // not be thrown at a checkout page they never asked for.
  //
  // IT HOLDS THE PLAN NAME RATHER THAN A BOOLEAN, which is what made the separate buttons
  // possible: the click itself now says which subscription it is for, so there is no
  // shared selection for the sign-in to carry and no way for the two to disagree.
  const [intent, setIntent] = useState(null);
  // WHAT THEY WERE PROMISED WHEN THEY PRESSED IT. A signed-out visitor is shown the trial
  // because nothing on the page can tell whether they have had one — see lib/trialOffer.
  // Signing in is where that becomes knowable, and this is what makes the answer matter.
  const [intentTrial, setIntentTrial] = useState(false);
  // Set when signing in revealed the offer they clicked does not apply to them.
  const [withdrawn, setWithdrawn] = useState(false);
  const navigate = useNavigate();
  const { user, member, renderButton, clientId } = useAuth();
  const signInSlot = useRef(null);
  // The step's outer box, not the Google slot: scrolling to the slot alone puts the
  // heading that explains it off the top of the screen, which is the thing the reader
  // needed to see in the first place.
  const signInStep = useRef(null);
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
  // design, so this reuses the path that is already right instead of adding one. The
  // weekly cap does the same thing for the same reason, which is why one expression
  // handles both.
  const capFull = !trialAvailable(capState);
  const offerFor = (p) => trialOffer({
    trialDays: !hasTrial(p) || capFull ? 0 : trialDays,
    user, member, stripeReady,
  });
  // The monthly offer IS the trial offer: it is the only plan that carries one. Kept under
  // the old name because the withdrawn-offer rule and the signup window both ask about it.
  const offer = offerFor("monthly");
  // COULD THIS PERSON HAVE A TRIAL IF THERE WERE ONE LEFT? A different question from
  // `offer`, and the waiting list turns on it: somebody who has already had their free
  // week must not be shown a queue for next week's, because they would never have got one
  // either way. Asked by ignoring the cap and nothing else.
  const trialIfSlots = trialOffer({ trialDays, user, member, stripeReady });
  const capNote = member ? null
    : capNotice({ cap: capState, trialEligible: trialIfSlots.eligible });
  const scarcity = member ? "" : scarcityNote(capState);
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
        setCapState(c?.trial_cap || null);
        setPlanPrices(c?.plan_prices || null);
        setSignupWin(c?.signup || null);
        setSupport(supportPhrase(c || {}));
      })
      .catch(() => setConfigReached(false));
  }, []);

  // Google's button draws into a node rather than returning one — same as SignIn.
  //
  // `labelled` BECAUSE THIS IS THE CHECKOUT, NOT THE HEADER. The shared default collapses
  // to a bare G under 640px, which is right for a narrow header and wrong here: on a
  // phone this was an unlabelled circle under a paragraph, and it is the last thing
  // standing between somebody who has decided to pay and paying. See AuthContext.
  useEffect(() => { if (!user) renderButton(signInSlot.current, { labelled: true }); },
            [user, renderButton, clientId, intent]);

  // PRESSING SUBSCRIBE HAS TO GO SOMEWHERE. The sign-in step is rendered under BOTH plan
  // cards so the chosen plan stays on screen — deliberate, and on a phone it also puts the
  // step below the fold. So the press produced no visible change, and the second half of
  // the same feedback was "make it so when you hit one of the subscribe buttons it takes
  // you to the next". It already did; nothing said so.
  //
  // Guarded on `signInStep` rather than `intent` alone because the block renders only
  // when stripeReady, and scrolling to a node that is not there is a silent no-op that
  // looks identical to the bug.
  useEffect(() => {
    if (user || !intent || !signInStep.current) return;
    try {
      signInStep.current.scrollIntoView({ behavior: "smooth", block: "center" });
    } catch { /* older browsers: the block is still on the page, just not scrolled to */ }
  }, [user, intent]);

  // ARE THEY ALREADY IN THE QUEUE? Asked only when the answer could change the page: a
  // signed-in non-member, looking at a week whose trials have gone. Everybody else would
  // be a request whose result is never rendered.
  useEffect(() => {
    if (!user || member || !capNote) return;
    let live = true;
    api.waitlist()
      .then((w) => { if (live) setWaitlist(w); })
      // Silent on purpose. Not knowing their queue position shows them the Join button,
      // which is the right fallback — pressing it is idempotent on the backend.
      .catch(() => {});
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user, member, Boolean(capNote)]);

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
      setIntent(null);
      setWithdrawn(true);
      return;
    }
    const chosen = intent;
    setIntent(null);
    // The plan comes from the click that started this, not from any shared selection —
    // which is what makes two separate buttons safe to carry through a sign-in.
    subscribe(chosen, intentTrial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [intent, user, member, stripeReady]);

  // `expectTrial` is WHAT THE PRESSED BUTTON SAID, passed on so the backend can refuse
  // rather than charge if the last free slot went in the meantime. Without it a visitor
  // who pressed "Start 7 days free" during a busy Monday could land on a £20 payment page
  // — the bait and switch offerStillStands prevents on the sign-in path, arriving by a
  // different route.
  const subscribe = async (chosen = "monthly", expectTrial = false) => {
    if (busy) return;
    setBusy(true);
    try {
      const { url } = await api.billingCheckout(chosen, expectTrial);
      window.location.href = url;
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't start checkout");
      // THE PAGE IS NOW OUT OF DATE, and a 409 is how it found out. Re-reading the config
      // swaps the trial copy for the waiting list, so the next thing they see is true —
      // otherwise the same button sits there promising the same vanished free week.
      api.config().then((c) => setCapState(c?.trial_cap || null)).catch(() => {});
      setBusy(false);
    }
  };

  // JOIN OR LEAVE THE QUEUE. Both re-read their own result rather than guessing at it,
  // because the position depends on everybody else's entries too.
  const joinWaitlist = async () => {
    if (waitBusy) return;
    setWaitBusy(true);
    try {
      setWaitlist(await api.waitlistJoin());
      toast.success("You're on the list — I'll be in touch when a slot opens");
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't join the list");
    }
    setWaitBusy(false);
  };

  const leaveWaitlist = async () => {
    if (waitBusy) return;
    setWaitBusy(true);
    try {
      await api.waitlistLeave();
      setWaitlist({ on_list: false, position: 0 });
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't leave the list");
    }
    setWaitBusy(false);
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

        <section data-testid="join-vip-month">
          <div className="flex items-baseline gap-2 flex-wrap">
            <h2 className="font-head font-semibold text-lg">VIP · {VIP_MONTH.period}</h2>
            <span className="text-xs text-muted-foreground">staked units</span>
          </div>
          <div className="mt-3 border border-border rounded-lg px-4 py-3">
            <p className={`font-mono-data text-3xl ${TONE[unitsTone(VIP_MONTH.units)]}`}>
              {signedUnits(VIP_MONTH.units)}u
            </p>
            <p className="mt-1 text-sm text-muted-foreground">
              {VIP_MONTH.staked}u staked · ROI{" "}
              {signedUnits((VIP_MONTH.units / VIP_MONTH.staked) * 100, 1)}% ·{" "}
              {VIP_MONTH.winningDays} winning days, {VIP_MONTH.losingDays} losing
            </p>
          </div>
          <p className="mt-2 text-xs text-muted-foreground/70 leading-relaxed">
            As recorded in the channel, at posted prices. Bets without a confirmed result are
            counted as losses. Stakes vary, so this is not comparable with the flat 1-point
            table above. Past results do not guarantee future ones. 18+.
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
          {/* THE SCARCITY LINE, and it only appears when the number is small enough to
              mean something — see trialCap.scarcityNote. "10 of 10 left" is not scarcity,
              it is an attendance figure. */}
          {scarcity && !closed && (
            <p className="flex items-center gap-2 text-sm font-medium text-primary"
               data-testid="join-scarcity">
              <Clock className="h-4 w-4 shrink-0" />{scarcity}
            </p>
          )}
          {/* WHAT REPLACES THE TRIAL WHEN THE WEEK'S TEN HAVE GONE. Not a locked door:
              both plans are still on sale below this, at full price, and this says so.
              The queue is the free route, and the only thing that is actually unavailable
              until Monday. */}
          {capNote && !closed && (
            <div className={`${scarcity ? "mt-3" : ""} rounded-md border border-border bg-secondary/40 p-4`}
                 data-testid="join-cap">
              <p className="font-head font-semibold">{capNote.headline}</p>
              <p className="mt-1 text-sm text-muted-foreground leading-relaxed">
                {capNote.reason}
              </p>
              {/* SIGNED IN IS WHERE A QUEUE POSITION CAN EXIST. A signed-out visitor is
                  told what the list is and joins it with the same Google button they
                  would have used to subscribe — no second contact form, and nothing here
                  collects an address the backend could not write to anyway. */}
              {!user ? (
                <p className="mt-3 text-sm text-muted-foreground">
                  Sign in below to take a place in the queue, or subscribe now at full
                  price and skip it.
                </p>
              ) : waitlist?.on_list ? (
                <div className="mt-3 flex flex-wrap items-center gap-3"
                     data-testid="join-waitlist-on">
                  <span className="text-sm text-emerald-400 font-medium">
                    You're #{waitlist.position} in the queue
                  </span>
                  <button onClick={leaveWaitlist} disabled={waitBusy}
                    data-testid="join-waitlist-leave"
                    className="text-xs text-muted-foreground hover:text-foreground underline disabled:opacity-50">
                    leave the list
                  </button>
                </div>
              ) : (
                <button onClick={joinWaitlist} disabled={waitBusy}
                  data-testid="join-waitlist-join"
                  className="mt-3 w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-md bg-secondary border border-border font-semibold hover:bg-white/10 transition-colors disabled:opacity-50">
                  {waitBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
                  Join the waiting list
                </button>
              )}
              {/* NO PROMISE THIS BACKEND CANNOT KEEP. There is no email anywhere in this
                  service, so the list cannot send anybody anything — it tells the
                  operator, who admits people by hand. Saying "we'll email you Monday"
                  would be inventing a mechanism. */}
              <p className="mt-2 text-xs text-muted-foreground/70">
                The list reaches me directly. There's no automatic email — I add people as
                slots open, oldest first.
              </p>
            </div>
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
          {/* ONE CARD PER PLAN, EACH WITH ITS OWN BUTTON.

              IT USED TO BE A PICKER AND ONE SHARED BUTTON, and the shared button was the
              problem: its copy had to swap between "Start 7 days free" and "Subscribe —
              £7/week" depending on a selection made elsewhere on the page, so what the
              button promised depended on something the reader had to remember doing. That
              is also what `choosePlan` existed for — it had to withdraw a click whenever
              the selection moved underneath it, because the promise recorded at the press
              no longer matched the plan. Separate buttons delete that whole class of bug:
              the click itself names the plan AND the promise, and nothing can change
              either between the press and the checkout.

              MONTHLY FIRST, because `plans` is served monthly-first and because it is the
              cheaper way to buy a month — and the per-month cost of weekly is spelled out
              rather than left for the reader to multiply. */}
          {stripeReady && !member && (
            <div className="mt-4 space-y-3" data-testid="join-plans">
              {/* ONLY WHILE SIGNED OUT, because a signed-in reader has one step, not two:
                  their button goes straight to Stripe. Numbering a single step would
                  invent a sign-in they have already done. */}
              {!user && (
                <p className="text-sm font-semibold" data-testid="join-plan-step">
                  Step 1 of 2 — choose your plan
                </p>
              )}
              {plans.map((p) => {
                const weekly = p === "weekly";
                const po = offerFor(p);
                // EVERY FIGURE ON THIS CARD IS THE ONE STRIPE WILL CHARGE. `priceLabel`
                // falls back to its own copy only when the backend could not read Stripe
                // at all — see lib/planPrice for why none of this is a constant any more.
                const sp = planPrices?.[p] || null;
                const amount = priceLabel(sp, p);
                const period = periodLabel(sp, p);
                // The waiting list is the free route; a card must not also offer the
                // trial, or the page offers the same vanished week twice.
                //
                // THE BUTTON NAMES ITS OWN PLAN'S PRICE. The shared button this replaced
                // read "Subscribe — £20/month" while weekly was selected, because its
                // label came from a constant and its plan came from a toggle somewhere
                // else. Both now come from the card it sits in.
                const cta = po.eligible ? po.cta
                  : `Subscribe — ${perPeriod(sp, p)}`;
                const pressed = intent === p;
                return (
                  <div key={p} data-testid={`join-plan-${p}`}
                    className={`rounded-md border p-4 ${
                      pressed ? "border-primary bg-primary/5" : "border-border bg-secondary/30"}`}>
                    <div className="flex flex-wrap items-baseline gap-x-2">
                      <span className="font-head font-semibold text-sm text-muted-foreground uppercase tracking-wide">
                        {planTitle(p)}
                      </span>
                      <span className="ml-auto font-head font-bold text-2xl">
                        {amount}
                      </span>
                      <span className="text-sm text-muted-foreground">{period}</span>
                    </div>
                    {/* THE TRIAL HEADLINE BELONGS TO THE CARD THAT CARRIES IT. Weekly
                        never has one — a seven-day trial on a weekly plan is the whole
                        first billing period — and that is now visible rather than
                        implied by a button's wording. */}
                    <p className="mt-1 text-sm">
                      {po.eligible ? (
                        <>
                          <span className="text-primary font-semibold">{po.headline}</span>
                          <span className="text-muted-foreground">
                            , then {perPeriod(sp, p)} · cancel any time
                          </span>
                        </>
                      ) : (
                        <span className="text-muted-foreground">{planNote(sp, p)}</span>
                      )}
                    </p>
                    {p.startsWith("premium") && (
                      <p className="mt-1 text-sm" data-testid={`join-includes-${p}`}>
                        Everything in the standard membership, plus the combined board.
                      </p>
                    )}
                    {/* SAID HERE RATHER THAN LEFT TO STRIPE'S CHECKOUT. A trial that
                        mentions the card only once someone is already on the payment page
                        is how a service collects chargebacks and a reputation — the person
                        who felt tricked is the one who tells everybody. */}
                    {po.eligible && (
                      <p className="mt-2 text-xs text-muted-foreground leading-relaxed"
                         data-testid={`join-trial-note-${p}`}>
                        {po.note}
                      </p>
                    )}
                    {user ? (
                      <button
                        onClick={() => subscribe(p, po.eligible)}
                        disabled={busy}
                        data-testid={`join-button-${p}`}
                        className={`mt-3 w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-md font-semibold transition-opacity disabled:opacity-50 ${
                          weekly ? "bg-secondary border border-border hover:bg-white/10"
                                 : "bg-primary text-black hover:opacity-90"}`}>
                        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
                        {cta} <ExternalLink className="h-4 w-4" />
                      </button>
                    ) : (
                      <button
                        onClick={() => { setIntentTrial(po.eligible); setIntent(p); }}
                        data-testid={`join-button-${p}`}
                        className={`mt-3 w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-md font-semibold transition-opacity ${
                          weekly ? "bg-secondary border border-border hover:bg-white/10"
                                 : "bg-primary text-black hover:opacity-90"}`}>
                        {cta}
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )}
          {/* THE SIGN-IN STEP SITS UNDER BOTH CARDS rather than replacing the one that
              was pressed, so the plan they chose stays on screen while they do it — the
              pressed card is outlined. Presented as one action: press, sign in, arrive at
              payment. The account is a step in buying, not a hurdle in front of it. */}
          {!user && stripeReady && intent && (
            <div ref={signInStep}
                 className="mt-4 rounded-md border border-primary/40 bg-primary/5 p-4"
                 data-testid="join-signin">
              {/* NUMBERED AND NAMED, because the previous version said "sign in" and then
                  showed a circular Google logo, leaving the reader to connect the two.
                  The feedback was exact: "Nothing there says to click that button".
                  Saying "Continue with Google" above a button that says Continue with
                  Google removes the inference entirely. */}
              <p className="text-sm font-semibold" data-testid="join-signin-step">
                Step 2 of 2 — continue with Google
              </p>
              <p className="mt-1 text-sm text-muted-foreground">
                Tap the button below to create your account, then you'll go straight to
                payment for the {planTitle(intent)} plan. It's
                how you'll manage or cancel afterwards.
              </p>
              {/* NOT `justify-center`: a centred icon reads as a logo. Stretched, the
                  button occupies the same column as the Subscribe button that was just
                  pressed, which is what makes it look like the next step rather than
                  decoration under a paragraph. */}
              <div className="mt-3 [&>div]:w-full [&_iframe]:!w-full" ref={signInSlot} />
              {/* THE ONE CASE WHERE THERE IS NOTHING TO TAP. renderButton swallows a
                  blocked GSI script — "the sign-in button simply does not appear" — which
                  on this screen is indistinguishable from the bug just fixed. Said plainly
                  rather than leaving an empty box under an instruction to press a button. */}
              <noscript className="mt-2 block text-xs text-muted-foreground">
                Google sign-in needs JavaScript enabled.
              </noscript>
            </div>
          )}
          {member ? (
            <button
              onClick={() => navigate("/account")}
              data-testid="join-already-member"
              className="mt-4 w-full inline-flex items-center justify-center gap-2 px-4 py-3 rounded-md bg-secondary border border-border font-semibold hover:bg-white/10 transition-colors">
              You're already a member — go to your account
            </button>
          ) : stripeReady ? null : joinUrl ? (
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
