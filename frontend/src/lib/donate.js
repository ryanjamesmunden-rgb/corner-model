// THE TIP JAR, AND WHO SEES IT.
//
// The server decides whether this exists at all — DONATE_URL empty means no box — and
// this decides whether to show it to the person looking. Both halves matter: a setting
// nobody configured should render nothing, and a configured one still should not be put
// in front of everybody.
//
// MEMBERS ARE NOT ASKED BY DEFAULT, and that is the argument rather than an accident.
// Somebody already paying £20 a month shown a tip jar reads as double-dipping, and it
// cheapens the subscription — the implication being that what they pay for is not quite
// enough. The people who get real value here without paying are the ones it is for. The
// owner can override it with DONATE_ASK_MEMBERS, because it is their site and their call.

/** Only external, only http(s). A donate box is a link somebody is asked to trust. */
export function safeUrl(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  try {
    const u = new URL(s);
    // http: allowed alongside https: because some self-hosted tip pages are still plain,
    // and a link that silently does not render is harder to debug than one that works.
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : "";
  } catch {
    // Not an absolute URL. A relative one would point back at this site, which is never
    // what a donate link is, so it is refused rather than guessed at.
    return "";
  }
}

/**
 * Should the box render for this reader?
 *
 * Needs a usable URL AND either a non-member or the owner's explicit override.
 */
export function showDonate(config, { member } = {}) {
  if (!safeUrl(config?.donate_url)) return false;
  return !member || !!config?.donate_ask_members;
}

/**
 * The owner's own line above the button.
 *
 * Falls back to something plain rather than nothing: a bare "Donate" button asks for
 * money without saying what for, which is the version people ignore.
 */
export function note(config) {
  const n = String(config?.donate_note || "").trim();
  return n || "The free boards cost money to run. If they have been useful, there is a tip jar.";
}

/** Where the button goes, or "" when there is nothing to link to. */
export const url = (config) => safeUrl(config?.donate_url);
