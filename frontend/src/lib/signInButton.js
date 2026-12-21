/** Which Google button to draw, given where it is being drawn.
 *
 * WHY THIS IS A FUNCTION AND NOT TWO LINES INSIDE AuthContext. It was two lines inside
 * AuthContext, and they read the viewport to decide: under 640px, `type: "icon"`, a bare
 * circular G. That is right for the header and the comment said so — "on a phone the
 * worded button eats most of a narrow header. The G on its own is universally understood,
 * and the header is not where sign-in gets explained."
 *
 * The same call renders the button on the Join page's checkout step, which IS where it
 * gets explained, and the viewport cannot tell the two apart. A winner of the VIP
 * giveaway pressed Subscribe on a phone and got a sentence followed by an unlabelled
 * circle: "You have to click the google button to get past this step. Nothing there says
 * to click that button, so it took me a min." Someone who had already decided to pay,
 * stopped by the last control in the flow not looking like a control.
 *
 * So the caller says what the button is for and the width only decides how a HEADER
 * button looks. Pulled out here because that rule is worth a test, and a decision taken
 * inside a useCallback that talks to Google's SDK is not reachable from one.
 */

/** Google caps the rendered width at 400 and ignores values it cannot use. */
export const MIN_WIDTH = 200;
export const MAX_WIDTH = 400;

export function buttonOptions({ labelled = false, narrow = false, width = 0 } = {}) {
  const opts = {
    theme: "filled_black",
    shape: "pill",
    size: labelled ? "large" : "medium",
  };
  // "Continue with Google" rather than "Sign in with": the first sign-in CREATES the
  // account, so most people pressing this have no account yet and "sign in" reads as
  // something they are not eligible for.
  if (narrow && !labelled) opts.type = "icon";
  else opts.text = "continue_with";
  // Matched to the column it sits in, so it reads as the next button after the one just
  // pressed. Only for a labelled button: a header button is sized by its own slot.
  if (labelled && width > 0) {
    opts.width = Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, Math.round(width)));
  }
  return opts;
}
