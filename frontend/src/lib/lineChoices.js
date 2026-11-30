// WHICH RUNGS THE PANEL WILL ARGUE ABOUT, AND WHICH ONE IT OPENS ON.
//
// The "Does it land?" panel used to pick one line for you — the rung nearest the model's
// projection — and argue about that and nothing else. That is the wrong rung more often
// than not. Over the weekend of 2026-11-28 the sides on the boards cleared 5+ 68% of the
// time and 6+ 55%, while the books wanted 1.46 and 1.81 for them: the safe rung was the
// losing bet and the rung one step up was the playable one. A reader deciding between
// them could not get the evidence for the second one onto the screen at all.
//
// So the line becomes a choice, and this module owns what that choice is allowed to be.
//
// THE RUNGS COME FROM THE PRICED MARKETS, not from a range this file invents. A rung with
// no market behind it has no price, no fair odds and no EV, so offering it would invite a
// reader to build a case for a bet they cannot place and the page cannot quote.
//
// THE BUG THIS EXISTS TO PREVENT. Home and away do not price the same rungs: one side can
// run to 8+ and the other stop at 6+. With the chosen line held in plain state, picking 8+
// on the home side and then switching to away leaves `line` at 8 — a rung the away side has
// no market for. Every row in the panel is then computed against a line the page is not
// offering, and it looks like evidence rather than a mistake. `resolveLine` is the answer:
// the component stores what the reader ASKED FOR and recomputes the effective rung on every
// render, so a line the current side cannot price can never survive onto the screen.

/** Integer rung for a market line: 5.5 is the "6+" bet. */
export const rungOf = (line) => (typeof line === "number" ? Math.ceil(line) : null);

/**
 * The rungs on offer for one side, in ladder order.
 *
 * Deduped by rung, because two markets can round to the same bet and a picker with "6+"
 * on it twice is a picker that cannot be used. Where they collide the PRICED one wins —
 * between two rows for the same bet, the one a reader can actually back is the one worth
 * keeping.
 */
export function lineChoices(markets = [], group) {
  const best = new Map();
  (markets || []).forEach((m) => {
    if (!m || m.group !== group) return;
    const rung = rungOf(m.line);
    if (rung === null) return;
    const seen = best.get(rung);
    if (!seen || (seen.market.book_odds == null && m.book_odds != null)) {
      // THE LABEL IS DERIVED, NEVER THE MARKET'S OWN. `m.label` is the bookmaker's phrasing
      // — "Over 4.5" — and this panel is headed "Does 5+ land?". Rendering the market's
      // label put a row of buttons reading "Over 4.5" under a heading reading "5+", so the
      // control appeared to be offering a different bet from the one it selected, and the
      // numbers on the two differed by one.
      best.set(rung, { rung, label: `${rung}+`, market: m });
    }
  });
  return [...best.values()].sort((a, b) => a.rung - b.rung);
}

/**
 * The rung to open on: the one nearest the model's projection for the side.
 *
 * This is deliberately the behaviour the panel had before the picker existed, so opening
 * the page shows what it has always shown and the choice is an addition rather than a
 * change. Ties go to the LOWER rung — `sort` is stable and the choices arrive in ladder
 * order, so a lambda sitting exactly between two rungs opens on the safer one.
 */
export function defaultLine(choices = [], lambda) {
  if (!choices.length) return null;
  if (typeof lambda !== "number" || !(lambda > 0)) return choices[0].rung;
  return choices.slice().sort(
    (a, b) => Math.abs(a.rung - lambda) - Math.abs(b.rung - lambda))[0].rung;
}

/**
 * The rung actually shown, given what the reader asked for.
 *
 * Honours the request when this side prices it and falls back to the default when it does
 * not. Called on every render rather than synced in an effect: there is no moment at which
 * the panel holds a line the side cannot price, not even for one frame.
 */
export function resolveLine(choices = [], wanted, lambda) {
  if (wanted != null && choices.some((c) => c.rung === wanted)) return wanted;
  return defaultLine(choices, lambda);
}
