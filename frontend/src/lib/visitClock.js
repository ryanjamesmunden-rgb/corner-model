// How long a signed-out visitor gets with the tools before being asked to sign in.
//
// WHAT THIS IS AND IS NOT. It is a soft gate. Every byte of it runs in the visitor's own
// browser, so anyone who opens a private window, clears site data or knows what
// localStorage is walks straight through it. That is not a flaw to be fixed here — it is
// what a client-side trial IS, and the only honest fix is to stop sending the data, which
// is what MembersOnly does on the paid boards. This exists to convert the ordinary
// visitor, who will not do any of those things, and it should never be described to
// anyone as protection.
//
// SO THE PAID BOARDS DO NOT USE IT. Scanner, Bets and the EV board gate server-side on a
// 402 and send nothing to a non-member. The trial covers the FREE tools only — the ones
// that were fully open yesterday — and its job is to turn a reader into an account.

/** The budget, in milliseconds. */
export const TRIAL_MS = 15 * 60 * 1000;

/** Where the spent time lives. Versioned so the shape can change without stale reads. */
export const STORAGE_KEY = "cm.trial.v1";

// WARN BEFORE IT RUNS OUT, because a countdown that only appears at zero reads as a
// trick. At three minutes there is still time to decide the site is worth an account.
export const WARN_AT_MS = 3 * 60 * 1000;

// NOTHING IS COUNTED IN LUMPS BIGGER THAN THIS. The ticker adds the gap since its last
// tick, and a laptop that sleeps for an hour with the tab open produces one enormous gap.
// Charging that to the budget would expire a visitor who read one page and shut the lid,
// and they would come back to a wall having used ninety seconds. Anything longer than a
// few seconds is a machine that was not being used, so it is discarded rather than capped
// at the cap — capping would still charge the maximum for time nobody spent.
export const MAX_TICK_MS = 5000;

// CRAWLERS ARE NEVER ON THE CLOCK.
//
// The stats pages stay open precisely so Google keeps indexing them, and a crawler has no
// localStorage that survives between fetches, so in practice it would always be inside its
// first fifteen minutes anyway. This is belt and braces: if the budget ever moves to a
// cookie or a header, the exemption is already written down and does not have to be
// rediscovered after a month of lost traffic.
//
// Matching on user agent is spoofable, which does not matter: someone spoofing Googlebot
// to read a corner-streak board is welcome to it.
const CRAWLER = /bot|crawler|spider|crawling|slurp|bingpreview|facebookexternalhit|embedly|quora link preview|showyoubot|outbrain|pinterest|vkshare|w3c_validator|whatsapp|telegrambot|discordbot|lighthouse|headlesschrome/i;

export function isCrawler(ua) {
  return CRAWLER.test(String(ua || ""));
}

/** Milliseconds already spent, read defensively. */
export function readUsed(storage) {
  // EVERY ACCESS IS GUARDED, not just the parse. A private window can throw on the
  // getter itself, not merely return null, and an uncaught throw here would take down
  // every page the gate wraps — which is all of the free tools.
  try {
    const raw = storage?.getItem?.(STORAGE_KEY);
    if (!raw) return 0;
    const used = JSON.parse(raw)?.usedMs;
    // A negative or absurd number is corruption, not a reading. Treating it as 0 hands
    // back a fresh trial, which is the safe direction to be wrong in: the cost is one
    // visitor getting a second fifteen minutes, against a visitor locked out for ever by
    // a bad write.
    return Number.isFinite(used) && used >= 0 ? Math.min(used, TRIAL_MS) : 0;
  } catch {
    return 0;
  }
}

/** Persist the spent time. Silent on failure — the trial still runs for this session. */
export function writeUsed(storage, usedMs) {
  // THE ABSENT STORAGE IS CHECKED, NOT OPTIONAL-CHAINED PAST. `storage?.setItem?.(…)`
  // with no storage evaluates to undefined without throwing, so the function would
  // return true having written nothing — a lie the caller uses to decide whether the
  // budget survives a reload.
  if (typeof storage?.setItem !== "function") return false;
  try {
    storage.setItem(STORAGE_KEY, JSON.stringify({ usedMs: Math.max(0, usedMs) }));
    return true;
  } catch {
    return false;
  }
}

/** Clear it. Called when somebody signs in, so returning signed-out is a fresh start. */
export function clearUsed(storage) {
  if (typeof storage?.removeItem !== "function") return false;
  try {
    storage.removeItem(STORAGE_KEY);
    return true;
  } catch {
    return false;
  }
}

/**
 * What the gate should do, given everything known about this visitor.
 *
 * ONE FUNCTION SO THERE IS ONE ANSWER. The countdown strip, the wall and the decision to
 * keep ticking all read from this, rather than each re-deriving "are they allowed in"
 * from user + usedMs + ready. Three copies of that condition is three chances for the
 * wall to appear to a paying member.
 */
export function trialState({ signedIn, ready, usedMs, ua }) {
  // AUTH FIRST, AND BEFORE `ready`. A signed-in visitor has no trial at all, so the
  // moment the session resolves there is nothing to count and nothing to show.
  if (signedIn) return { status: "open", remainingMs: null, reason: "signed-in" };
  // UNRESOLVED IS OPEN, NOT LOCKED. Until the session comes back everyone looks signed
  // out, and flashing a sign-up wall at a member who is already paying is the single
  // worst thing this file could do. It costs a few hundred milliseconds of ungated
  // access to somebody who was going to get it anyway.
  if (!ready) return { status: "open", remainingMs: null, reason: "resolving" };
  if (isCrawler(ua)) return { status: "open", remainingMs: null, reason: "crawler" };

  const remainingMs = Math.max(0, TRIAL_MS - usedMs);
  if (remainingMs <= 0) return { status: "expired", remainingMs: 0, reason: "spent" };
  return {
    status: remainingMs <= WARN_AT_MS ? "warning" : "trial",
    remainingMs,
    reason: "trial",
  };
}

/** Whether the clock should be running right now. */
export function shouldTick({ status, visible, onGatedPage }) {
  // ONLY WHILE THE TOOLS ARE ACTUALLY IN FRONT OF THEM. A visitor reading a fixture page
  // for twenty minutes has used none of the trial, because the fixture pages are not what
  // the trial is rationing. Charging for time spent on the open pages would mean the
  // budget runs out for people who never opened a tool, and the wall they then hit would
  // be the first they had heard of any of this.
  if (!onGatedPage) return false;
  // A BACKGROUND TAB IS NOT A VISIT. Left out, the commonest way to spend the budget
  // would be opening the site in a tab and going to lunch.
  if (!visible) return false;
  return status === "trial" || status === "warning";
}

/** mm:ss for the countdown. */
export function formatRemaining(ms) {
  const total = Math.max(0, Math.ceil(ms / 1000));
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}
