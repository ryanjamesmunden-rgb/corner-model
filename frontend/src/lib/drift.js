// HAS THE PRICE GONE UP OR DOWN — how the board says it.
//
// The backend answers with `{direction, from, to, pct, since}` per market, or omits the
// field entirely. Three states, and keeping them apart is the whole job here:
//
//   ABSENT      nothing to compare against. Every price stored before the history existed,
//               and every line a book has only just opened. The row must show NOTHING —
//               an arrow or the word "unchanged" on one of these is the screen inventing a
//               fact, and it would be on most of the board for days after this ships.
//   flat        compared, and it held (or moved inside the rounding floor). Worth saying,
//               because "we looked and it has not moved" is real information before a bet.
//   up / down   compared, and it moved by more than a rounding step.
//
// WHY "UP" IS NOT "GOOD". The direction describes the NUMBER, which is the thing a reader
// can check against the book. Whether a longer price is good news depends on which side of
// it they are on: on a back it is a better bet than it was, and it is also the market
// telling you it thinks the event less likely. The board says both and ranks neither.

/** The three states, as one word. "unknown" when there is nothing stored to compare. */
export const driftState = (d) => {
  const dir = d?.direction;
  if (dir === "up" || dir === "down" || dir === "flat") return dir;
  return "unknown";
};

/** The arrow, or "" for a state that must not draw one. */
export const driftArrow = (d) => {
  const s = driftState(d);
  if (s === "up") return "↑";
  if (s === "down") return "↓";
  if (s === "flat") return "=";
  return "";
};

/**
 * The move as text: "2.00 → 2.20" and the size, or "" when there is nothing to say.
 *
 * The OLD PRICE IS SHOWN, not just the percentage. A reader checking a row against their
 * bookmaker needs the number they would have seen last time, and "+10%" does not give it
 * to them. `pct` is for sorting and for the tooltip.
 */
export const driftText = (d) => {
  const s = driftState(d);
  if (s === "unknown") return "";
  // `Number(null)` IS 0, NOT NaN — and so is `Number("")`. Coercing first and checking
  // isFinite after therefore passes a missing price straight through as a real one, and
  // the row reads "0.00 → 2.20": a price no book has ever offered, on a row whose current
  // price is perfectly good. The type check has to come before the coercion. Same shape as
  // the `new Date(null)` guard in leaguePage.js, which opened a January 1970 day group.
  const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
  const from = num(d?.from);
  const to = num(d?.to);
  if (from === null || to === null) return "";
  if (s === "flat") return `held at ${to.toFixed(2)}`;
  return `${from.toFixed(2)} → ${to.toFixed(2)}`;
};

/**
 * What the move means for somebody BACKING this line, in the site's own tone.
 *
 * Separated from the direction because it is the half that is an opinion, and the two
 * must not be welded together: a reader who disagrees can still read the arrow.
 */
export const driftMeaning = (d) => {
  const s = driftState(d);
  if (s === "up") return "Drifted — better price than it was, and the market likes it less";
  if (s === "down") return "Shortened — money has come for it, and your edge is smaller";
  if (s === "flat") return "No real move since it was last checked";
  return "";
};

/**
 * The colour token for the arrow, as a tailwind class.
 *
 * DELIBERATELY NOT GREEN FOR "UP". Green on this site means an edge worth taking, and a
 * drifting price is as often a market that knows something as it is a gift — the board's
 * own footnote makes that argument about big EV numbers and the same applies here. Both
 * directions are muted-but-legible; only the magnitude is emphasised.
 */
export const driftClass = (d) => {
  const s = driftState(d);
  if (s === "up") return "text-sky-500";
  if (s === "down") return "text-amber-500";
  if (s === "flat") return "text-muted-foreground";
  return "";
};

/**
 * Should this move be shown at all?
 *
 * A `flat` reading is true and mostly not worth a line of a phone screen, so it is shown
 * only where there is room — the fixture page — and suppressed on the board, which is a
 * dense list. The caller passes `dense`.
 */
export const showDrift = (d, dense = false) => {
  const s = driftState(d);
  if (s === "unknown") return false;
  if (s === "flat") return !dense;
  return true;
};
