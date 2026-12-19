// WHAT THE ASK PAGE SAYS WHEN THINGS GO WRONG, AND WHAT IT SENDS BACK UP.
//
// Two decisions live here rather than in the component, because both are the kind that
// look fine on screen and are wrong:
//
// 1. A 402 FROM THIS ENDPOINT IS NOT "SUBSCRIBE". Every other members-only call on this
//    site answers 402 when the reader has no membership. This one also answers 402 when a
//    member has spent their monthly allowance — so the generic message would tell a paying
//    member to subscribe, which is the worst thing it could say to them.
//
// 2. WHAT GOES BACK UP AS HISTORY. The server rebuilds history from text and throws away
//    anything else, so sending more is sending tokens we get billed for. Six turns is a
//    follow-up or two ("and away?"), which is what a conversation here actually is.

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);

/** How many prior turns travel with a question. Each one is billed again, every turn. */
export const HISTORY_TURNS = 6;

/** The longest question the server will take, mirrored so the box can say so first. */
export const MAX_QUESTION = 500;

/**
 * The turns to send with a new question: the tail of the thread, text only.
 *
 * Pending and failed turns are dropped — a question that never got an answer would
 * otherwise go up twice, and an error bubble is not something the model should read back.
 */
export const historyFor = (thread, limit = HISTORY_TURNS) =>
  (thread || [])
    .filter((m) => (m.role === "user" || m.role === "assistant")
      && typeof m.text === "string" && m.text.trim() && !m.error && !m.pending)
    .slice(-limit)
    .map((m) => ({ role: m.role, content: m.text }));

/**
 * What to show the reader when a question fails.
 *
 * `detail` carries the server's own wording where there is one, because for the two
 * cases that matter — the allowance and a question too broad to settle — the server
 * knows something the page does not.
 */
export const askErrorText = (err) => {
  const status = err?.response?.status;
  const detail = err?.response?.data?.detail;
  if (status === 401) return "Sign in to ask a question.";
  // 402 is BOTH "not a member" and "allowance spent". Only the server knows which, so its
  // wording wins and the fallback is the one that does not insult a paying member.
  if (status === 402) return detail || "Asking is part of the membership.";
  if (status === 429) return "Busy for a moment — ask again shortly.";
  if (status === 503) return "The assistant is not switched on yet.";
  if (status === 400) return detail || "Try asking about one team or one game.";
  if (status === 502) return "Could not answer that one. Try rewording it.";
  return detail || err?.message || "Could not answer that right now.";
};

/**
 * The line under the box: how much of the month is left, or null to say nothing.
 *
 * Silent above 25%. A counter on screen from the first question turns a generous
 * allowance into something to ration, and the whole point of the cap is that a member
 * asking normal questions never meets it.
 */
export const allowanceNote = (allowance) => {
  if (!allowance || allowance.exhausted) return null;
  const left = num(allowance.allowance_left_pct);
  if (left === null || left > 25) return null;
  return `${left}% of this month's questions left — it resets on the 1st.`;
};

/**
 * Does this answer name a bet, and so need the 18+ line under it?
 *
 * A BACKSTOP, NOT THE RULE. The system prompt tells the model to end a bet answer with
 * the 18+ line itself; this catches the turn where it forgets. So it is deliberately
 * biased toward saying yes: a warning on a stat answer is clutter, a bet with no warning
 * is the thing we must not ship.
 *
 * A decimal price is the signal that actually survives — "Bet365" has no word boundary
 * after "Bet", "at 2.10" has no @, and a model writes the price a dozen ways. A plain
 * record ("5 of 10", "70%") has no two-decimal number in it; a league average (5.39)
 * does, which is the false positive this accepts on purpose.
 */
export const namesABet = (text) => {
  const s = String(text || "");
  return /\d\.\d{2}\b/.test(s) || /\b(odds|price|stake|back(ing)?|bet(s|ting)?)\b/i.test(s);
};
