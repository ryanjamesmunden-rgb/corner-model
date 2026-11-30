// WHY THE VALUE BOARD IS EMPTY — the four answers, kept apart.
//
// THE BUG THIS EXISTS TO FIX. The board's fetch ended in `.catch(() => setRows([]))`, and
// its empty state carries the sentence "You haven't priced anything yet." above a comment
// claiming it is "reached only when nothing at all is stored". It was not. A 401, a 402, a
// 502 from a worker still building the board, a dropped connection and a genuinely empty
// board all arrived at the same screen, wearing the one message that is a statement of
// fact about the reader's own data.
//
// So the board told somebody who had priced forty games that they had priced nothing, and
// stayed on that story across three separate reports. Nobody could diagnose it from the
// outside — including from a session with the repository open — because the screen was the
// same whatever had happened.
//
// Four kinds, because each needs a different action from a different person: sign in, pay,
// wait and retry, or go and price something.

export const VALUE_ERRORS = {
  signed_out: {
    title: "Sign in to see your value board",
    detail: "This board is the finished product — live prices the model disagrees with — so"
      + " it is the one screen with no preview.",
  },
  not_member: {
    title: "The value board is for members",
    detail: "Enter the code from the channel on your account page and it unlocks straight"
      + " away.",
  },
  busy: {
    title: "The board timed out",
    detail: "The server was still building it. This is not a problem with your prices —"
      + " they are stored. Give it a moment and try again.",
  },
  failed: {
    title: "The board could not be loaded",
    detail: "Something went wrong fetching it, so this is not a statement about what you"
      + " have priced. Try again, and if it keeps happening the status is worth quoting.",
  },
};

/**
 * An axios failure -> which of the four it was.
 *
 * NO RESPONSE AT ALL IS `busy`, NOT `failed`, and that is the case this most needs to get
 * right. A board that takes longer than the gateway allows comes back as a dropped
 * connection with no status on it, which is indistinguishable from a network blip from
 * here and is the single likeliest thing to be happening — so it gets the message that
 * says the prices are safe and suggests waiting, rather than one implying the data is bad.
 */
export function valueErrorOf(err) {
  const status = err?.response?.status;
  if (status === 401) return "signed_out";
  if (status === 402) return "not_member";
  if (status === 408 || status === 502 || status === 503 || status === 504) return "busy";
  if (!status) return "busy";
  return "failed";
}

/** The message to render, with the status appended where there is one worth quoting. */
export function valueErrorMessage(err) {
  const kind = valueErrorOf(err);
  const base = VALUE_ERRORS[kind];
  const status = err?.response?.status;
  return {
    kind,
    title: base.title,
    // The status is the one thing that makes a report actionable, so it is shown rather
    // than logged to a console nobody has open on a phone.
    detail: status && kind !== "signed_out" && kind !== "not_member"
      ? `${base.detail} (HTTP ${status})` : base.detail,
  };
}
