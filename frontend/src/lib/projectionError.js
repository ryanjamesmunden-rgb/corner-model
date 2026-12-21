// WHY THE PROJECTED BOARD IS EMPTY — in the board's own terms.
//
// THE BUG THIS EXISTS TO FIX. "Projected corners isn't loading" was two faults at once.
// `api.projections` carried no timeout, so axios waited forever and the page sat on
// "Projecting every fixture…" with nothing to show; and the one error line it did have
// read "Couldn't load the projections — try again", with no way to try again and no clue
// which of four different things had gone wrong.
//
// The classification is shared with the value board (valueErrorOf) because an axios
// failure is an axios failure. The WORDING is not shared, and must not be: the value
// board's copy reassures the reader that "your prices are stored", which is a statement
// about data they entered. This board projects every fixture from match history — none of
// it is the reader's, so that sentence would be answering a question nobody asked.

import { valueErrorOf } from "./valueError";

export const PROJECTION_ERRORS = {
  signed_out: {
    title: "Sign in to see projected corners",
    detail: "The ranking is free to read once you are signed in — it names no bet and"
      + " costs nothing.",
  },
  not_member: {
    title: "The full projected ranking is for members",
    detail: "The top of the board is open to anyone signed in. Members see every row, at"
      + " both ends of the ranking.",
  },
  busy: {
    title: "The projections timed out",
    detail: "Every upcoming fixture is projected from scratch when the window has not been"
      + " built yet, which can outlast the gateway. Nothing is wrong with the data — give"
      + " it a moment and try again.",
  },
  failed: {
    title: "The projections could not be loaded",
    detail: "Something went wrong fetching them, so this is not a statement about what is"
      + " on. Try again, and if it keeps happening the status is worth quoting.",
  },
};

/**
 * An axios failure -> the title and detail to render.
 *
 * A TIMEOUT HAS NO RESPONSE, so it classifies as `busy` rather than `failed`, which is
 * the whole point of having this: the 45s timeout now on api.projections fires exactly
 * when a window is being rebuilt, and the honest thing to tell the reader then is to wait.
 */
export function projectionError(err) {
  const kind = valueErrorOf(err);
  const base = PROJECTION_ERRORS[kind];
  const status = err?.response?.status;
  return {
    kind,
    title: base.title,
    // Shown, not logged: nobody has a console open on a phone, and the status is the one
    // thing that makes a report worth acting on.
    detail: status && kind !== "signed_out" && kind !== "not_member"
      ? `${base.detail} (HTTP ${status})` : base.detail,
  };
}
