// The join page's half of the weekly trial cap.
//
// THE SERVER DECIDES; THIS ONLY EXPLAINS. backend/trial_cap.py counts the week's trials and
// backend/server.py withdraws the free days when the count is spent. Nothing here can grant
// or refuse anything — it turns the served state into the words on the page, the same
// division of labour signupWindow.js has with signup.py.
//
// WHY THE PAGE NEEDS TO KNOW AT ALL, rather than finding out at checkout: a visitor who
// presses "Start 7 days free" and arrives at a £20 payment page has been misled, and it is
// the one failure this flow has already been burned by twice (see trialOffer's own notes).
// So a spent week has to change the page BEFORE the click.

// Below this, the page says how many are left. Above it, saying so is a boast about how few
// people have signed up rather than scarcity — "9 of 10 left" sells nothing.
const SCARCE_AT = 6;

/**
 * Should the trial be offered at all right now?
 *
 * Returns false only when the cap is on AND spent. An absent or malformed `trial_cap` —
 * an older backend, a failed config fetch — reads as no cap, which keeps the page working
 * exactly as it did before this existed.
 */
export const trialAvailable = (cap = null) =>
  !(cap?.enabled && cap?.full);

/**
 * The countdown line, or "" when there is nothing worth saying.
 *
 * SAYS THE NUMBER ONLY WHEN IT IS SMALL. The point of the line is urgency; printing
 * "10 of 10 left" every Monday morning trains people to ignore it by Thursday.
 */
export const scarcityNote = (cap = null) => {
  if (!cap?.enabled || cap.full) return "";
  const left = Number(cap.left) || 0;
  if (left < 1 || left > SCARCE_AT) return "";
  return left === 1
    ? "1 free trial left this week"
    : `${left} of ${cap.cap} free trials left this week`;
};

/**
 * What to show where the trial offer was, once the week's allowance has gone.
 *
 * Null unless the cap is on, spent, and this visitor could otherwise have had a trial —
 * a member, and anyone who has already had their free week, must not be shown a waiting
 * list for something that was never on offer to them.
 *
 * `resets` is derived from the served ISO timestamp rather than computed from today, so
 * the date on the page is the date the backend will actually refill on.
 */
export const capNotice = ({ cap = null, trialEligible = false } = {}) => {
  if (!cap?.enabled || !cap.full || !trialEligible) return null;
  let resets = "";
  if (cap.resets_at) {
    const d = new Date(cap.resets_at);
    // An invalid date renders "Invalid Date" rather than throwing, which would put those
    // words on a payment page. Checked instead of trusted.
    if (!Number.isNaN(d.getTime())) {
      resets = d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
    }
  }
  return {
    headline: `This week's ${cap.cap || ""} free trials have gone`.replace("  ", " "),
    // NAMES BOTH WAYS FORWARD, because a notice with one option is a refusal. The paid
    // route is open this minute and the free one is a week away, and which of those suits
    // somebody is not this page's business to assume.
    reason: resets
      ? `${cap.cap} people start a free week each Monday, so nobody's trial straddles two `
        + `different weeks of results. The next ${cap.cap} open on ${resets}.`
      : `${cap.cap} people start a free week each Monday, so nobody's trial straddles two `
        + "different weeks of results.",
    resets,
  };
};
