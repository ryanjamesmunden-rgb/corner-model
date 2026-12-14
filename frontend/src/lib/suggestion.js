// WHAT THIS FIXTURE IS WORTH, AT A GLANCE.
//
// The fixture page shows three corner ladders and a priced market for every rung on each.
// Finding out whether the game is worth anything meant scrolling all three and comparing
// EVs by eye, which is work the page should have done. So: one row per group saying
// whether that group has value and which line carries it, and a headline naming the
// single best of the three.
//
// RANKED ON MARGIN OVER BREAK-EVEN, NOT ON EV, and this is the whole design.
//
// EV grows with the price, so ranking a fixture's rungs on it always nominates the
// longest one. Over the 109 rungs on the board of 13 December:
//
//     price 1.30-1.80   avg weaker record 78.7%   avg EV  +8.9%
//     price 4.50+                         24.3%           +61.4%
//
// A suggestion panel ranked on EV would have put `Felgueiras 8+ @6.23, +159.6%` at the
// top of that fixture — a 2/7 record — above `6+ @2.36` on 5/7 and 7/9. The first number
// a reader sees should not be the one most likely to lose.
//
// So where a record is available the margin is measured against it, and EV is the
// fallback for a line with no games behind it. A rung with a record ALWAYS outranks one
// without, however big the EV on the latter.

/** A finite number, or null. Guards against "", NaN and booleans alike. */
const num = (v) =>
  typeof v === "number" && Number.isFinite(v) ? v
    : (typeof v === "string" && v.trim() !== "" && Number.isFinite(Number(v)) ? Number(v) : null);

/** The win rate a price needs, in percentage points. 2.00 -> 50. */
export const breakEven = (price) => {
  const p = num(price);
  return p && p > 0 ? 100 / p : null;
};

//: Below this the suggestion is "no value" however pretty the EV looks. Matches the EV
//: channel's own floor, so the panel and the card agree about what counts.
export const MIN_EV = 5.0;

//: The shortest and longest price a suggestion may name, matching the posting rule. A
//: 1.04 with +6% EV is not a suggestion anyone can act on, and an 11.00 is a lottery
//: ticket whose EV is an artefact of the tail.
export const MIN_PRICE = 1.60;
export const MAX_PRICE = 7.00;

/**
 * How often these games cleared the line, as a percentage, or null with no games.
 *
 * Takes the values the page already computes for its ladders, so the panel and the
 * ladder below it can never disagree about a record.
 */
export const recordPct = (values, line) => {
  const vals = (values || []).map(num).filter((v) => v !== null);
  const n = vals.length;
  if (!n) return null;
  return (vals.filter((v) => v >= line).length / n) * 100;
};

/**
 * One market's claim on being the suggestion.
 *
 * MEASURED ON THE WEAKER OF TWO ENDS, NOT ON THE BACKED SIDE ALONE.
 *
 * `values` is how often this side has reached the line; `against` is how often the
 * opponent has shipped it. A run plus a price is still one view of one team — it says
 * nothing about whether the side they are about to play actually gives those corners up.
 * Benfica v Braga, 14 December: Benfica cleared 9 corners in 53% of their home games and
 * the model made it +69%, while Braga had conceded 9+ in 0 of 10 away. Ranked on
 * Benfica's end alone that rung leads the page.
 *
 * So `margin` is the WEAKER end less break-even. `margin` is null where neither end can
 * be measured — never silently substituted with the model's own probability, because the
 * model is what produced the price being checked and the two agreeing proves nothing.
 */
export const score = (market, values, against) => {
  const price = num(market?.book_odds);
  const ev = num(market?.ev);
  const be = breakEven(price);
  const line = num(market?.line);
  const at = line === null ? null : Math.ceil(line);
  const pct = at === null ? null : recordPct(values, at);
  const oppPct = at === null ? null : recordPct(against, at);
  const ends = [pct, oppPct].filter((v) => v !== null);
  const weak = ends.length ? Math.min(...ends) : null;
  const r1 = (v) => (v === null ? null : Math.round(v * 10) / 10);
  return {
    price, ev, be,
    pct: r1(pct), oppPct: r1(oppPct), weak: r1(weak),
    margin: weak === null || be === null ? null : Math.round((weak - be) * 10) / 10,
    games: (values || []).length,
    oppGames: (against || []).length,
  };
};

/** Priced, in band, and clearing the EV floor. Nothing else may be suggested. */
export const eligible = (market) => {
  const price = num(market?.book_odds);
  const ev = num(market?.ev);
  if (price === null || ev === null) return false;
  if (price < MIN_PRICE || price > MAX_PRICE) return false;
  return ev >= MIN_EV;
};

/**
 * The best rung in one group, or null when the group has nothing to suggest.
 *
 * A rung WITH a record always beats one without — `hasRecord` is the first sort key —
 * because an unmeasured 40% claim and a measured one are not comparable, and preferring
 * the unmeasured one is how a 2/7 ends up at the top of a page.
 */
export const bestOf = (markets, values, against) => {
  const picks = (markets || []).filter(eligible).map((m) => ({ market: m, ...score(m, values, against) }))
    // A MEASURED MARGIN BELOW ZERO IS NOT A SUGGESTION. The rung clears the EV floor, so
    // the model likes it — but the record says it lands less often than the price needs,
    // and the record is the half that has been right this month. Badging that "value"
    // would put a green tick on `Benfica 9+ @4.60` against a side conceding 9+ in 0 of
    // 10 away. A rung with NO record is kept: unmeasured is not the same as refuted.
    .filter((p) => p.margin === null || p.margin >= 0);
  if (!picks.length) return null;
  picks.sort((a, b) => {
    const ra = a.margin === null ? 1 : 0, rb = b.margin === null ? 1 : 0;
    if (ra !== rb) return ra - rb;
    if (a.margin !== null && b.margin !== null && a.margin !== b.margin) return b.margin - a.margin;
    return (b.ev || 0) - (a.ev || 0);
  });
  return picks[0];
};

/**
 * The panel: one row per group, plus the single best as the headline.
 *
 * `groups` is [{ key, label, markets, values, against }], in the order they should be
 * shown. `against` is the opponent's concession record and is absent on a match total,
 * which has only one end to measure.
 * Every group gets a row whether or not it has value — "no value here" is the answer the
 * reader scrolled for, and a group that vanishes when it has nothing looks like a group
 * that failed to load.
 */
export const suggest = (groups = []) => {
  const rows = (groups || []).map((g) => {
    const best = bestOf(g.markets, g.values, g.against);
    return {
      key: g.key,
      label: g.label,
      best,
      // `value` is the single thing the eye lands on, so it is a boolean and not a scale.
      value: !!best,
      // Measured means a record stood behind it. An unmeasured suggestion is still shown
      // — it is a real price with real EV — but the panel says so rather than implying a
      // check that never happened.
      measured: !!(best && best.margin !== null),
    };
  });
  const withValue = rows.filter((r) => r.best);
  withValue.sort((a, b) => {
    const ra = a.best.margin === null ? 1 : 0, rb = b.best.margin === null ? 1 : 0;
    if (ra !== rb) return ra - rb;
    if (a.best.margin !== null && b.best.margin !== null && a.best.margin !== b.best.margin) {
      return b.best.margin - a.best.margin;
    }
    return (b.best.ev || 0) - (a.best.ev || 0);
  });
  return {
    rows,
    main: withValue.length ? withValue[0] : null,
    // For the fixture list: one word for the whole game.
    verdict: withValue.length ? "value" : "none",
  };
};

/**
 * The sentence under a suggestion, or null.
 *
 * Says what was measured and what it was measured against, because "+54% EV" on its own
 * is the number that has been wrong most often this month.
 */
export const reason = (row) => {
  if (!row?.best) return null;
  const { pct, oppPct, be, games, oppGames, ev } = row.best;
  if (be === null || (pct === null && oppPct === null)) {
    return `+${(ev || 0).toFixed(0)}% against the model. No venue record at this line.`;
  }
  // BOTH ENDS, NAMED. The weaker one is what the margin was measured on, but printing
  // only that one hides which half is carrying the claim — and on this site the half
  // that has been wrong is almost always the opponent's.
  const parts = [];
  if (pct !== null) parts.push(`${pct.toFixed(0)}% in ${games}`);
  if (oppPct !== null) parts.push(`opponent ships it ${oppPct.toFixed(0)}% in ${oppGames}`);
  return `${parts.join(", ")} — needs ${be.toFixed(0)}%.`;
};
