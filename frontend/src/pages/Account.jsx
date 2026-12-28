import { useState, useEffect, useRef } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { CreditCard, LogOut, ShieldCheck, Loader2, ExternalLink, CheckCircle2, XCircle, RotateCcw, AlertTriangle, Mail, Send } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import WelcomeVideo from "@/components/WelcomeVideo";
import AccountTeams from "@/components/AccountTeams";
import Preferences from "@/components/Preferences";
import FeedbackBox from "@/components/FeedbackBox";
import DonateBox from "@/components/DonateBox";
import { showDonate } from "@/lib/donate";
import UpgradeToPremium from "@/components/UpgradeToPremium";
import SupportCard from "@/components/SupportCard";
import CalendarFeed from "@/components/CalendarFeed";
import { supportRoutes } from "@/lib/support";
import { useAuth } from "@/context/AuthContext";

// Where a subscriber manages their subscription — and, above all, where they cancel it.
//
// This page exists because there was nowhere to do that. Payment was a bare Stripe link,
// membership was a code from the Telegram, and the two were never connected: the site
// could not tell you whether you were subscribed, let alone stop it. Someone who wanted
// to cancel had to email and hope, which is how a legitimate subscription gets reported
// as a scam.
//
// CANCELLING HAPPENS ON STRIPE, not here. The button opens Stripe's billing portal,
// which owns the confirmation flow, the proration rules and the card details. Building
// our own would mean owning all of that to arrive somewhere worse and less trusted.
//
// The page is honest about which kind of member you are. A comped account has no Stripe
// subscription, so it is told that plainly rather than shown a cancel button that would
// 404 — a dead button on a billing page reads as a site that has lost your money.

const fmtDate = (iso) => (iso
  ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" })
  : "");

// Greeting rather than a header. This page is otherwise a wall of status rows and a
// cancel button, and the one place a subscriber lands after paying should sound like it
// is run by the person whose picks they just bought — not like a billing portal. Time of
// day rather than a fixed hello, because it costs nothing and reads as a site that is
// awake.
const greet = (name, now = new Date()) => {
  const first = String(name || "").trim().split(/\s+/)[0];
  const h = now.getHours();
  const when = h < 12 ? "Morning" : h < 18 ? "Afternoon" : "Evening";
  return first ? `${when}, ${first}` : "Your account";
};

function Row({ label, children }) {
  return (
    <div className="flex items-baseline justify-between gap-4 py-3 border-b border-border/60 last:border-0">
      <span className="text-xs uppercase tracking-wider text-muted-foreground">{label}</span>
      <span className="text-sm text-foreground text-right">{children}</span>
    </div>
  );
}

export default function Account() {
  const navigate = useNavigate();
  const { user, ready, member, signOut, renderButton, clientId, setMember, setAccount } = useAuth();
  const [params] = useSearchParams();
  const [busy, setBusy] = useState(false);
  // The member's channel invite. Fetched automatically for a member who has not yet
  // arrived in the channel — see the effect below. It was on-demand, on the reasoning that
  // minting a link is a write and not every visit is a request for one; that reasoning was
  // right about Telegram and wrong about people. The endpoint is idempotent (it stores the
  // link and returns the same one forever), so the write happens once either way, and the
  // cost of the old behaviour was a subscriber who never found the thing they paid for.
  const [invite, setInvite] = useState(null);
  const [inviteBusy, setInviteBusy] = useState(false);
  // Cancelling is two steps, not one. A single click that ends a paid subscription is
  // too easy to hit by accident on a phone, and an accidental cancellation costs the
  // same support conversation the whole page exists to avoid.
  const [confirming, setConfirming] = useState(false);
  // Held locally so the page updates the moment Stripe confirms, rather than waiting for
  // the next reload to reflect what the user just did.
  const [ends, setEnds] = useState(null);
  // Runtime config, so the video can be swapped without a frontend rebuild. Held whole
  // rather than picking out one field, because the stalled-checkout box below needs the
  // support routes out of the same payload.
  const [config, setConfig] = useState(null);
  useEffect(() => { api.config().then(setConfig).catch(() => setConfig({})); }, []);
  const tutorialUrl = config?.tutorial_url || "";
  // renderButton DRAWS INTO a node rather than returning one — same pattern as SignIn.
  const signInSlot = useRef(null);
  useEffect(() => { if (!user) renderButton(signInSlot.current); }, [user, renderButton, clientId]);

  // Stripe sends people back here after checkout. The webhook is what actually grants
  // membership and it can land a beat after the redirect, so this waits for it rather
  // than asserting success — telling someone they are subscribed before the webhook has
  // been processed produces a page that says "member" over a locked screen.
  //
  // POLLED, NOT RELOADED. This used to call window.location.reload(), which was fine
  // until the same view started showing a welcome video: a reload two seconds in kills
  // playback and restarts the video under someone who had just pressed play. Asking the
  // API instead updates the same state without touching the page.
  const justPaid = params.get("checkout") === "success";
  // GIVING UP HAS TO BE VISIBLE. The poll used to stop after ten tries and say nothing,
  // which left the worst screen this site can produce: a green "Payment received" banner
  // sitting above a section that reads "Not subscribed", indefinitely, with no next step
  // offered. Someone who has just been charged £20 and is looking at that does not wait
  // — they ask their bank, and a chargeback costs the fee, a penalty on top, and counts
  // against the Stripe account.
  //
  // The money is safe either way: Stripe took the payment and the webhook is what grants
  // access, so a webhook that has not arrived is a delay, not a lost £20. That is exactly
  // what the timed-out state has to say, along with how to reach a person — see the
  // banner below.
  const [stalled, setStalled] = useState(false);

  // `silent` for the automatic fetch below. A toast is the right answer to a button that
  // failed and the wrong one to a background call the member never made: an error they
  // cannot connect to an action of theirs reads as the site being broken. The button below
  // still shows, so the failure is recoverable by pressing it and getting told properly.
  const getInvite = async ({ silent = false } = {}) => {
    if (inviteBusy) return;
    setInviteBusy(true);
    try {
      const { invite_link } = await api.vipInvite();
      setInvite(invite_link);
    } catch (e) {
      // The detail is written to be read by whoever is standing in front of it — a 503
      // names the missing setting, a 502 names the bot's channel permission.
      if (!silent) {
        toast.error(e?.response?.data?.detail || "Couldn't create your channel invite");
      }
    } finally {
      setInviteBusy(false);
    }
  };
  // FETCHED, NOT WAITED FOR. The invite used to appear only when a member pressed a
  // button, so somebody who paid and closed the tab — or who read this page and did not
  // press the thing — had bought the channel and never been handed it. One did. The link
  // is theirs the moment they are a member, so it is on screen the moment they are.
  //
  // Only when they have not already arrived: a member who is in the channel does not need
  // a live invite minted at them every time they open their account page.
  useEffect(() => {
    if (!member || invite || inviteBusy) return;
    if (user?.vip_joined) return;
    getInvite({ silent: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [member, user?.vip_joined]);

  useEffect(() => {
    if (!justPaid || member) return;
    let alive = true;
    let tries = 0;
    const tick = async () => {
      if (!alive) return;
      if (tries >= 10) { setStalled(true); return; }   // ~30s, then say so
      tries += 1;
      try {
        const res = await api.me();
        if (alive && res?.user?.member) { setMember(true); return; }
      } catch { /* transient; try again */ }
      if (alive) setTimeout(tick, 3000);
    };
    const t = setTimeout(tick, 1500);
    return () => { alive = false; clearTimeout(t); };
  }, [justPaid, member, setMember]);

  // BACK FROM STRIPE'S UPGRADE PAGE. Stripe is asked directly rather than waiting on the
  // webhook: they have just paid, and a page still offering the upgrade reads as a charge
  // that bought nothing.
  const justUpgraded = params.get("upgrade") === "success";
  const premium = user?.tier === "premium";
  const [upgradeStalled, setUpgradeStalled] = useState(false);
  const signedIn = !!user;
  useEffect(() => {
    if (!justUpgraded || !signedIn || premium) return undefined;
    let alive = true;
    let tries = 0;
    let timer;
    const tick = async () => {
      tries += 1;
      try {
        const res = await api.billingRefresh();
        if (alive && res?.user?.tier === "premium") { setAccount(res.user); return; }
      } catch { /* transient; try again */ }
      if (!alive) return;
      if (tries >= 6) setUpgradeStalled(true);
      else timer = setTimeout(tick, 3000);
    };
    tick();
    return () => { alive = false; clearTimeout(timer); };
  }, [justUpgraded, signedIn, premium, setAccount]);

  if (!ready) return null;

  if (!user) {
    return (
      <div className="max-w-lg mx-auto py-16 text-center" data-testid="account-signed-out">
        <h1 className="font-head text-2xl font-bold mb-2">Your account</h1>
        <p className="text-muted-foreground text-sm mb-6">
          Sign in to follow your teams, keep your starred games, and manage or cancel
          your subscription. Free, and about ten seconds.
        </p>
        <div className="flex justify-center" ref={signInSlot} />
      </div>
    );
  }

  const source = user.member_source;
  const isStripe = source === "stripe";
  const isComp = source === "code";
  // Access that predates billing. It is permanent — no Stripe event can end it — so the
  // page says so outright rather than leaving someone wondering what happens next.
  const isGrandfathered = user.grandfathered;
  const ending = ends === null ? user.cancel_at_period_end : ends;
  // Stripe's own word for a subscription inside its free period. It is already in
  // ACTIVE_STATUSES, so a trial member is a member everywhere else on the site — this is
  // only about what the dates on this page are CALLED.
  const trialing = user.subscription_status === "trialing";

  // One line that tells you where you stand, in the voice of the channel rather than of
  // a payments processor. It is the first thing under the greeting because "am I still
  // a member?" is the question that brought most people to this page.
  const blurb = !member
    ? `You're signed in, so your starred games and followed teams stick around. The
       members' screens — streaks, mismatches, the full board — are still locked.`
    : ending
      ? `Winding down, but you're still in until the date below. Nothing else to do, and
         you can put it back any time.`
      : isStripe
        ? `You're in — streaks, mismatches and the full board, all unlocked. Follow a few
           teams below and the site starts working for you rather than the other way round.`
        : `You've got the run of the place, on the house. Nothing to pay and nothing to
           cancel.`;

  const openPortal = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const { url } = await api.billingPortal();
      window.location.href = url;
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't open the billing portal");
      setBusy(false);
    }
  };

  const setCancelled = async (cancel) => {
    if (busy) return;
    setBusy(true);
    try {
      const res = await api.billingCancel(cancel);
      setEnds(res.cancel_at_period_end);
      setConfirming(false);
      toast.success(cancel
        ? "Cancelled — you keep access until the end of the period you've paid for"
        : "Subscription resumed");
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't update the subscription");
    } finally {
      setBusy(false);
    }
  };

  const subscribe = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const { url } = await api.billingCheckout();
      window.location.href = url;
    } catch (e) {
      toast.error(e?.response?.data?.detail || "Couldn't start checkout");
      setBusy(false);
    }
  };

  return (
    <div className="max-w-lg mx-auto py-8 space-y-6" data-testid="account-page">
      <div>
        <div className="flex items-center gap-3">
          {user.picture ? (
            <img src={user.picture} alt="" referrerPolicy="no-referrer"
              className="h-11 w-11 rounded-full border border-border shrink-0" />
          ) : null}
          <div className="min-w-0">
            <h1 className="font-head text-2xl font-bold truncate">{greet(user.name)}</h1>
            <p className="text-muted-foreground text-xs truncate">{user.email}</p>
          </div>
        </div>
        <p className="text-sm text-muted-foreground mt-3">{blurb}</p>
      </div>

      {justPaid && !member && !stalled && (
        <div className="flex items-center gap-2 text-sm bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 rounded-lg px-4 py-3">
          <Loader2 className="h-4 w-4 shrink-0 animate-spin" />
          Payment received — setting up your membership…
        </div>
      )}

      {justPaid && member && (
        <div className="flex items-center gap-2 text-sm bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 rounded-lg px-4 py-3">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          You're in. Everything below is unlocked.
        </div>
      )}

      {justUpgraded && (
        <div className={`text-sm rounded-lg px-4 py-3 border ${upgradeStalled && !premium
          ? "bg-amber-500/10 border-amber-500/30 text-amber-400"
          : "bg-emerald-500/10 border-emerald-500/30 text-emerald-400"}`} data-testid="upgrade-result">
          {premium ? "You're on Premium. The combined board is unlocked."
            : upgradeStalled ? "Your upgrade hasn't come through yet. Refresh this page in a few minutes. If you confirmed it with Stripe and it still isn't here, message us and we'll fix it."
            : "Switching you to Premium…"}
        </div>
      )}

      {/* The webhook did not arrive within half a minute. Amber, not red: nothing has
          gone wrong with the payment, and saying so is the whole job of this box. */}
      {justPaid && !member && stalled && (
        <div className="text-sm bg-amber-500/10 border border-amber-500/30 rounded-lg px-4 py-3"
          data-testid="checkout-stalled">
          <p className="flex items-center gap-2 text-amber-400 font-medium">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            Your payment went through, but access hasn't switched on yet
          </p>
          <p className="text-muted-foreground mt-2 leading-relaxed">
            Stripe has your payment and it is safe — this last step is the site catching
            up, and it usually takes seconds. Give the page a refresh in a minute. If it
            still says this, tell me and I'll put it right by hand; you will not be
            charged twice and you won't lose the month.
          </p>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <button
              onClick={() => window.location.reload()}
              data-testid="checkout-stalled-retry"
              className="inline-flex items-center gap-2 text-xs font-medium px-3 py-2 rounded-md bg-secondary border border-border hover:bg-white/10 transition-colors"
            >
              <RotateCcw className="h-3.5 w-3.5" /> Check again
            </button>
            {/* The contact route, HERE rather than only in the card further down. This is
                the one moment on the site where someone is out of pocket and stuck, and
                asking them to scroll for the way to say so is asking too much. */}
            {supportRoutes(config || {}, "access", user).map((r) => (
              <a key={r.kind} href={r.href}
                target={r.kind === "telegram" ? "_blank" : undefined}
                rel={r.kind === "telegram" ? "noreferrer" : undefined}
                data-testid={`checkout-stalled-${r.kind}`}
                className="inline-flex items-center gap-2 text-xs font-medium px-3 py-2 rounded-md bg-secondary border border-border hover:bg-white/10 transition-colors"
              >
                {r.kind === "telegram" ? <Send className="h-3.5 w-3.5" /> : <Mail className="h-3.5 w-3.5" />}
                {r.kind === "telegram" ? "Message me" : "Email me"}
              </a>
            ))}
          </div>
        </div>
      )}

      {/* Straight after checkout this is the first thing on the page, above the
          membership box: someone who has just paid wants to know what to do next, not
          to be told what they already know about their own status. */}
      {justPaid && (
        <WelcomeVideo
          url={tutorialUrl}
          prominent
          title="Start here — how to use the site"
          subtitle="Five minutes on where the value is, how to read a streak, and what the projections mean."
        />
      )}

      <section className="bg-card border border-border rounded-lg p-4">
        <div className="flex items-center gap-2 mb-2">
          <ShieldCheck className={`h-4 w-4 ${member ? "text-emerald-400" : "text-muted-foreground"}`} />
          <h2 className="font-head font-semibold">Membership</h2>
        </div>

        <Row label="Status">
          {member
            ? <span className="text-emerald-400 font-medium">Active</span>
            : <span className="text-muted-foreground">Not subscribed</span>}
        </Row>
        {member && (
          <Row label="Type">
            {isGrandfathered && !isStripe ? "Founding member"
              : isStripe ? (premium ? "Premium subscription" : "Paid subscription")
              : isComp ? "Complimentary" : "Member"}
          </Row>
        )}
        {user.member_since && <Row label="Member since">{fmtDate(user.member_since)}</Row>}
        {/* "Renews" IS WRONG DURING A TRIAL — nothing has been paid yet, so that date is the
            FIRST charge rather than a repeat one, and it is the single date a trial member
            most wants to be sure of. The FAQ promises this page shows it; this is the line
            that has to keep that promise. */}
        {isStripe && user.subscription_ends_at && (
          <Row label={ending ? "Access ends" : trialing ? "Trial ends" : "Renews"}>
            {fmtDate(user.subscription_ends_at)}
          </Row>
        )}

        {/* THE OTHER HALF OF WHAT THEY BOUGHT. Paying unlocked this site; the channel is
            where the picks actually go out, and until now nothing here handed it over.
            Highest on the page a member looks at, because on a ten-day trial the cost of
            them not finding it is a tenth of the window gone. */}
        {member && (
          <div className="mt-4 pt-4 border-t border-border">
            {invite ? (
              <a
                href={invite}
                target="_blank"
                rel="noreferrer"
                data-testid="vip-invite-link"
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-3 rounded-md bg-primary text-black font-semibold hover:opacity-90 transition-opacity">
                <Send className="h-4 w-4" /> Open the VIP channel
              </a>
            ) : (
              <button
                onClick={() => getInvite()}
                disabled={inviteBusy}
                data-testid="vip-invite-button"
                className="w-full inline-flex items-center justify-center gap-2 px-4 py-3 rounded-md bg-primary text-black font-semibold hover:opacity-90 transition-opacity disabled:opacity-50">
                {inviteBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
                Join the VIP channel
              </button>
            )}
            {/* SAID BEFORE THEY PRESS IT. The link works once and is theirs — somebody who
                forwards it to a friend has given away their own seat and finds out at the
                door, which is a worse way to learn it than being told here. */}
            <p className="mt-2 text-xs text-muted-foreground">
              Your own invite — it works once and can't be shared.
            </p>
          </div>
        )}
      </section>

      {/* The cancellation route, and the reason this page exists. */}
      <section className="bg-card border border-border rounded-lg p-4">
        <div className="flex items-center gap-2 mb-3">
          <CreditCard className="h-4 w-4 text-muted-foreground" />
          <h2 className="font-head font-semibold">Billing</h2>
        </div>

        {isStripe || user.has_billing ? (
          <>
            {isStripe && !ending && !(justUpgraded && !upgradeStalled) && (
              <div className="mb-4 empty:hidden"><UpgradeToPremium config={config} /></div>
            )}
            <p className="text-sm text-muted-foreground mb-3">
              {ending
                ? (isGrandfathered
                    ? "Your subscription is set to end. Your original access predates subscriptions and stays either way."
                    : "Your subscription is set to end — you keep access until the date above, and you won't be charged again.")
                : "Cancel any time. Cancelling takes effect at the end of the period you've already paid for, so you keep what you bought."}
            </p>
            {/* CANCELLING FIRST, and on this page rather than behind a redirect. The
                portal below is for cards and invoices; sending someone off-site to stop
                paying is where they give up and email you, or call their bank. */}
            {ending ? (
              <button
                onClick={() => setCancelled(false)}
                disabled={busy}
                data-testid="resume-subscription"
                className="w-full flex items-center justify-center gap-2 text-sm font-medium px-4 py-2.5 rounded-md bg-secondary border border-border hover:bg-white/10 transition-colors disabled:opacity-50"
              >
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <RotateCcw className="h-4 w-4" />}
                Resume subscription
              </button>
            ) : confirming ? (
              <div className="rounded-md border border-border bg-secondary/50 p-3" data-testid="cancel-confirm">
                <p className="text-sm text-foreground mb-1">Cancel your subscription?</p>
                <p className="text-xs text-muted-foreground mb-3">
                  You'll keep access until {fmtDate(user.subscription_ends_at) || "the end of the current period"},
                  and you won't be charged again. You can restart any time.
                </p>
                <div className="flex gap-2">
                  <button
                    onClick={() => setCancelled(true)}
                    disabled={busy}
                    data-testid="cancel-confirm-yes"
                    className="flex-1 flex items-center justify-center gap-2 text-sm font-medium px-3 py-2 rounded-md border border-red-500/40 text-red-400 hover:bg-red-500/10 transition-colors disabled:opacity-50"
                  >
                    {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
                    Yes, cancel
                  </button>
                  <button
                    onClick={() => setConfirming(false)}
                    disabled={busy}
                    data-testid="cancel-confirm-no"
                    className="flex-1 text-sm font-medium px-3 py-2 rounded-md bg-secondary border border-border hover:bg-white/10 transition-colors"
                  >
                    Keep it
                  </button>
                </div>
              </div>
            ) : (
              <button
                onClick={() => setConfirming(true)}
                disabled={busy}
                data-testid="cancel-subscription"
                className="w-full flex items-center justify-center gap-2 text-sm font-medium px-4 py-2.5 rounded-md border border-border text-muted-foreground hover:text-foreground hover:bg-white/10 transition-colors disabled:opacity-50"
              >
                <XCircle className="h-4 w-4" />
                Cancel subscription
              </button>
            )}

            <button
              onClick={openPortal}
              disabled={busy}
              data-testid="manage-subscription"
              className="mt-2 w-full flex items-center justify-center gap-2 text-xs text-muted-foreground hover:text-foreground transition-colors disabled:opacity-50"
            >
              <ExternalLink className="h-3.5 w-3.5" />
              Update card or view invoices
            </button>
          </>
        ) : isComp ? (
          // No Stripe customer, so no portal. Say so rather than showing a dead button.
          <p className="text-sm text-muted-foreground">
            Your access was granted directly rather than bought, so there's no subscription
            to cancel and nothing to pay. Get in touch if you'd like it removed.
          </p>
        ) : member ? (
          <p className="text-sm text-muted-foreground">
            You had access before subscriptions existed here, and you keep it — there's
            nothing to pay and nothing to cancel. Get in touch if you'd like it removed.
          </p>
        ) : (
          <>
            <p className="text-sm text-muted-foreground mb-3">
              Subscribe to unlock the streaks, mismatches and the full board. Cancel any
              time from this page.
            </p>
            <button
              onClick={subscribe}
              disabled={busy}
              data-testid="account-subscribe"
              className="w-full flex items-center justify-center gap-2 text-sm font-semibold px-4 py-2.5 rounded-md bg-primary text-primary-foreground hover:opacity-90 transition-opacity disabled:opacity-50"
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
              Subscribe
            </button>
          </>
        )}
      </section>

      {/* Teams before the video: someone who has been here a week has watched it, and the
          thing they came back to change is what the site follows for them. */}
      {/* DISPLAY FIRST, above the lists. It is the only block on this page that changes
          how every OTHER page reads, so a reader who came here to make the site easier
          to read should not have to scroll past their teams to find it. */}
      <Preferences />

      <AccountTeams />

      {member && !justPaid && (
        <WelcomeVideo
          url={tutorialUrl}
          title="How to use the site"
          subtitle="Where the value is, how to read a streak, and what the projections mean."
        />
      )}

      {/* MEMBERS ONLY, because the feed it hands out is the paid board. Rendering the
          card to a non-member would offer a link whose endpoint answers 402 — a button
          that exists to fail. */}
      {member && <CalendarFeed />}

      {/* Below billing on purpose. Cancelling is self-service and comes first; this is
          for the things a button cannot settle — refunds above all. */}
      {/* FEEDBACK ABOVE SUPPORT, because they are different things and the order says
          so: support is for when something is wrong with YOUR account, feedback is for
          when something is wrong with the SITE. Somebody arriving with the second should
          not have to read about refunds first. */}
      <FeedbackBox />

      {/* THE TIP JAR LAST, and only when the owner has configured one and the reader is
          not already paying — donate.js argues both. */}
      {showDonate(config, { member }) && <DonateBox config={config} />}

      <SupportCard config={config} showCancelPointer={member && (isStripe || user.has_billing)} />

      <a href="/faq" className="block text-sm text-primary hover:underline" data-testid="account-faq">
        Questions about your subscription
      </a>

      <button
        onClick={() => { signOut(); navigate("/scanner"); }}
        data-testid="account-signout"
        className="flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground transition-colors"
      >
        <LogOut className="h-4 w-4" /> Sign out
      </button>
    </div>
  );
}
