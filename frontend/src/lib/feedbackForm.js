// THE RULES THE FEEDBACK BOX FOLLOWS, SEPARATE FROM THE BOX.
//
// feedback.py holds the same floors on the server and is the one that matters — a client
// check is a courtesy, not a guard, and anything here could be bypassed by anyone who
// cared to. The point of restating them is that somebody typing gets told before they
// press send rather than after, which is the difference between a correction and a
// rejection.
//
// THEY HAVE TO AGREE, so the numbers are stated once here and asserted against the
// server's own constants in the test. A client floor stricter than the server's silently
// refuses messages the server would have taken; looser, and the reader gets an error
// after composing.

export const TOPICS = [
  { id: "idea", label: "An idea" },
  { id: "bug", label: "Something looks wrong" },
  { id: "data", label: "A number looks wrong" },
  { id: "other", label: "Something else" },
];

export const DEFAULT_TOPIC = "other";
export const MIN_LENGTH = 4;
export const MAX_LENGTH = 2000;

/** Characters left, for the counter. Negative is over. */
export const remaining = (text) => MAX_LENGTH - String(text || "").length;

/**
 * Should Send be live?
 *
 * Trimmed, because four spaces is not four characters of anything, and the server will
 * refuse it on exactly that reasoning.
 */
export const canSend = (text) => {
  const t = String(text || "").trim();
  return t.length >= MIN_LENGTH && t.length <= MAX_LENGTH;
};

/**
 * The line under the box, or "" when there is nothing to say.
 *
 * SILENT UNTIL SOMEBODY HAS STARTED. An empty box telling you it is too short is
 * scolding a reader for not having typed yet.
 */
export function hint(text) {
  const raw = String(text || "");
  const t = raw.trim();
  if (!t) return "";
  if (t.length < MIN_LENGTH) return "A little more than that.";
  const left = remaining(raw);
  if (left < 0) return `${Math.abs(left)} characters too long.`;
  // Only once it is close: a counter that runs from 2000 is noise on a one-line note.
  if (left <= 200) return `${left} characters left.`;
  return "";
}

/**
 * Turn whatever the request threw into something worth reading.
 *
 * THE SERVER'S OWN WORDS WHERE THERE ARE ANY. It writes its refusals to be shown —
 * "Thanks — give it a minute before the next one." is better than anything that could be
 * derived from a 429 here, and deriving one would mean two places writing the same
 * sentence differently.
 */
export function errorText(err) {
  const detail = err?.response?.data?.detail;
  if (typeof detail === "string" && detail) return detail;
  const status = err?.response?.status;
  if (status === 401) return "Sign in first — it is free, and it means we can reply.";
  if (status === 429) return "Give it a minute before the next one.";
  return "That did not send. Try again in a moment.";
}
