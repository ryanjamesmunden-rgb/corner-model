// READING THE SIMILAR-GAMES TABLE OUT LOUD.
//
// The backend (similar_games.py) finds historical match-sides whose pre-kickoff numbers
// looked like this fixture's and reports what they produced at each corner rung. This
// turns that into what the panel prints, and it is a separate file because the wording is
// where this feature can mislead without looking broken.
//
// THE CLAIM THIS IS ALLOWED TO MAKE, and it is narrower than it looks. "68% of similar
// games cleared 5+" is a statement about eighty historical games, not a probability for
// this one. The sample is small, the neighbours are only approximately alike, and nothing
// here has been backtested as a predictor. So every rate is printed with its interval and
// its denominator, the break-even price is labelled a yardstick rather than a fair price,
// and no sentence says "will".
//
// WHY A BREAK-EVEN AND NOT AN EV. An EV needs a fair price, a fair price needs a model,
// and this has none — it is the empirical alternative to the model. Quoting an EV off a
// raw hit rate would dress eighty games as a priced edge and put a number on the value
// board with nothing behind it. The break-even price is the honest half: here is the
// price at which this history breaks even, compare it to what you can actually get.

/** Below this many neighbours, the table is shown with a warning rather than plainly. */
export const THIN = 25;

/** A neighbour set this small is not worth a table at all. */
export const TOO_THIN = 10;

export function sideState(side) {
  if (!side) return "missing";
  if (!side.basis?.enough) return "no_basis";
  const n = side.summary?.n || 0;
  if (n < TOO_THIN) return "no_matches";
  return n < THIN ? "thin" : "ok";
}

/** Is there a table worth drawing? */
export function hasTable(side) {
  const state = sideState(side);
  return state === "ok" || state === "thin";
}

/**
 * Why there is nothing to show, in the reader's terms.
 *
 * The backend's own `reason` is kept as a fallback but not preferred: it is phrased for
 * an operator reading JSON, and the distinction that matters to a reader is between "this
 * fixture has too little history" and "there is history, but nothing like this game".
 */
export function emptyReason(side) {
  switch (sideState(side)) {
    case "missing":
      return "Couldn't load the similar-games search for this side.";
    case "no_basis": {
      const s = side?.basis?.subject_games ?? 0;
      const o = side?.basis?.opponent_games ?? 0;
      return `Not enough history to describe this matchup yet — ${s} game(s) on file for this side at this venue and ${o} for the opponent at the other.`;
    }
    case "no_matches":
      return "No games in the database look much like this one. That is a result in itself: this is an unusual matchup, so there is no history to lean on.";
    default:
      return side?.reason || null;
  }
}

/** The one-line summary above the rungs. */
export function headline(side) {
  if (!hasTable(side)) return null;
  const { n, mean_corners: mean, span, leagues } = side.summary || {};
  const years = span ? [span.first, span.last].map((d) => String(d).slice(0, 10)) : null;
  const where = leagues > 1 ? ` across ${leagues} leagues` : "";
  const when = years ? `, ${years[0]} to ${years[1]}` : "";
  return `${n} past games with a similar setup${where}${when} — they averaged ${mean} corners for the side in question.`;
}

/**
 * How alike the neighbours actually were.
 *
 * Surfaced because the search is capped by distance, and a set sitting at the cap is a
 * set of games that only just qualified. A reader comparing two fixtures' panels has no
 * other way to tell a tight match from a loose one.
 */
export function likeness(side, max) {
  const d = side?.summary?.distance;
  if (!d || typeof d.median !== "number") return null;
  const cap = typeof max === "number" && max > 0 ? max : null;
  const share = cap ? d.median / cap : null;
  const label = share === null ? "unknown"
    : share <= 0.4 ? "close" : share <= 0.75 ? "fair" : "loose";
  return { median: d.median, max: d.max, label };
}

/**
 * The rung a reader should look at first: the one nearest an even-money-ish shot.
 *
 * NOT the highest percentage, which is always the lowest rung and always uninteresting —
 * "3+ corners landed in 100% of similar games" is true and worth nothing. The rung where
 * the history is least certain is the one where a price is most likely to be wrong.
 */
export function focusLine(table) {
  const usable = (table || []).filter((r) => typeof r.pct === "number" && r.n > 0);
  if (!usable.length) return null;
  let best = usable[0];
  for (const row of usable) {
    if (Math.abs(row.pct - 55) < Math.abs(best.pct - 55)) best = row;
  }
  return best;
}

/**
 * Compare a rung's history to a price you can get.
 *
 * Returns null without a usable price rather than guessing one. `edge` is the gap between
 * the offered price and the break-even price the history implies — deliberately NOT
 * called EV, and deliberately not a percentage of stake: it is the distance between two
 * prices, which is all two numbers with no model behind them can support.
 */
export function priceCheck(row, price) {
  const p = Number(price);
  if (!row || !row.break_even || !Number.isFinite(p) || p <= 1) return null;
  const be = row.break_even;
  const clears = p > be;
  // The interval's pessimistic end, as a second break-even. A price that beats BOTH is
  // the only one this evidence can call cheap without qualification.
  const beWorst = row.lo > 0 ? 100 / row.lo : null;
  return {
    price: p,
    breakEven: be,
    clears,
    clearsWorstCase: beWorst !== null ? p > beWorst : null,
    breakEvenWorstCase: beWorst !== null ? Math.round(beWorst * 100) / 100 : null,
    gap: Math.round((p - be) * 100) / 100,
  };
}

/** Rows for the audit list: the actual games, so a reader can eyeball the similarity. */
export function auditRows(side, limit = 10) {
  return (side?.rows || []).slice(0, limit).map((r) => ({
    ...r,
    when: String(r.date || "").slice(0, 10),
  }));
}
