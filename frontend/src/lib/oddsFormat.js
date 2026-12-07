// THE SAME PRICE, WRITTEN THE WAY THE READER WRITES IT.
//
// Every number on this site is decimal, because that is what the model computes in and
// what the feed returns. A lot of people who bet corners in England read fractions, and
// 11/8 is not a conversion they do in their head while comparing four rungs on a ladder —
// they just read the board more slowly and trust it less.
//
// DECIMAL STAYS THE SOURCE OF TRUTH. Nothing here changes what is stored, compared,
// staked or settled; the model prices in decimal and every EV, break-even and fair price
// is computed from decimal. This is a display layer and nothing else reads it.
//
// FRACTIONS ARE APPROXIMATE AND THE CODE SHOULD SAY SO RATHER THAN PRETEND. 2.47 is not
// a clean fraction. Bookmakers publish from a conventional ladder (1/2, 8/15, 4/7 …) and
// the honest move is to snap to the nearest rung of that ladder rather than print 147/100,
// which is arithmetically right and not a price anybody has ever seen. `exact` says which
// happened, so a caller that cares can show the decimal alongside.

/** The formats offered. `decimal` is the source of truth and the default. */
export const FORMATS = ["decimal", "fractional", "american"];
export const DEFAULT_FORMAT = "decimal";

/**
 * The fractional ladder bookmakers actually print, as [numerator, denominator].
 *
 * Taken from a standard UK board rather than generated: the gaps are uneven on purpose
 * (there is 4/9 and 2/5 but nothing between them) and a generated ladder would invent
 * rungs that no book quotes.
 */
export const LADDER = [
  [1, 100], [1, 50], [1, 33], [1, 25], [1, 20], [1, 16], [1, 14], [1, 12], [1, 10],
  [1, 9], [1, 8], [1, 7], [1, 6], [2, 11], [1, 5], [2, 9], [1, 4], [2, 7], [3, 10],
  [1, 3], [4, 11], [2, 5], [4, 9], [1, 2], [8, 15], [4, 7], [8, 13], [3, 5], [8, 11],
  [4, 5], [5, 6], [10, 11], [1, 1], [11, 10], [6, 5], [5, 4], [11, 8], [7, 5], [3, 2],
  [8, 5], [13, 8], [7, 4], [9, 5], [15, 8], [2, 1], [21, 10], [11, 5], [9, 4], [12, 5],
  [5, 2], [13, 5], [11, 4], [14, 5], [3, 1], [16, 5], [10, 3], [7, 2], [18, 5], [4, 1],
  [9, 2], [5, 1], [11, 2], [6, 1], [13, 2], [7, 1], [15, 2], [8, 1], [17, 2], [9, 1],
  [10, 1], [11, 1], [12, 1], [14, 1], [16, 1], [18, 1], [20, 1], [25, 1], [33, 1],
  [40, 1], [50, 1], [66, 1], [80, 1], [100, 1],
];

const num = (v) => {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  return Number.isFinite(n) && n > 1 ? n : null;
};

/**
 * Decimal to the nearest rung of the printed ladder.
 *
 * Returns `{ text, exact }`. `exact` is true only when the decimal lands on the rung to
 * within a rounding hair — 1.50 is exactly 1/2 and should not be hedged, 2.47 is not
 * 13/9 and should be.
 */
export function toFraction(decimal) {
  const d = num(decimal);
  if (d === null) return null;
  const target = d - 1;
  let best = LADDER[0];
  let bestGap = Infinity;
  for (const [n, den] of LADDER) {
    const gap = Math.abs(n / den - target);
    if (gap < bestGap) { bestGap = gap; best = [n, den]; }
  }
  return {
    text: `${best[0]}/${best[1]}`,
    // A tenth of a penny in the pound: tight enough that only a genuine ladder price
    // passes, loose enough that floating point does not fail one that should.
    exact: bestGap < 0.001,
  };
}

/**
 * Decimal to American (moneyline).
 *
 * Evens is the boundary and it belongs to the underdog side by convention: 2.00 is +100,
 * not -100.
 */
export function toAmerican(decimal) {
  const d = num(decimal);
  if (d === null) return null;
  if (d >= 2) return `+${Math.round((d - 1) * 100)}`;
  return `${Math.round(-100 / (d - 1))}`;
}

/**
 * One price, in the reader's format.
 *
 * ALWAYS RETURNS A STRING A SLOT CAN HOLD, including for junk: a board with a dash where
 * a price should be is readable, and a board showing "NaN" is not. `places` only applies
 * to decimal, where it is the one format with a choice to make.
 */
export function formatOdds(decimal, format = DEFAULT_FORMAT, { places = 2 } = {}) {
  const d = num(decimal);
  if (d === null) return "—";
  if (format === "fractional") return toFraction(d)?.text ?? "—";
  if (format === "american") return toAmerican(d) ?? "—";
  return d.toFixed(places);
}

/**
 * The title attribute for a formatted price.
 *
 * A fraction that had to be snapped says the decimal it came from, because the decimal is
 * what the EV beside it was computed against and a reader comparing the two should not
 * have to wonder why 11/8 is priced as 2.37.
 */
export function oddsTitle(decimal, format = DEFAULT_FORMAT) {
  const d = num(decimal);
  if (d === null) return "";
  if (format === "decimal") return "";
  const frac = format === "fractional" ? toFraction(d) : null;
  const base = `${d.toFixed(2)} decimal`;
  return frac && !frac.exact ? `${base} — nearest printed fraction` : base;
}

/** Short label for the format switch. */
export const FORMAT_LABELS = {
  decimal: "Decimal",
  fractional: "Fractional",
  american: "American",
};

/** An example of each, so the switch shows what it does rather than naming a convention. */
export const FORMAT_EXAMPLES = {
  decimal: "1.91",
  fractional: "10/11",
  american: "−110",
};
