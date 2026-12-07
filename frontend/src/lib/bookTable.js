// READING THE BOOKMAKER TABLE OUT LOUD.
//
// book_table.py ranks every bookmaker over the prices currently on file. This turns that
// into what the section prints, and it is a separate file because the ordering claim is
// the part that can be wrong in a way nobody notices: a table that puts the wrong book on
// top is worse than no table, and a claim is testable here where a JSX tree is not.
//
// THE ONE THING THIS MUST NOT IMPLY. It describes prices already fetched. It does not
// predict which book will be best on the next fixture, and the section says so. A reader
// should come away knowing which account to open, not which price to take tonight — the
// board already answers the second, row by row.

/** Books below the backend's coverage floor are listed but never ranked. */
export const ranked = (rows = []) => (rows || []).filter((r) => r && !r.thin);
export const thin = (rows = []) => (rows || []).filter((r) => r && r.thin);

/** Is there enough here to draw the section at all? */
export function hasTable(data) {
  return ranked(data?.rows).length >= 2;
}

/**
 * The headline sentence.
 *
 * Leads on the COST of the cheapest account rather than on how often it is best, for the
 * reason book_table.py gives at length: a book can be best twice in forty and still be
 * the one account worth holding.
 */
export function headline(data) {
  const s = data?.summary;
  if (!hasTable(data) || !s?.best_account) return null;
  const best = s.best_account;
  const n = s.markets ? `${s.markets.toLocaleString()} priced markets` : "the prices on file";
  return `Over ${n}, ${best.book} gives up the least — an average of ${best.cost_vs_best}% against the best price available.`;
}

/**
 * What the choice of book is worth, as one number.
 *
 * `spread_cost` is the gap between the cheapest and dearest ranked account. It is the
 * answer to "does it actually matter where I bet", and it is the figure to lead a post
 * with, so it gets its own accessor rather than being dug out of the summary inline.
 */
export function spreadCost(data) {
  const v = data?.summary?.spread_cost;
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

export function worstLine(data) {
  const w = data?.summary?.worst_account;
  if (!hasTable(data) || !w) return null;
  return `${w.book} is the dearest of the ranked books, giving up ${w.cost_vs_best}% on average and sitting bottom of the market on ${w.worst_pct}% of them.`;
}

/**
 * Tone for a book's cost column.
 *
 * THE CUTS ARE CHOSEN, NOT MEASURED, and the section says so. They exist to make a long
 * table scannable, and nothing branches on them — a book either costs more or less than
 * another, which the number already says.
 */
export function costTone(cost) {
  if (typeof cost !== "number") return "muted";
  if (cost <= 2) return "good";
  if (cost <= 5) return "fair";
  return "poor";
}

/** The note under the table. Never omitted — the sample is the caveat. */
export function caveat(data) {
  const s = data?.summary;
  const hours = data?.window_hours;
  const bits = [];
  if (s?.markets) bits.push(`${s.markets.toLocaleString()} markets with two or more books`);
  if (data?.fixtures) bits.push(`${data.fixtures.toLocaleString()} fixtures`);
  if (hours) bits.push(`prices fetched in the last ${hours}h`);
  const scope = bits.length ? ` Measured over ${bits.join(", ")}.` : "";
  return `A record of prices already fetched, not a forecast of who will be best next time.${scope}`
    + (data?.min_markets
      ? ` Books quoted on fewer than ${data.min_markets} markets are listed but not ranked.`
      : "");
}
