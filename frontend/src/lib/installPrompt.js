// ADD TO HOME SCREEN, AND WHY IT NEEDED ANY CODE AT ALL.
//
// The manifest has been there and correctly wired in index.html the whole time, so the
// site has always been installable. Nothing ever said so. An install that nobody is
// offered does not happen, and this board is read on a phone more than anywhere else —
// an icon on the home screen is the difference between a site somebody remembers to open
// and one they do not.
//
// THE TWO PLATFORMS BEHAVE COMPLETELY DIFFERENTLY and that is the whole file:
//
//   Android/Chrome fires `beforeinstallprompt`, which can be captured and replayed later
//   from a click. Calling prompt() without a user gesture is refused, so the event is
//   stored and fired from the button.
//
//   iOS Safari fires nothing and exposes no API. The only route is Share -> Add to Home
//   Screen, done by hand. So on iOS the button cannot install anything and must not
//   pretend to — it shows the steps instead.
//
// ALREADY INSTALLED MEANS SAY NOTHING. A standalone window asking you to install the app
// you are already inside is the kind of detail that makes a site feel unfinished.

/** Remembered dismissal, so a declined prompt does not come back on every page. */
export const DISMISS_KEY = "cm_install_dismissed";

/** Days a dismissal holds. Long enough not to nag, short enough to catch a new phone. */
export const DISMISS_DAYS = 60;

/**
 * Is the page already running as an installed app?
 *
 * TWO CHECKS, because the two platforms report it differently: the standard display-mode
 * media query, and `navigator.standalone`, which is iOS's own and predates it.
 */
export function isInstalled(win = typeof window !== "undefined" ? window : null) {
  if (!win) return false;
  try {
    if (win.matchMedia?.("(display-mode: standalone)")?.matches) return true;
  } catch { /* matchMedia missing in some embedded views */ }
  return !!win.navigator?.standalone;
}

/** iOS Safari, where there is no install API and the steps have to be shown by hand. */
export function isIOS(nav = typeof navigator !== "undefined" ? navigator : null) {
  const ua = String(nav?.userAgent || "");
  // iPadOS 13+ reports itself as a Mac; the touch-point count is what separates them.
  const iPadOS = /Macintosh/.test(ua) && (nav?.maxTouchPoints || 0) > 1;
  return /iPad|iPhone|iPod/.test(ua) || iPadOS;
}

/**
 * Has the reader already said no recently?
 *
 * Wrapped in try/catch and defaulting to "not dismissed": a private window throws on
 * localStorage, and the failure mode should be an offer nobody needed rather than a
 * button that never appears.
 */
export function wasDismissed(now = Date.now(), storage = safeStorage()) {
  try {
    const raw = storage?.getItem(DISMISS_KEY);
    if (!raw) return false;
    const at = Number(raw);
    if (!Number.isFinite(at)) return false;
    return now - at < DISMISS_DAYS * 86400000;
  } catch {
    return false;
  }
}

export function remember(now = Date.now(), storage = safeStorage()) {
  try {
    storage?.setItem(DISMISS_KEY, String(now));
  } catch { /* private mode: the offer simply returns next visit */ }
}

function safeStorage() {
  try {
    return typeof localStorage !== "undefined" ? localStorage : null;
  } catch {
    return null;
  }
}

/**
 * What the button should do, given everything known.
 *
 *   "hidden"  nothing to offer — already installed, or recently declined
 *   "prompt"  Android: a captured event is ready to replay from a click
 *   "ios"     iOS: show the Share -> Add to Home Screen steps
 *
 * Android WITHOUT a captured event is "hidden" rather than "ios": Chrome withholds the
 * event when the site is already installed or does not qualify, and showing iOS steps to
 * an Android user would be instructions for a menu they do not have.
 */
export function mode({ installed, ios, dismissed, hasEvent }) {
  if (installed || dismissed) return "hidden";
  if (hasEvent) return "prompt";
  return ios ? "ios" : "hidden";
}

/** The iOS steps, in the order they appear on the phone. */
export const IOS_STEPS = [
  "Tap the Share button at the bottom of Safari",
  "Scroll down and tap “Add to Home Screen”",
  "Tap “Add” — the Corner Model icon appears with your apps",
];

/**
 * Fire a captured prompt and report what the reader chose.
 *
 * Returns "accepted", "dismissed" or "unavailable". The event is single-use — Chrome will
 * not let the same one be replayed — so the caller must drop its reference afterwards
 * whatever the answer, which is why this never returns the event.
 */
export async function fire(evt) {
  if (!evt?.prompt) return "unavailable";
  try {
    await evt.prompt();
    const choice = await evt.userChoice;
    return choice?.outcome === "accepted" ? "accepted" : "dismissed";
  } catch {
    return "unavailable";
  }
}
